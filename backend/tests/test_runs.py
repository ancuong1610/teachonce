from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier, Lock
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from app import runs
from app.connection_evidence import connection_evidence
from app.core.config import settings
from app.main import app

DRAFT_ID = "c" * 32
BASE = f"/api/v1/drafts/{DRAFT_ID}/runs"
REVISION = 7


def _matches(doc, query):
    for key, expected in query.items():
        field, _, nested = key.partition(".")
        actual = doc.get(field)
        if nested:
            actual = (actual or {}).get(nested)
        if isinstance(expected, dict) and "$gt" in expected:
            if actual is None or actual <= expected["$gt"]:
                return False
        elif isinstance(expected, dict) and "$lte" in expected:
            if actual is None or actual > expected["$lte"]:
                return False
        elif isinstance(expected, dict) and "$exists" in expected:
            present = key in doc
            if present != bool(expected["$exists"]):
                return False
        elif actual != expected:
            return False
    return True


class Cursor(list):
    def sort(self, key, direction):
        super().sort(key=lambda row: row[key], reverse=direction == -1)
        return self

    def limit(self, limit):
        return self[:limit]


class Collection:
    def __init__(self):
        self.rows = []
        self.lock = Lock()

    def find(self, query):
        with self.lock:
            return Cursor(deepcopy(row) for row in self.rows if _matches(row, query))

    def find_one(self, query, projection=None):
        return next(iter(self.find(query)), None)

    def insert_one(self, row):
        with self.lock:
            if row.get("leaseHeld") and "lineageId" in row and any(
                other.get("lineageId") == row["lineageId"] and other.get("leaseHeld")
                for other in self.rows
            ):
                raise DuplicateKeyError("duplicate held lease")
            self.rows.append(deepcopy(row))

    def find_one_and_update(self, query, updates, return_document=ReturnDocument.BEFORE):
        with self.lock:
            for row in self.rows:
                if _matches(row, query):
                    before = deepcopy(row)
                    row.update(deepcopy(updates["$set"]))
                    return deepcopy(row) if return_document == ReturnDocument.AFTER else before
        return None

    update_one = find_one_and_update


@pytest.fixture
def env(monkeypatch):
    draft = {
        "_id": "test-draft",
        "draftId": DRAFT_ID,
        "revision": REVISION,
        "status": "approved",
        "state": {"provider": "ai", "draft": "private workflow"},
    }
    drafts, history = Collection(), Collection()
    drafts.rows.append(draft)
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    for name, value in {
        "live_run_enabled": True,
        "live_run_container_name": "live-n8n-test",
        "live_run_gmail_credential_id": "gmail-private-ref",
        "live_run_excel_credential_id": "excel-private-ref",
        "live_run_workbook_id": "live-workbook",
        "live_run_worksheet_id": "live-worksheet",
        "live_run_label_id": "handled-label",
        "trial_workbook_id": "isolated-trial-workbook",
    }.items():
        monkeypatch.setattr(settings, name, value)
    return TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)), draft, history


@pytest.mark.parametrize("body", [
    {"revision": "7"},
    {"revision": True},
    {"revision": 0},
    {"revision": 2**65},
    {"revision": 7, "workbookId": "sensitive request content"},
])
def test_bad_request_does_not_echo_input(env, body):
    client, _, history = env
    response = client.post(BASE, json=body)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid run request"}
    assert not history.rows


def test_lookup_rejects_malformed_and_unknown_ids(env):
    client, _, _ = env
    assert client.get("/api/v1/runs/invalid").status_code == 422
    assert client.get(f"/api/v1/runs/{'0' * 32}").status_code == 404
    assert client.get(f"/api/v1/drafts/{'0' * 32}/runs").status_code == 404
    assert client.get(BASE + "?limit=0").status_code == 422


def test_requires_current_approval_before_setup(env, monkeypatch):
    client, draft, history = env
    factory = Mock()
    monkeypatch.setattr(runs, "get_run_runner", factory)
    assert client.post(BASE, json={"revision": REVISION - 1}).status_code == 409
    draft["status"] = "tested"
    assert client.post(BASE, json={"revision": REVISION}).status_code == 409
    factory.assert_not_called()
    assert not history.rows


