from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import activation, runs, schedules
from app.core.config import settings
from app.main import app
from test_runs import Collection, DRAFT_ID, REVISION
from test_schedules import ScheduleCollection, NOW, DUE, CONFIG, _inline

BASE = f"/api/v1/drafts/{DRAFT_ID}"
ORIGIN = {"Origin": "http://localhost:5173"}


@pytest.fixture
def owner(monkeypatch):
    drafts, history, bindings, schedule = Collection(), Collection(), Collection(), ScheduleCollection()
    draft = {"draftId": DRAFT_ID, "revision": REVISION, "status": "approved", "state": {"plan": "invoice"}}
    drafts.rows.append(draft)
    for name in ("gmail", "sheets"):
        bindings.rows.append({"_id": name, "grantStatus": "granted", "container": "live-test",
                              "n8nCredentialId": f"private-{name}", "subject": f"subject-{name}",
                              "account": f"{name}@example.test", "version": 1})
    for name, value in {
        "spreadsheet": "sheets", "live_run_enabled": True, "live_run_container_name": "live-test",
        "live_run_spreadsheet_id": "target-sheet", "live_run_sheet_name": "Invoices",
        "live_run_label_id": "handled", "google_dashboard_origin": ORIGIN["Origin"],
        "live_run_gmail_credential_id": "manual-gmail",
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(activation, "bindings_collection", lambda: bindings)
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    monkeypatch.setattr(runs, "_outdated_reason", lambda _: None)
    monkeypatch.setattr(runs, "_import_drafting", lambda: None)
    steps = [SimpleNamespace(capability=cap, config=[]) for cap in (
        "gmail.search_messages", "google_sheets.append_rows", "gmail.mark_processed", "gmail.send_message",
    )]
    steps[-1].config = [SimpleNamespace(field_path="sendTo", value="owner@example.test")]
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: SimpleNamespace(workflow_draft=SimpleNamespace(steps=steps)))
    monkeypatch.setattr(schedules, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(schedules, "schedules_collection", lambda: schedule)
    monkeypatch.setattr(schedules, "_now", lambda: NOW)
    factory = Mock(return_value=Mock(return_value=runs.RunOutcome(status="succeeded")))
    email = Mock()
    monkeypatch.setattr(runs, "get_run_runner", factory)
    monkeypatch.setattr(runs, "_maybe_send_failure_email", email)
    client = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000))
    return client, draft, history, bindings, schedule, factory, email


def preview(client):
    response = client.get(BASE + f"/activation?revision={REVISION}")
    assert response.status_code == 200, response.json()
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def confirm(client, token, **extra):
    return client.post(BASE + "/activate", headers=ORIGIN,
                       json={"revision": REVISION, "confirmed": True, "snapshotToken": token, **extra})


def test_reservations_need_consent_before_executor_or_run_record(owner):
    _, _, history, _, _, factory, _ = owner
    for trigger in ("manual", "schedule"):
        with pytest.raises(HTTPException) as error:
            runs.reserve_run(DRAFT_ID, REVISION, trigger=trigger)
        assert error.value.detail == activation.ACTIVATION_REQUIRED
    assert not history.rows
    factory.assert_not_called()


def test_master_off_can_save_consent_without_running(owner, monkeypatch):
    client, draft, history, _, _, factory, email = owner
    monkeypatch.setattr(settings, "live_run_enabled", False)
    snapshot = preview(client)
    assert not snapshot["activated"] and not snapshot["liveEnabled"]
    assert snapshot["summary"]["accounts"] == [
        {"app": "gmail", "account": "gmail@example.test"}, {"app": "sheets", "account": "sheets@example.test"}]
    assert snapshot["summary"]["effects"] == ["read", "append", "label", "send"]
    assert snapshot["summary"]["recipient"] == "owner@example.test"
    assert snapshot["summary"]["target"]["sheetName"] == "Invoices"
    token = snapshot["snapshotToken"]
    assert token not in str(draft) and "private-gmail" not in str(snapshot)
    assert confirm(client, token).json() == {
        "draftId": DRAFT_ID, "revision": REVISION, "activated": True, "liveEnabled": False}
    assert confirm(client, token).status_code == 409
    assert preview(client)["activated"]
    assert client.post(BASE + "/runs", json={"revision": REVISION}).status_code == 503
    factory.assert_not_called()
    email.assert_not_called()
    assert not history.rows
    assert draft["revision"] == REVISION and draft["status"] == "approved"


