"""Tests for Gmail 401 reconnect classification on summary email runs."""

import pytest

from app import runs
from app.live_jobs import PerEmailResult, summary_sent, summary_workflow
from app.trial_runner import DockerExecutionResult
from test_activation import BASE, confirm, owner, preview  # noqa: F401
from test_live_jobs import A, LedgerRows, _broke, _execution, _ran
from test_live_per_email import FakeDrafting
from test_live_runner import SEND_TO
from test_runs import REVISION

AUTH_401 = {"name": "NodeApiError", "httpCode": "401", "message": "secret-token-must-not-leak"}


def _setup_sheets_owner(owner, monkeypatch):  # noqa: F811
    client, _, history, bindings, _, _, failure_email = owner
    ledger = LedgerRows()
    reconnected = []
    monkeypatch.setattr(runs, "ledger_collection", lambda: ledger)
    monkeypatch.setattr(
        runs, "get_run_runner",
        lambda setup: runs._build_run_executor(setup, FakeDrafting(), object()),
    )
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    monkeypatch.setattr(runs, "mark_reconnect", lambda app, **kw: reconnected.append((app, kw)))
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    return client, history, bindings, failure_email, reconnected


def _summary_job():
    return {
        "id": "live_summary_test",
        "name": "Summary Test",
        "active": False,
        "settings": {},
        "pinData": {},
        "nodeGroups": [],
        "nodes": [
            {"name": "Manual Trigger", "type": "n8n-nodes-base.manualTrigger", "parameters": {}},
            {"name": "Send Summary", "type": "n8n-nodes-base.gmail", "parameters": {"operation": "send"}},
        ],
        "connections": {},
    }


def _run_with_n8n(client, monkeypatch, n8n):
    summary_calls = []

    def execute(job, *, before_execute, **_kwargs):
        assert before_execute()
        if job["nodes"][1]["parameters"].get("operation") == "send":
            summary_calls.append(job)
        return n8n(job)

    monkeypatch.setattr(runs, "execute_workflow_in_container", execute)
    started = client.post(BASE + "/runs", json={"revision": REVISION})
    assert started.status_code == 202, started.json()
    run_id = started.json()["runId"]
    detail = client.get(f"/api/v1/runs/{run_id}").json()
    history_list = client.get(BASE + "/runs").json()
    return run_id, detail, history_list, summary_calls


def _summary_failure_n8n(*ids, write_failure=None, summary_docker=None):
    def n8n(job):
        names = [n["name"] for n in job["nodes"]]
        op = job["nodes"][1]["parameters"].get("operation")
        if len(names) == 2 and op == "getAll":
            items = [{"id": i, "From": f"{i}@example.test", "Subject": "Invoice"} for i in ids]
            return _execution({names[0]: _ran({}), names[1]: _ran(*items)})
        if len(names) == 2 and op == "send":
            if summary_docker is not None:
                return summary_docker
            return _execution({names[0]: _ran({}), names[1]: _broke(**AUTH_401)}, ok=False)
        if write_failure is not None:
            if write_failure == "timeout":
                return DockerExecutionResult(stage="execute", status="timeout")
            node, error = write_failure
            broken = names.index(node)
            data = {name: _ran({}) for name in names[:broken]}
            data[node] = _broke(**error)
            return _execution(data, ok=False)
        return _execution({name: _ran({}) for name in names})

    return n8n


def test_success_writes_with_summary_401_sets_gmail_hint_and_not_sent(owner, monkeypatch):  # noqa: F811
    client, _, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _summary_failure_n8n(A)
    run_id, detail, history_list, summary_calls = _run_with_n8n(client, monkeypatch, n8n)
    assert len(summary_calls) == 1
    assert detail["status"] == "succeeded"
    assert detail["error"] is None
    assert detail["counts"] == {"found": 1, "written": 1, "skipped": 0}
    assert detail["summaryEmail"] == "not_sent"
    assert detail["reconnectApp"] == "gmail"
    assert [app for app, _ in reconnected] == ["gmail"]
    assert "secret-token" not in str(detail)
    assert history_list[0]["runId"] == run_id
    assert history_list[0]["reconnectApp"] == "gmail"


