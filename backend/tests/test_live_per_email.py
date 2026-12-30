"""A Sheets real run end to end through the API, with a fake n8n container."""

import pytest

from app import runs
from app.live_jobs import PerEmailResult
from test_activation import BASE, confirm, owner, preview  # noqa: F401
from test_live_jobs import A, B, FakeN8n, LedgerRows, _execution, _ran
from test_live_runner import SEND_TO, _valid_raw_workflow
from test_runs import DRAFT_ID, REVISION

def _sheets_workflow(*_args, confirmation, setup, **_kwargs):
    raw = _valid_raw_workflow()
    nodes = {node["name"]: node for node in raw["nodes"]}
    for name in ("Search Gmail", "Mark Processed", "Send Summary"):
        nodes[name]["credentials"]["gmailOAuth2"]["id"] = setup["gmailCredentialId"]
    nodes["Mark Processed"]["parameters"]["labelIds"] = [setup["labelId"]]
    nodes["Append Excel"].update(
        type="n8n-nodes-base.googleSheets", typeVersion=4.5,
        parameters={
            "resource": "sheet", "operation": "append",
            "documentId": {"__rl": True, "mode": "id", "value": setup["spreadsheetId"]},
            "sheetName": {"__rl": True, "mode": "name", "value": setup["sheetName"]},
            "columns": {"mappingMode": "autoMapInputData", "value": {}},
            "options": {"handlingExtraData": "error", "cellFormat": "RAW"},
        },
        credentials={"googleSheetsOAuth2Api": {"id": setup["sheetsCredentialId"], "name": "Sheets"}},
    )
    return raw


class FakeDrafting:
    class DraftingError(Exception):
        pass

    build_run_workflow = staticmethod(_sheets_workflow)


def test_a_sheets_run_writes_each_email_once_and_names_what_it_holds(owner, monkeypatch):  # noqa: F811
    client, _, history, _, _, _, failure_email = owner
    ledger = LedgerRows()
    monkeypatch.setattr(runs, "ledger_collection", lambda: ledger)
    monkeypatch.setattr(
        runs, "get_run_runner",
        lambda setup: runs._build_run_executor(setup, FakeDrafting(), object()),
    )
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200

    n8n = FakeN8n(A, B, failures={("write", B): "timeout"})
    jobs = []

    def execute(job, *, before_execute, **_kwargs):
        assert before_execute()
        jobs.append(job)
        if job["nodes"][1]["parameters"]["operation"] == "send":
            return _execution({node["name"]: _ran({}) for node in job["nodes"]})
        return n8n(job)

    monkeypatch.setattr(runs, "execute_workflow_in_container", execute)
    started = client.post(BASE + "/runs", json={"revision": REVISION})
    assert started.status_code == 202, started.json()
    run = client.get(f"/api/v1/runs/{started.json()['runId']}").json()
    assert (run["status"], run["needsReview"]) == ("failed", True)
    assert run["counts"] == {"found": 2, "written": 1, "skipped": 1}
    assert run["held"] == [{"sender": f"{B}@example.test", "subject": "Invoice"}]
    assert (run["notDone"], run["summaryEmail"]) == (0, "sent")
    assert "Held back: 1" in jobs[-1]["nodes"][1]["parameters"]["message"]
    failure_email.assert_not_called()
    assert n8n.appended == [A]


@pytest.mark.parametrize("left_ms, late_left_ms, attempts", [(50, 50, 0), (10**7, 10**7, 1), (10**7, 50, 1)])
def test_the_summary_needs_the_same_time_margin_as_a_job(owner, monkeypatch, left_ms, late_left_ms, attempts):  # noqa: F811
    setup = runs.LiveRunSettings(
        container="live-test", gmail_credential_id="private-gmail", sheets_credential_id="private-sheets",
        spreadsheet="sheets", spreadsheet_id="target-sheet", sheet_name="Invoices", label_id="handled",
    )
    now, executed = [0], []
    monkeypatch.setattr(runs, "_now_ms", lambda: now[0])
    monkeypatch.setattr(runs, "validate_live_workflow", lambda *_a, **_k: None)
    monkeypatch.setattr(runs, "ledger_collection", LedgerRows)
    monkeypatch.setattr(runs, "run_per_email", lambda *_a, **_k: PerEmailResult(found=1, written=1))
    monkeypatch.setattr(runs, "summary_workflow", lambda *_a, **_k: {"id": "summary"})
    monkeypatch.setattr(runs, "summary_sent", lambda _job, docker: docker)

    def execute(_job, *, before_execute, **_kwargs):
        executed.append(1)
        now[0] = deadline - late_left_ms  # the lock wait has passed
        return before_execute()

    monkeypatch.setattr(runs, "execute_workflow_in_container", execute)
    deadline = 10**9
    now[0] = deadline - left_ms
    token = runs._RUN_BEFORE_EXECUTE.set(lambda: True)
    try:
        outcome = runs._run_sheets_per_email(
            setup, {}, send_to=SEND_TO, run_id="b" * 32, draft_id=DRAFT_ID,
            deadline_ms=deadline, required_ms=1_000_000,
        )
    finally:
        runs._RUN_BEFORE_EXECUTE.reset(token)
    assert len(executed) == attempts
    assert outcome.summary_sent is (attempts == 1 and late_left_ms > 50)


def test_a_manual_credential_cannot_start_a_real_run(owner):  # noqa: F811
    client, _, history, bindings, _, factory, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    del bindings.rows[0]  # a previously activated workflow cannot fall back to manual Gmail
    response = client.post(BASE + "/runs", json={"revision": REVISION})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert not history.rows
    factory.assert_not_called()
