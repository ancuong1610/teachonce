import json

import pytest
from test_drafts import _create_ready_draft, env  # noqa: F401
from test_trial_no_duplicates import _workflow

from app import trial_runner as t
from app.draft_provider import get_draft_provider


def _with_gmail():
    workflow = _workflow()
    search = {"name": "Search", "type": "n8n-nodes-base.gmail",
              "parameters": {"resource": "message", "operation": "getAll"}}
    workflow["nodes"].insert(1, search)
    workflow["nodes"][2]["parameters"]["assignments"]["assignments"] = [
        {"name": "Subject", "value": "={{ String($json.Subject ?? '') }}"},
        {"name": "Note", "value": "fixed"},
    ]
    link = lambda name: {"main": [[{"node": name, "type": "main", "index": 0}]]}  # noqa: E731
    workflow["connections"] = {"Start": link("Search"), "Search": link("Pick"), "Pick": link("Append")}
    return workflow


def _preview_workflow():
    return t.prepare_trial_workflow(_with_gmail(), workflow_id=t.trial_workflow_id(), preview=True)


def _check(workflow):
    t.validate_trial_workflow(workflow, spreadsheet="sheets", preview=True)


def _stdout(**items):
    run = lambda rows: [{"executionStatus": "success",  # noqa: E731
                         "data": {"main": [[{"json": row} for row in rows]]}}]
    return json.dumps({"finished": True, "status": "success", "data": {"resultData": {
        "runData": {name: run(rows) for name, rows in items.items()}}}})


def test_preview_keeps_no_node_that_can_write():
    workflow = _preview_workflow()
    assert [n["name"] for n in workflow["nodes"]] == ["Start", "Search", "Pick"]
    assert workflow["connections"]["Pick"] == {"main": [[]]}
    _check(workflow)


def test_preview_refuses_a_spreadsheet_node():
    workflow = _preview_workflow()
    workflow["nodes"].append(_workflow()["nodes"][-1])
    with pytest.raises(t.TrialSafetyError):
        _check(workflow)


def test_preview_pairs_the_newest_email_with_its_row():
    emails = [{"Subject": "Invoice 7", "From": "a@example.test", "payload": "not shown"},
              {"Subject": "Older"}]
    out = _stdout(Start=[{}], Search=emails,
                  Pick=[{"Subject": "Invoice 7", "Note": "fixed"}, {"Subject": "Older", "Note": "fixed"}])
    result = t._parse_preview_result(_preview_workflow(), 0, out, "")
    assert result.status == "succeeded" and result.email_count == 2
    assert result.email == {"From": "a@example.test", "Subject": "Invoice 7"}
    assert result.columns == [
        {"name": "Subject", "source": "Subject", "value": "Invoice 7"},
        {"name": "Note", "source": None, "value": "fixed"},
    ]


def test_preview_with_no_email_and_with_a_failure():
    workflow = _preview_workflow()
    empty = t._parse_preview_result(workflow, 0, _stdout(Start=[{}], Search=[]), "")
    assert empty.status == "succeeded" and empty.email is None
    assert t._parse_preview_result(workflow, 1, "", "boom").status == "failed"
    no_data = json.dumps({"finished": True, "status": "success", "data": {"resultData": {}}})
    assert t._parse_preview_result(workflow, 0, no_data, "").status == "failed"


def test_preview_endpoint_changes_nothing(env, monkeypatch):
    collection, _, client = env
    draft = _create_ready_draft(client)
    url = f"/api/v1/drafts/{draft['draftId']}/preview"
    # The simulated provider has nothing real to read, so it must not make values up.
    assert client.post(url, json={"revision": draft["revision"]}).json() == {
        "detail": {"code": "preview_unavailable"}}

    provider = get_draft_provider()
    result = t.PreviewResult(status="succeeded", email_count=1, email={"Subject": "s"}, columns=[])
    monkeypatch.setattr(type(provider), "preview_trial", lambda self, state: result)
    before = collection.find_one({"draftId": draft["draftId"]})
    response = client.post(url, json={"revision": draft["revision"]})
    assert response.json() == {"emailCount": 1, "email": {"Subject": "s"}, "columns": []}
    assert response.headers["cache-control"] == "no-store"
    assert collection.find_one({"draftId": draft["draftId"]}) == before
    assert client.post(url, json={"revision": draft["revision"] + 1}).status_code == 409


def test_preview_reads_a_full_message_and_shows_the_line_with_the_amount():
    workflow = _preview_workflow()
    picked = next(n for n in workflow["nodes"] if n["name"] == "Pick")
    picked["parameters"]["assignments"]["assignments"] = [
        {"name": "From", "value": "={{ $json.headers?.from ?? $json.from?.text }}"},
        {"name": "Amount", "value": "={{ String($json.subject) + String($json.text) }}"},
    ]
    email = {"from": {"text": "a@example.test"}, "subject": "Invoice", "date": "2026-12-24",
             "text": "Hello\n" + "filler\n" * 200 + "Total: 249,00 EUR\n", "html": "<p>x</p>"}
    out = _stdout(Start=[{}], Search=[email],
                  Pick=[{"From": "a@example.test", "Amount": "249,00 EUR"}])
    result = t._parse_preview_result(workflow, 0, out, "")
    assert [c["source"] for c in result.columns] == ["From", "snippet"]
    assert result.email == {"From": "a@example.test", "Subject": "Invoice",
                            "internalDate": "2026-12-24", "snippet": "Total: 249,00 EUR"}