def test_unknown_held_with_summary_401_keeps_lease_and_sets_gmail_hint(owner, monkeypatch):  # noqa: F811
    client, history, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _summary_failure_n8n(A, write_failure="timeout")
    run_id, detail, history_list, summary_calls = _run_with_n8n(client, monkeypatch, n8n)
    assert len(summary_calls) == 1
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert detail["needsReview"] is True
    assert detail["held"] == [{"sender": f"{A}@example.test", "subject": "Invoice"}]
    assert detail["summaryEmail"] == "not_sent"
    assert detail["reconnectApp"] == "gmail"
    assert history.rows[0]["leaseHeld"] is True
    assert [app for app, _ in reconnected] == ["gmail"]
    assert history_list[0]["runId"] == run_id
    assert history_list[0]["reconnectApp"] == "gmail"


def test_sheets_401_and_summary_401_preserves_first_hint_and_marks_both(owner, monkeypatch):  # noqa: F811
    client, history, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _summary_failure_n8n(A, write_failure=("Append Excel", AUTH_401))
    _, detail, _, summary_calls = _run_with_n8n(client, monkeypatch, n8n)
    assert len(summary_calls) == 1
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert detail["summaryEmail"] == "not_sent"
    assert detail["reconnectApp"] == "sheets"
    assert [app for app, _ in reconnected] == ["sheets", "gmail"]
    assert history.rows[0]["leaseHeld"] is True


def test_summary_401_does_not_mark_replaced_gmail_grant(owner, monkeypatch):  # noqa: F811
    from app import connection_bindings
    from test_connection_bindings import Collection as BindingCollection

    client, _, bindings, _, _ = _setup_sheets_owner(owner, monkeypatch)
    current = BindingCollection()
    current.docs = {row["_id"]: row for row in bindings.rows}
    monkeypatch.setattr(connection_bindings, "bindings_collection", lambda: current)
    monkeypatch.setattr(runs, "mark_reconnect", connection_bindings.mark_reconnect)
    fake_n8n = _summary_failure_n8n(A)

    def n8n(job):
        if job["nodes"][1]["parameters"].get("operation") == "send":
            current.docs["gmail"]["n8nCredentialId"] = "replacement-gmail"
            current.docs["gmail"]["version"] += 1
        return fake_n8n(job)

    _, detail, _, summary_calls = _run_with_n8n(client, monkeypatch, n8n)
    assert len(summary_calls) == 1
    assert detail["summaryEmail"] == "not_sent"
    assert detail["reconnectApp"] == "gmail"
    assert current.docs["gmail"]["grantStatus"] == "granted"
    assert current.docs["gmail"]["n8nCredentialId"] == "replacement-gmail"
    assert current.docs["gmail"]["version"] == 2


@pytest.mark.parametrize(
    ("docker", "expected"),
    [
        ("auth_401", "gmail"),
        ("timeout", None),
        ("unreadable", None),
        ("stderr_401", None),
        ("http_500", None),
        ("other_node_401", None),
        ("success", None),
    ],
)
def test_summary_reconnect_classification_table(docker, expected):
    from app.live_jobs import summary_reconnect

    job = _summary_job()
    trigger, send = (n["name"] for n in job["nodes"])
    cases = {
        "auth_401": _execution({trigger: _ran({}), send: _broke(**AUTH_401)}, ok=False),
        "timeout": DockerExecutionResult(stage="execute", status="timeout"),
        "unreadable": DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout="not-json"),
        "stderr_401": DockerExecutionResult(
            stage="execute", status="ok", returncode=1, stdout='{"data":{"resultData":{"runData":{}}}}',
            stderr="HTTP 401 Unauthorized",
        ),
        "http_500": _execution(
            {trigger: _ran({}), send: _broke(name="NodeApiError", httpCode="500")}, ok=False,
        ),
        "other_node_401": _execution({trigger: _broke(**AUTH_401), send: _ran({})}, ok=False),
        "success": _execution({trigger: _ran({}), send: _ran({})}),
    }
    sample = cases[docker]
    assert summary_sent(job, sample) is (docker == "success")
    assert summary_reconnect(job, sample) == expected