@pytest.mark.parametrize("change,code", [
    ("token", "activation_drift"), ("revision", None), ("expiry", "activation_expired"),
    ("target", "activation_drift"), ("grant", "activation_drift"), ("state", "activation_drift"),
    ("newer", "activation_drift"), ("confirm", None),
])
def test_stale_or_invalid_confirmation_fails(owner, monkeypatch, change, code):
    client, draft, history, bindings, _, factory, _ = owner
    token = preview(client)["snapshotToken"]
    extra = {}
    if change == "token":
        token = "wrong"
    elif change == "revision":
        extra["revision"] = REVISION - 1
    elif change == "expiry":
        draft["activationSnapshot"]["expiresAt"] = runs._now_ms() - 1
    elif change == "target":
        monkeypatch.setattr(settings, "live_run_sheet_name", "different")
    elif change == "grant":
        bindings.rows[0]["version"] += 1
    elif change == "state":
        draft["state"]["plan"] = "different"
    elif change == "confirm":
        extra["confirmed"] = False
    elif change == "newer":
        preview(client)
    response = confirm(client, token, **extra)
    assert response.status_code == (422 if change == "confirm" else 409)
    if code:
        assert response.json()["detail"]["code"] == code
    assert "activation" not in draft and not history.rows
    factory.assert_not_called()


@pytest.mark.parametrize("change", ["version", "id", "disconnect", "target", "revision"])
def test_activation_is_invalidated_by_grant_or_draft_drift(owner, monkeypatch, change):
    client, draft, history, bindings, _, factory, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    if change == "version":
        bindings.rows[0]["version"] += 1
    elif change == "id":
        bindings.rows[0]["n8nCredentialId"] = "new-private-ref"
    elif change == "disconnect":
        bindings.rows[0]["grantStatus"] = "not_connected"
    elif change == "target":
        monkeypatch.setattr(settings, "live_run_spreadsheet_id", "new-target")
    else:
        draft["revision"] += 1
    with pytest.raises(HTTPException) as error:
        runs.reserve_run(DRAFT_ID, draft["revision"], trigger="manual")
    assert error.value.detail["code"] == ("connection_needed" if change == "disconnect" else "activation_drift")
    assert not history.rows
    factory.assert_not_called()


def test_dispatch_rechecks_consent_and_never_uses_changed_account(owner):
    client, _, history, bindings, _, factory, email = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    _, dispatch = runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    bindings.rows[0]["version"] += 1
    dispatch()
    factory.return_value.assert_not_called()
    email.assert_not_called()
    assert history.rows[0]["errorCode"] == "activation_drift"
    assert history.rows[0]["counts"] == {"found": 0, "written": 0, "skipped": 0}
    assert not history.rows[0]["leaseHeld"]


def test_scheduled_drift_is_recorded_without_notice(owner):
    client, _, history, bindings, schedule, factory, email = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    assert client.put(BASE + "/schedule", json=CONFIG).status_code == 200
    factory.reset_mock()
    bindings.rows[1]["version"] += 1
    schedules._poll(schedule, NOW, DUE, Event(), _inline)
    assert len(history.rows) == 1
    row = history.rows[0]
    assert row["trigger"] == "schedule" and row["errorCode"] == "activation_drift"
    assert not row["leaseHeld"] and not row["executionStarted"]
    factory.assert_not_called()
    email.assert_not_called()


def test_activated_run_uses_the_captured_setup_and_lease(owner):
    client, _, history, _, _, factory, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    _, dispatch = runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    with pytest.raises(HTTPException) as error:
        runs.reserve_run(DRAFT_ID, REVISION, trigger="schedule")
    assert error.value.detail == runs.ACTIVE_RUN
    captured = factory.call_args.args[0]
    assert captured.gmail_credential_id == "private-gmail" and captured.sheet_name == "Invoices"
    dispatch()
    factory.return_value.assert_called_once()
    assert history.rows[0]["status"] == "succeeded" and not history.rows[0]["leaseHeld"]