@pytest.mark.parametrize("trigger", ["manual", "schedule"])
def test_outdated_approved_draft_is_refused_before_reserving_run(env, monkeypatch, trigger):
    _, draft, history = env
    before = deepcopy(draft)
    reason = "This workflow was made with an older setup. Record the task again."
    check = Mock(return_value=reason)
    factory = Mock(return_value=Mock())
    monkeypatch.setattr(runs, "_outdated_reason", check, raising=False)
    monkeypatch.setattr(runs, "get_run_runner", factory)
    with pytest.raises(HTTPException) as exc:
        runs.reserve_run(DRAFT_ID, REVISION, trigger=trigger)
    assert exc.value.status_code == 409
    assert exc.value.detail == {"code": "draft_outdated", "message": reason}
    check.assert_called_once_with(draft["state"])
    factory.assert_not_called()
    assert not history.rows
    assert draft == before


def test_outdated_check_is_not_used_when_live_runs_are_off(env, monkeypatch):
    client, _, history = env
    monkeypatch.setattr(settings, "live_run_enabled", False)
    check = Mock(side_effect=AssertionError("disabled runs must not load a provider"))
    monkeypatch.setattr(runs, "_outdated_reason", check, raising=False)
    response = client.post(BASE, json={"revision": REVISION})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "run_not_configured"
    check.assert_not_called()
    assert not history.rows


@pytest.mark.parametrize("condition", ["disabled", "missing destination", "missing live workbook", "no executor"])
def test_unavailable_setup_does_not_accept_a_run(env, monkeypatch, condition):
    client, _, history = env
    if condition == "disabled":
        monkeypatch.setattr(settings, "live_run_enabled", False)
    elif condition == "missing destination":
        monkeypatch.setattr(settings, "live_run_worksheet_id", "")
    elif condition == "missing live workbook":
        monkeypatch.setattr(settings, "live_run_workbook_id", "")
    factory = Mock(wraps=runs.get_run_runner)
    monkeypatch.setattr(runs, "get_run_runner", factory)
    response = client.post(BASE, json={"revision": REVISION})
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "run_not_configured", "message": "Live runs are not set up yet"}}
    assert factory.call_count == (1 if condition == "no executor" else 0)
    assert not history.rows


def test_terminal_success_has_redacted_counts_and_history(env, monkeypatch):
    client, draft, history = env
    runner = Mock(return_value=runs.RunOutcome(
        status="succeeded",
        counts=runs.RunCounts(found=5, written=2, skipped=3),
        verified_apps=["gmail", "excel"],
    ))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    first = client.post(BASE, json={"revision": REVISION})
    second = client.post(BASE, json={"revision": REVISION})
    assert first.status_code == second.status_code == 202
    run_id = second.json()["runId"]
    assert second.json() == {"runId": run_id, "status": "running"}
    runner.assert_called_with(
        run_id=run_id, draft_id=DRAFT_ID, revision=REVISION, state=draft["state"],
    )
    detail = client.get(f"/api/v1/runs/{run_id}").json()
    assert detail == {
        "runId": run_id, "draftId": DRAFT_ID, "trigger": "manual", "status": "succeeded",
        "startedAt": history.rows[1]["startedAt"], "finishedAt": history.rows[1]["finishedAt"],
        "counts": {"found": 5, "written": 2, "skipped": 3}, "error": None,
        "needsReview": False,
        "reconnectApp": None,
    }
    assert client.get(BASE + "?limit=1").json() == [detail]
    assert not any(row["leaseHeld"] for row in history.rows)
    assert client.get("/api/v1/connections").json() == [
        {"app": "gmail", "status": "connected", "grantStatus": "unavailable"}, {"app": "excel", "status": "connected", "grantStatus": "unavailable"},
    ]


def test_terminal_receipt_reads_are_uncached_and_show_late_reconnect(env, monkeypatch):
    client, _, history = env
    runner = Mock(return_value=runs.RunOutcome(
        status="succeeded", counts=runs.RunCounts(found=1, written=1),
    ))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    started = client.post(BASE, json={"revision": REVISION})
    assert started.status_code == 202
    run_id = started.json()["runId"]
    detail_url = f"/api/v1/runs/{run_id}"
    before = client.get(detail_url)
    before_history = client.get(BASE)
    assert before.json()["status"] == "succeeded"
    assert before.json()["reconnectApp"] is None
    assert before_history.json()[0]["reconnectApp"] is None

    # A fixed notice may finish after the terminal outcome was first read.
    row = next(row for row in history.rows if row["_id"] == run_id)
    row["reconnectApp"] = "gmail"
    after = client.get(detail_url)
    after_history = client.get(BASE)
    assert after.json() == {**before.json(), "reconnectApp": "gmail"}
    assert after_history.json() == [after.json()]
    for response in (before, before_history, after, after_history):
        assert response.status_code == 200
        assert response.headers.get("cache-control") == "no-store"


