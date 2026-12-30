"""Tests for reconnectApp hint propagation on per-email Sheets runs."""

from app import runs
from app.trial_runner import DockerExecutionResult
from test_activation import BASE, confirm, owner, preview  # noqa: F401
from test_live_jobs import A, B, LedgerRows, _broke, _execution, _ran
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


def _make_n8n(*ids, failures=None):
    failures = failures or {}

    def n8n(job):
        names = [n["name"] for n in job["nodes"]]
        if len(names) == 2 and job["nodes"][1]["parameters"].get("operation") == "getAll":
            failure = failures.get(("search", None))
            if failure is not None:
                return _execution({names[0]: _ran({}), names[1]: _broke(**failure)}, ok=False)
            items = [{"id": i, "From": f"{i}@example.test", "Subject": "Invoice"} for i in ids]
            return _execution({names[0]: _ran({}), names[1]: _ran(*items)})
        message_id = job["nodes"][1]["parameters"]["messageId"]
        kind = "write" if len(names) == 5 else "label"
        failure = failures.get((kind, message_id))
        if failure is None:
            return _execution({name: _ran({}) for name in names})
        if failure == "timeout":
            return DockerExecutionResult(stage="execute", status="timeout")
        node, error = failure
        broken = names.index(node)
        data = {name: _ran({}) for name in names[:broken]}
        data[node] = _broke(**error)
        return _execution(data, ok=False)

    return n8n


def _run_with_n8n(client, monkeypatch, n8n):
    def execute(job, *, before_execute, **_kwargs):
        assert before_execute()
        if job["nodes"][1]["parameters"].get("operation") == "send":
            return _execution({node["name"]: _ran({}) for node in job["nodes"]})
        return n8n(job)

    monkeypatch.setattr(runs, "execute_workflow_in_container", execute)
    started = client.post(BASE + "/runs", json={"revision": REVISION})
    assert started.status_code == 202, started.json()
    run_id = started.json()["runId"]
    detail = client.get(f"/api/v1/runs/{run_id}").json()
    history_list = client.get(BASE + "/runs").json()
    return run_id, detail, history_list


def test_gmail_search_401_sets_reconnect_app_and_preserves_generic_error(owner, monkeypatch):  # noqa: F811
    client, _, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _make_n8n(failures={("search", None): AUTH_401})
    run_id, detail, history_list = _run_with_n8n(client, monkeypatch, n8n)
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_failed"
    assert detail["needsReview"] is False
    assert detail["reconnectApp"] == "gmail"
    assert [app for app, _ in reconnected] == ["gmail"]
    assert "secret-token" not in str(detail)
    assert history_list[0]["runId"] == run_id
    assert history_list[0]["reconnectApp"] == "gmail"


def test_sheets_append_401_sets_reconnect_app(owner, monkeypatch):  # noqa: F811
    client, _, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _make_n8n(A, failures={("write", A): ("Append Excel", AUTH_401)})
    run_id, detail, history_list = _run_with_n8n(client, monkeypatch, n8n)
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert detail["needsReview"] is True
    assert detail["reconnectApp"] == "sheets"
    assert [app for app, _ in reconnected] == ["sheets"]
    assert "secret-token" not in str(detail)
    assert history_list[0]["runId"] == run_id
    assert history_list[0]["reconnectApp"] == "sheets"


def test_gmail_mark_401_sets_reconnect_app_and_keeps_written_count(owner, monkeypatch):  # noqa: F811
    client, _, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _make_n8n(A, failures={("write", A): ("Mark Processed", AUTH_401)})
    run_id, detail, history_list = _run_with_n8n(client, monkeypatch, n8n)
    assert detail["status"] == "succeeded"
    assert detail["error"] is None
    assert detail["needsReview"] is False
    assert detail["counts"] == {"found": 1, "written": 1, "skipped": 0}
    assert detail["reconnectApp"] == "gmail"
    assert [app for app, _ in reconnected] == ["gmail"]
    assert history_list[0]["runId"] == run_id
    assert history_list[0]["reconnectApp"] == "gmail"


def test_partial_unknown_with_reconnect_preserves_held_and_lease(owner, monkeypatch):  # noqa: F811
    client, history, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _make_n8n(
        A, B,
        failures={
            ("write", A): "timeout",
            ("write", B): ("Append Excel", AUTH_401),
        },
    )
    run_id, detail, history_list = _run_with_n8n(client, monkeypatch, n8n)
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert detail["needsReview"] is True
    assert detail["held"] == [
        {"sender": f"{A}@example.test", "subject": "Invoice"},
        {"sender": f"{B}@example.test", "subject": "Invoice"},
    ]
    assert detail["reconnectApp"] == "sheets"
    assert [app for app, _ in reconnected] == ["sheets"]
    assert history.rows[0]["leaseHeld"] is True
    assert history_list[0]["runId"] == run_id
    assert history_list[0]["reconnectApp"] == "sheets"


def test_unrelated_failure_and_legacy_row_have_none_reconnect_app(owner, monkeypatch):  # noqa: F811
    client, history, _, _, reconnected = _setup_sheets_owner(owner, monkeypatch)
    n8n = _make_n8n(A, failures={("write", A): ("Append Excel", {"name": "NodeApiError", "httpCode": "500"})})
    run_id, detail, history_list = _run_with_n8n(client, monkeypatch, n8n)
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_outcome_unknown"
    assert detail["reconnectApp"] is None
    assert reconnected == []
    assert history_list[0]["reconnectApp"] is None

    # Simulate legacy persisted run document without reconnectApp field.
    history.rows[0].pop("reconnectApp", None)
    legacy_detail = client.get(f"/api/v1/runs/{run_id}").json()
    legacy_history = client.get(BASE + "/runs").json()
    assert legacy_detail["reconnectApp"] is None
    assert legacy_history[0]["reconnectApp"] is None
