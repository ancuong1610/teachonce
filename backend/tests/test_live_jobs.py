"""Per-email real runs against a fake executor and an in-memory ledger."""

from __future__ import annotations

import json

import pytest
from pymongo.errors import DuplicateKeyError

from app.live_jobs import (
    GET_NODE_NAME,
    NOTHING_NEW,
    discover_workflow,
    run_per_email,
    summary_message,
    summary_workflow,
    write_workflow,
)
from app.live_ledger import LiveLedger
from app.live_runner import LiveSafetyError, prepare_live_workflow
from app.trial_runner import DockerExecutionResult
from test_live_runner import FIXED_NOW, LABEL_ID

A, B, C = "18aaaaaaaaaaaaaa", "18bbbbbbbbbbbbbb", "18cccccccccccccc"


class LedgerRows:
    """The four collection calls the ledger makes, keyed by _id like MongoDB."""

    def __init__(self):
        self.rows = {}

    def insert_one(self, row):
        if row["_id"] in self.rows:
            raise DuplicateKeyError("duplicate")
        self.rows[row["_id"]] = dict(row)

    def find_one(self, query):
        row = self.rows.get(query["_id"])
        return dict(row) if row else None

    def delete_one(self, query):
        row = self.rows.get(query["_id"])
        if row and all(row[key] == value for key, value in query.items()):
            del self.rows[query["_id"]]

    def update_one(self, query, updates):
        if query["_id"] in self.rows:
            self.rows[query["_id"]].update(updates["$set"])


@pytest.fixture
def source():
    from test_live_runner import _valid_raw_workflow

    raw = _valid_raw_workflow()
    target = next(n for n in raw["nodes"] if n["name"] == "Append Excel")
    target.update(name="Append row", type="n8n-nodes-base.googleSheets",
                  parameters={"resource": "sheet", "operation": "append"})
    raw["connections"] = {}
    return prepare_live_workflow(raw, workflow_id="live_" + "0" * 24, timezone="UTC", now=FIXED_NOW)


@pytest.fixture
def ledger():
    return LiveLedger(LedgerRows(), spreadsheet_id="sheet",
                      sheet_name="Tab", account_subject="subject-1")


def _execution(run_data: dict, *, ok: bool = True) -> DockerExecutionResult:
    body = {"finished": ok, "status": "success" if ok else "error",
            "data": {"resultData": {"runData": run_data}}}
    return DockerExecutionResult(stage="execute", status="ok", returncode=0 if ok else 1,
                                 stdout=json.dumps(body))


def _ran(*items: dict) -> list:
    return [{"executionStatus": "success", "data": {"main": [[{"json": i} for i in items]]}}]


def _broke(**error) -> list:
    return [{"executionStatus": "error", "error": error or {"name": "NodeApiError"}}]


class FakeN8n:
    """Finds the ids, then succeeds for every job unless a failure is set for (kind, id)."""

    def __init__(self, *ids, failures=None):
        self.ids, self.failures, self.appended, self.labelled = ids, failures or {}, [], []

    def __call__(self, job):
        names = [n["name"] for n in job["nodes"]]
        if len(names) == 2 and job["nodes"][1]["parameters"]["operation"] == "getAll":
            items = [{"id": i, "From": f"{i}@example.test", "Subject": "Invoice"} for i in self.ids]
            return _execution({names[0]: _ran({}), names[1]: _ran(*items)})
        message_id = job["nodes"][1]["parameters"]["messageId"]
        kind = "write" if len(names) == 5 else "label"
        failure = self.failures.get((kind, message_id))
        if failure is None:
            if kind == "write":
                self.appended.append(message_id)
            self.labelled.append(message_id)
            return _execution({name: _ran({}) for name in names})
        if failure == "timeout":
            return DockerExecutionResult(stage="execute", status="timeout")
        node, error = failure
        broken = names.index(node)
        data = {name: _ran({}) for name in names[:broken]}
        data[node] = _broke(**error)
        if kind == "write" and broken > names.index("Append row"):
            self.appended.append(message_id)
        return _execution(data, ok=False)


def _run(source, ledger, n8n, run_id="run-1", may_continue=lambda: True):
    return run_per_email(source, lineage="lineage", run_id=run_id, ledger=ledger,
                         execute=n8n, may_continue=may_continue)


def test_jobs_change_only_the_message_id(source):
    first = write_workflow(source, lineage="lineage", message_id=A)
    second = write_workflow(source, lineage="lineage", message_id=B)
    assert json.dumps(first).replace(A, B) == json.dumps(second)
    assert [n["name"] for n in first["nodes"]] == [
        "Manual Trigger", GET_NODE_NAME, "Map Fields", "Append row", "Mark Processed",
    ]
    assert first["nodes"][-1]["parameters"]["labelIds"] == [LABEL_ID]
    assert first["settings"] == source["settings"]
    assert "operation" in discover_workflow(source, lineage="lineage")["nodes"][1]["parameters"]


@pytest.mark.parametrize("bad", ["={{ $json.id }}", "", "18aa\n", "../x"])
def test_only_a_plain_message_id_goes_into_a_job(source, bad):
    with pytest.raises(LiveSafetyError):
        write_workflow(source, lineage="lineage", message_id=bad)


def test_a_repeat_run_writes_nothing_again(source, ledger):
    first = FakeN8n(A, B)
    result = _run(source, ledger, first)
    assert (result.status, result.found, result.written) == ("succeeded", 2, 2)
    second = FakeN8n(A, B)
    result = _run(source, ledger, second, "run-2")
    assert (result.status, result.written, result.already_written) == ("succeeded", 0, 2)
    assert second.appended == []
    assert summary_message(result) == NOTHING_NEW