def test_two_workers_can_only_reserve_one_run(env, monkeypatch):
    _, _, history = env
    barrier = Barrier(2)
    runner = Mock()

    def factory(_):
        barrier.wait(timeout=3)
        return runner

    def reserve():
        tasks = BackgroundTasks()
        try:
            runs.start_run(DRAFT_ID, runs.StartRunRequest(revision=REVISION), tasks)
        except HTTPException as error:
            return error.status_code, len(tasks.tasks)
        return 202, len(tasks.tasks)

    monkeypatch.setattr(runs, "get_run_runner", factory)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: reserve(), range(2)))
    assert sorted(results) == [(202, 1), (409, 0)]
    assert len(history.rows) == 1
    runner.assert_not_called()


def test_expiry_keeps_lease_and_prevents_delayed_dispatch(env, monkeypatch):
    client, _, history = env
    runner = Mock()
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    tasks = BackgroundTasks()
    response = runs.start_run(DRAFT_ID, runs.StartRunRequest(revision=REVISION), tasks)
    run_id = response["runId"]
    history.rows[0]["deadlineAt"] = 0

    detail = client.get(f"/api/v1/runs/{run_id}").json()
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert history.rows[0]["leaseHeld"]
    assert client.post(BASE, json={"revision": REVISION}).status_code == 409
    task = tasks.tasks[0]
    task.func(*task.args)
    runner.assert_not_called()


def test_unknown_runner_exception_preserves_lease_and_hides_message(env, monkeypatch, caplog):
    client, _, history = env
    runner = Mock(side_effect=RuntimeError("secret connector output"))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    first = client.post(BASE, json={"revision": REVISION})
    detail = client.get(f"/api/v1/runs/{first.json()['runId']}")
    assert detail.json()["error"]["code"] == "run_outcome_unknown"
    assert "secret connector output" not in detail.text + caplog.text
    assert client.post(BASE, json={"revision": REVISION}).status_code == 409
    assert history.rows[0]["leaseHeld"]
    assert runner.call_count == 1


def test_confirmed_terminal_failure_releases_lease_without_retrying(env, monkeypatch):
    client, _, history = env
    runner = Mock(return_value=runs.RunOutcome(status="failed"))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    first = client.post(BASE, json={"revision": REVISION})
    detail = client.get(f"/api/v1/runs/{first.json()['runId']}").json()
    assert detail["error"]["code"] == "run_failed"
    assert not history.rows[0]["leaseHeld"]
    assert runner.call_count == 1
    assert client.post(BASE, json={"revision": REVISION}).status_code == 202
    assert runner.call_count == 2


def test_approval_is_rechecked_before_dispatch(env, monkeypatch):
    client, draft, history = env
    runner = Mock()
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    tasks = BackgroundTasks()
    response = runs.start_run(DRAFT_ID, runs.StartRunRequest(revision=REVISION), tasks)
    draft["revision"] += 1
    task = tasks.tasks[0]
    task.func(*task.args)
    runner.assert_not_called()
    detail = client.get(f"/api/v1/runs/{response['runId']}").json()
    assert detail["error"]["code"] == "draft_changed"
    assert not history.rows[0]["leaseHeld"]


def test_connections_require_matching_real_execution_evidence(env, monkeypatch):
    client, draft, _ = env
    monkeypatch.setattr(settings, "live_run_enabled", False)
    monkeypatch.setattr(settings, "trial_container_name", "trial-n8n-test")
    monkeypatch.setattr(settings, "trial_gmail_credential_id", "gmail-trial-ref")
    monkeypatch.setattr(settings, "trial_excel_credential_id", "excel-trial-ref")
    draft["trialResult"] = {"status": "succeeded"}
    assert client.get("/api/v1/connections").json() == [
        {"app": "gmail", "status": "not_checked", "grantStatus": "unavailable"}, {"app": "excel", "status": "not_checked", "grantStatus": "unavailable"},
    ]
    draft["verifiedConnections"] = {
        "gmail": connection_evidence("gmail", "trial-n8n-test", "gmail-trial-ref"),
    }
    assert client.get("/api/v1/connections").json() == [
        {"app": "gmail", "status": "connected", "grantStatus": "unavailable"}, {"app": "excel", "status": "not_checked", "grantStatus": "unavailable"},
    ]
    monkeypatch.setattr(settings, "trial_gmail_credential_id", "new-gmail-ref")
    monkeypatch.setattr(settings, "trial_excel_credential_id", "")
    assert client.get("/api/v1/connections").json() == [
        {"app": "gmail", "status": "not_checked", "grantStatus": "unavailable"}, {"app": "excel", "status": "not_connected", "grantStatus": "unavailable"},
    ]


