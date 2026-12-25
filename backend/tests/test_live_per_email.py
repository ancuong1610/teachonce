"""A Sheets real run end to end through the API, with a fake n8n container."""

from types import SimpleNamespace

from app import connection_bindings, runs
from app.core.config import settings
from test_activation import BASE, confirm, owner, preview  # noqa: F401
from test_live_jobs import A, B, FakeN8n, LedgerRows, _execution, _ran
from test_live_runner import SEND_TO, _valid_raw_workflow
from test_runs import DRAFT_ID, REVISION

_real_get_run_runner = runs.get_run_runner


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
    assert run["notDone"] == 0
    assert "Held back: 1" in jobs[-1]["nodes"][1]["parameters"]["message"]
    failure_email.assert_not_called()
    assert n8n.appended == [A]


def test_a_manual_credential_cannot_start_a_real_run(owner):  # noqa: F811
    client, _, history, bindings, _, factory, _ = owner
    del bindings.rows[0]  # gmail now comes from the manual reference in the settings
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    response = client.post(BASE + "/runs", json={"revision": REVISION})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert not history.rows
    factory.assert_not_called()