def test_an_unconfirmed_append_is_held_and_the_others_go_on(source, ledger):
    result = _run(source, ledger, FakeN8n(A, B, C, failures={("write", B): "timeout"}))
    assert (result.status, result.written, [e.id for e in result.held]) == ("unknown", 2, [B])
    again = FakeN8n(A, B, C)
    result = _run(source, ledger, again, "run-2")
    assert again.appended == []
    assert result.status == "succeeded"
    assert [(e.id, e.sender, e.subject) for e in result.held] == [(B, f"{B}@example.test", "Invoice")]
    assert "Held back: 1" in summary_message(result)


def test_an_append_error_is_held(source, ledger):
    result = _run(source, ledger, FakeN8n(A, failures={("write", A): ("Append row", {})}))
    assert (result.status, result.written, len(result.held)) == ("unknown", 0, 1)


def test_a_failure_before_the_append_is_tried_again_next_run(source, ledger):
    result = _run(source, ledger, FakeN8n(A, B, failures={("write", A): (GET_NODE_NAME, {})}))
    assert (result.status, result.written, result.not_done, result.held) == ("failed", 1, 1, [])
    retry = FakeN8n(A, B)
    assert _run(source, ledger, retry, "run-2").written == 1
    assert retry.appended == [A]


def test_a_failed_label_is_retried_without_a_second_row(source, ledger):
    result = _run(source, ledger, FakeN8n(A, failures={("write", A): ("Mark Processed", {})}))
    assert (result.status, result.written) == ("succeeded", 1)
    retry = FakeN8n(A)
    result = _run(source, ledger, retry, "run-2")
    assert (retry.appended, retry.labelled, result.already_written) == ([], [A], 1)


@pytest.mark.parametrize("node, app, held", [(GET_NODE_NAME, "gmail", 0), ("Append row", "sheets", 1)])
def test_an_expired_sign_in_stops_the_run(source, ledger, node, app, held):
    n8n = FakeN8n(A, B, C, failures={("write", A): (node, {"httpCode": "401"})})
    result = _run(source, ledger, n8n)
    assert (result.reconnect, len(result.held), result.not_done, n8n.appended) == (app, held, 3 - held, [])


def test_nothing_more_is_claimed_once_consent_changes(source, ledger):
    answers = iter([True, True, False])
    n8n = FakeN8n(A, B, C)
    result = _run(source, ledger, n8n, may_continue=lambda: next(answers))
    assert (result.status, result.written, result.not_done, n8n.appended) == ("failed", 1, 2, [A])
    assert ledger.claim(B, "run-2") == "new"


def test_a_crash_during_a_job_holds_that_email(source, ledger):
    n8n = FakeN8n(A)

    def crashing(job):
        if len(job["nodes"]) == 5:
            raise OSError("docker went away")
        return n8n(job)

    result = _run(source, ledger, crashing)
    assert (result.status, [e.id for e in result.held]) == ("unknown", [A])
    assert ledger.claim(A, "run-2") == "held"


def test_a_job_refused_before_execution_leaves_the_email_unrecorded(source, ledger):
    n8n = FakeN8n(A, B)

    def refuse_writes(job):
        if len(job["nodes"]) == 5:
            return DockerExecutionResult(stage="import", status="guard_rejected")
        return n8n(job)

    result = _run(source, ledger, refuse_writes)
    assert (result.status, result.not_done, result.held) == ("failed", 2, [])
    assert ledger.claim(A, "run-2") == "new"


@pytest.mark.parametrize("message", ["Sheet with name Tab not found", "Unexpected fields in node input"])
def test_a_missing_tab_or_column_holds_nothing(source, ledger, message):
    n8n = FakeN8n(A, B, C, failures={("write", A): ("Append row", {"message": message})})
    result = _run(source, ledger, n8n)
    assert (result.status, result.held, result.not_done) == ("failed", [], 3)
    assert _run(source, ledger, FakeN8n(A, B, C), "run-2").written == 3


def test_two_unconfirmed_appends_in_a_row_stop_the_run(source, ledger):
    n8n = FakeN8n(A, B, C, failures={("write", A): "timeout", ("write", B): "timeout"})
    result = _run(source, ledger, n8n)
    assert (len(result.held), result.not_done, n8n.appended) == (2, 1, [])


def test_an_expired_sign_in_at_the_search_asks_to_reconnect(source, ledger):
    def refused(job):
        names = [n["name"] for n in job["nodes"]]
        return _execution({names[0]: _ran({}), names[1]: _broke(httpCode="401")}, ok=False)

    result = _run(source, ledger, refused)
    assert (result.status, result.reconnect) == ("failed", "gmail")


def test_an_unreadable_search_writes_nothing(source, ledger):
    broken = lambda job: DockerExecutionResult(stage="execute", status="timeout")
    assert _run(source, ledger, broken).status == "failed"


def test_other_sheet_or_account_has_its_own_entries(ledger):
    assert ledger.claim(A, "run-1") == "new"
    other = LiveLedger(ledger._collection, spreadsheet_id="sheet", sheet_name="Tab",
                       account_subject="subject-2")
    assert other.claim(A, "run-1") == "new"


def test_summary_job_only_replaces_the_text(source):
    from app.live_jobs import PerEmailResult

    job = summary_workflow(source, lineage="lineage", result=PerEmailResult(written=2, not_done=1))
    send = job["nodes"][1]
    assert send["parameters"]["message"] == "Added: 2.\nNot done: 1."
    assert send["executeOnce"] is True