def test_storage_errors_are_generic(env, monkeypatch):
    client, _, _ = env
    factory = Mock(side_effect=PyMongoError("secret connection URI"))
    monkeypatch.setattr(runs, "runs_collection", factory)
    response = client.post(BASE, json={"revision": REVISION})
    assert response.status_code == 503
    assert response.json() == {"detail": "Run storage unavailable"}


def test_late_executor_success_cannot_release_an_expired_lease(env, monkeypatch):
    client, _, history = env
    monkeypatch.setattr(runs, "_now_ms", lambda: 1000)

    def runner(**_):
        monkeypatch.setattr(runs, "_now_ms", lambda: history.rows[0]["deadlineAt"] + 1)
        return runs.RunOutcome(status="succeeded")

    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    accepted = client.post(BASE, json={"revision": REVISION})
    detail = client.get(f"/api/v1/runs/{accepted.json()['runId']}").json()
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert history.rows[0]["leaseHeld"]
    assert client.post(BASE, json={"revision": REVISION}).status_code == 409


def test_replacement_draft_shares_lineage_lease_and_history(env, monkeypatch):
    client, old_draft, history = env
    new_draft_id = "d" * 32
    new_draft = {
        "_id": "replacement-draft",
        "draftId": new_draft_id,
        "replacesDraftId": DRAFT_ID,
        "revision": 8,
        "status": "approved",
        "state": {"provider": "ai", "draft": "replacement workflow"},
    }
    runs.drafts_collection().rows.append(new_draft)

    # Predecessor ends with unknown outcome and holds the lineage lease.
    runner = Mock(return_value=runs.RunOutcome(status="unknown"))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    first = client.post(BASE, json={"revision": REVISION})
    assert first.status_code == 202
    first_id = first.json()["runId"]
    assert history.rows[0]["lineageId"] == DRAFT_ID

    # Replacement draft is blocked by predecessor's held lineage lease.
    blocked = client.post(f"/api/v1/drafts/{new_draft_id}/runs", json={"revision": 8})
    assert blocked.status_code == 409

    # Skipped run recorded on the replacement draft stores lineageId too.
    skipped_id = runs.record_skipped_run(
        new_draft_id, 8, reason="a previous run is still active or needs review",
    )
    assert skipped_id is not None

    # History from replacement draft shows both runs newest-first, keeping each item's draftId.
    history_resp = client.get(f"/api/v1/drafts/{new_draft_id}/runs?limit=10")
    assert history_resp.status_code == 200
    items = history_resp.json()
    assert [item["runId"] for item in items] == [skipped_id, first_id]
    assert [item["draftId"] for item in items] == [new_draft_id, DRAFT_ID]
    assert items[1]["needsReview"] is True


def test_runs_without_lineage_id_do_not_crash(env, monkeypatch):
    client, _, history = env
    legacy_id = "e" * 32
    history.rows.append({
        "_id": legacy_id,
        "draftId": DRAFT_ID,
        "revision": REVISION,
        "trigger": "manual",
        "status": "failed",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "finishedAt": "2026-01-01T00:01:00+00:00",
        "deadlineAt": 0,
        "executionStarted": True,
        "leaseHeld": True,
        "counts": None,
        "errorCode": "run_outcome_unknown",
    })
    assert client.get(f"/api/v1/runs/{legacy_id}").status_code == 200
    assert client.post(f"/api/v1/runs/{legacy_id}/acknowledge").status_code == 200
    assert client.get(BASE).json() == []
    runner = Mock(return_value=runs.RunOutcome(status="succeeded"))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    assert client.post(BASE, json={"revision": REVISION}).status_code == 202


def test_runs_collection_creates_lineage_indexes(monkeypatch):
    created = []

    class FakeCollection:
        def with_options(self, **_kwargs):
            return self

        def create_index(self, keys, **kwargs):
            created.append((keys, kwargs))

    class FakeDB:
        runs = FakeCollection()

    class FakeDrafts:
        database = FakeDB()

    runs.runs_collection.cache_clear()
    try:
        monkeypatch.setattr(runs, "drafts_collection", lambda: FakeDrafts())
        runs.runs_collection()
    finally:
        runs.runs_collection.cache_clear()

    assert (
        "lineageId",
        {
            "name": "one_held_run_per_lineage",
            "unique": True,
            "partialFilterExpression": {"leaseHeld": True},
        },
    ) in created
    assert ([("lineageId", 1), ("startedAt", -1)], {}) in created