def test_activation_local_access_and_exact_mutation_origin(owner):
    client, draft, _, _, _, _, _ = owner
    remote = TestClient(app, base_url="http://localhost:8000", client=("192.0.2.1", 80))
    assert remote.get(BASE + f"/activation?revision={REVISION}").status_code == 403
    assert "activationSnapshot" not in draft
    token = preview(client)["snapshotToken"]
    body = {"revision": REVISION, "confirmed": True, "snapshotToken": token}
    assert client.post(BASE + "/activate", json=body).status_code == 403
    assert remote.post(BASE + "/activate", headers=ORIGIN, json=body).status_code == 403
    assert "activation" not in draft


def test_manual_binding_is_marked_unknown_and_reconnect_never_falls_back(owner):
    client, _, _, bindings, _, _, _ = owner
    managed = bindings.rows.pop(0)
    snapshot = preview(client)
    assert snapshot["summary"]["accounts"][0] == {"app": "gmail", "account": None}
    managed["grantStatus"] = "reconnect"
    bindings.rows.append(managed)
    response = client.get(BASE + f"/activation?revision={REVISION}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert response.json()["detail"]["app"] == "gmail"


def test_grant_changed_during_consent_cas_rejects_success(owner, monkeypatch):
    client, _, history, bindings, _, factory, _ = owner
    token = preview(client)["snapshotToken"]
    drafts = runs.drafts_collection()
    update = drafts.find_one_and_update

    def race(*args, **kwargs):
        saved = update(*args, **kwargs)
        bindings.rows[0]["version"] += 1
        return saved

    monkeypatch.setattr(drafts, "find_one_and_update", race)
    response = confirm(client, token)
    assert response.status_code == 409 and response.json()["detail"] == activation.ACTIVATION_DRIFT
    with pytest.raises(HTTPException) as error:
        runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    assert error.value.detail == activation.ACTIVATION_DRIFT
    assert not history.rows
    factory.assert_not_called()


def test_schedule_enable_requires_activation(owner):
    client, _, _, _, schedule, factory, _ = owner
    response = client.put(BASE + "/schedule", json=CONFIG)
    assert response.status_code == 409 and response.json()["detail"] == activation.ACTIVATION_REQUIRED
    factory.assert_not_called()
    assert not schedule.rows


def test_unknown_lease_still_blocks_even_after_activation_drift(owner):
    client, _, _, bindings, _, factory, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    factory.return_value.return_value = runs.RunOutcome(status="unknown")
    _, dispatch = runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    dispatch()
    bindings.rows[0]["version"] += 1
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    with pytest.raises(HTTPException) as error:
        runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    assert error.value.detail == runs.ACTIVE_RUN
    factory.return_value.assert_called_once()


def test_summary_restores_real_sheets_draft(owner, monkeypatch):
    from pathlib import Path
    from app import ai_provider
    from teachonce_ai import drafting

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "ai" / "tests"))
    from test_sheets_invoice_mode import _StaticModel, _backend_packet

    packet = _backend_packet(description="Copy invoice emails to Google Sheets and email me@example.com")
    deps = drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=_StaticModel({
        "match": "gmail_invoices_to_excel", "emailSearch": "subject:invoice",
        "columns": ["From", "Subject", "Received date"], "summaryEmailTo": "me@example.com",
    }))
    created = drafting.create_draft(packet, draft_id=DRAFT_ID, dependencies=deps)
    ready = drafting.answer_questions(created, [
        {"id": q.id, "value": q.suggested_answer} for q in created.questions
    ], packet=packet, dependencies=deps)
    client, draft, _, _, _, _, _ = owner
    draft["state"] = ai_provider._to_backend_draft_result(ready).state
    monkeypatch.setattr(runs, "_import_drafting", lambda: drafting)
    monkeypatch.setattr(runs, "restore_ai_draft", ai_provider.restore_ai_draft)
    summary = preview(client)["summary"]
    assert summary["effects"] == ["read", "append", "label", "send"]
    assert summary["recipient"] == "me@example.com"
    assert summary["labelName"] is None


def test_get_does_not_report_active_when_grant_changes_during_snapshot(owner, monkeypatch):
    client, _, _, bindings, _, _, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    drafts = runs.drafts_collection()
    update = drafts.find_one_and_update

    def race(*args, **kwargs):
        saved = update(*args, **kwargs)
        bindings.rows[1]["version"] += 1
        return saved

    monkeypatch.setattr(drafts, "find_one_and_update", race)
    response = client.get(BASE + f"/activation?revision={REVISION}")
    assert response.status_code == 409 and response.json()["detail"] == activation.ACTIVATION_DRIFT
