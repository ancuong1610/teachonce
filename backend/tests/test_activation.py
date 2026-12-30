from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import activation, runs, schedules
from app.runs import _maybe_send_failure_email as _actual_failure_email
from app.core.config import settings
from app.main import app
from test_runs import Collection, DRAFT_ID, REVISION
from test_schedules import ScheduleCollection, NOW, DUE, CONFIG, _inline

BASE = f"/api/v1/drafts/{DRAFT_ID}"
ORIGIN = {"Origin": "http://localhost:5173"}
# Fingerprint saved by the old context for this fixture with env-only Gmail.
LEGACY_MANUAL_FINGERPRINT = "ad5c53b1ebdcd28f4213a5984cdb7d1debb02e34784459aa6c35e1fba0f12030"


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
    ("token", "activation_expired"), ("revision", None), ("expiry", "activation_expired"),
    ("target", "activation_drift"), ("grant", "activation_drift"), ("state", "activation_drift"),
    ("newer", "activation_expired"), ("confirm", None),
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


def test_manual_sheets_binding_is_marked_unknown_and_gmail_reconnect_never_falls_back(owner, monkeypatch):
    client, _, _, bindings, _, _, _ = owner
    monkeypatch.setattr(settings, "live_run_sheets_credential_id", "manual-sheets")
    managed_sheets = bindings.rows.pop(1)
    snapshot = preview(client)
    assert snapshot["summary"]["accounts"][1] == {"app": "sheets", "account": None}
    bindings.rows.append(managed_sheets)
    managed_gmail = bindings.rows.pop(0)
    managed_gmail["grantStatus"] = "reconnect"
    bindings.rows.append(managed_gmail)
    response = client.get(BASE + f"/activation?revision={REVISION}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert response.json()["detail"]["app"] == "gmail"


def test_get_activation_rejects_missing_gmail_binding_even_with_env_id_and_live_off(owner, monkeypatch):
    client, draft, history, bindings, schedule, factory, email = owner
    monkeypatch.setattr(settings, "live_run_enabled", False)
    bindings.rows.pop(0)  # remove managed gmail binding; env live_run_gmail_credential_id is still set
    response = client.get(BASE + f"/activation?revision={REVISION}")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert response.json()["detail"]["app"] == "gmail"
    assert "activationSnapshot" not in draft
    assert not history.rows and not schedule.rows
    factory.assert_not_called()
    email.assert_not_called()


def test_activate_rejects_when_gmail_binding_removed_after_snapshot(owner):
    client, draft, history, bindings, schedule, factory, email = owner
    token = preview(client)["snapshotToken"]
    bindings.rows.pop(0)  # remove managed gmail binding after snapshot capture
    draft["activationSnapshot"]["fingerprint"] = LEGACY_MANUAL_FINGERPRINT
    response = confirm(client, token)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert response.json()["detail"]["app"] == "gmail"
    assert "activation" not in draft
    assert not history.rows and not schedule.rows
    factory.assert_not_called()
    email.assert_not_called()


def test_schedule_enable_rejects_legacy_env_only_gmail_activation(owner):
    client, draft, history, bindings, schedule, factory, _ = owner
    draft["activation"] = {"fingerprint": LEGACY_MANUAL_FINGERPRINT}
    bindings.rows.pop(0)  # remove managed gmail binding; env live_run_gmail_credential_id is still set
    response = client.put(BASE + "/schedule", json=CONFIG)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_needed"
    assert response.json()["detail"]["app"] == "gmail"
    assert not schedule.rows
    assert not history.rows
    factory.assert_not_called()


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


@pytest.mark.parametrize("guard_result", [False, RuntimeError("binding changed")])
def test_guard_after_verified_import_refuses_execute_and_cleans_up(guard_result):
    from app import trial_runner
    from test_trial_runner import FakeDockerRunner, _workflow_with_credential_refs

    workflow = _workflow_with_credential_refs()
    docker = FakeDockerRunner({"returncode": 0})

    def guard():
        assert "export:workflow" in docker.commands[-1]
        assert trial_runner._get_container_lock("activation-guard-test").locked()
        if isinstance(guard_result, Exception):
            raise guard_result
        return guard_result

    result = trial_runner.execute_workflow_in_container(
        workflow, container="activation-guard-test", workflow_id=workflow["id"],
        timeout_seconds=30, runner=docker, before_execute=guard,
    )
    assert result.status == "guard_rejected"
    assert not any("execute" in command for command in docker.commands)
    assert "rm" in docker.commands[-1]
    assert all(not path.exists() for path in docker.captured_host_paths)


def test_expired_sheets_run_never_notifies_using_excel_settings(owner, monkeypatch):
    client, _, history, _, _, _, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    run_id, _ = runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    history.rows[0]["deadlineAt"] = runs._now_ms() - 1
    monkeypatch.setattr(settings, "spreadsheet", "excel")
    monkeypatch.setattr(runs, "_live_settings", lambda: runs.LiveRunSettings("excel-container", "different-account"))
    send = Mock(return_value=True)
    monkeypatch.setattr(runs, "send_failure_email", send)
    monkeypatch.setattr(runs, "_dispatch_failure_email_async", lambda collection, run_id, draft_id: (
        _actual_failure_email(collection, run_id, draft_id)
    ))
    runs._expire_run(history, history.rows[0])
    assert history.rows[0]["errorCode"] == "run_outcome_unknown"
    assert history.rows[0]["leaseHeld"]
    send.assert_not_called()



def test_live_and_notification_runners_thread_late_guard(monkeypatch):
    from app import live_runner, trial_runner

    result = live_runner.parse_live_execution_result(
        {"nodes": []},
        trial_runner.DockerExecutionResult(stage="import", status="guard_rejected"),
        spreadsheet="sheets",
    )
    assert result == live_runner.LiveExecutionResult(
        status="failed", found=0, written=0, skipped=0, error_code="activation_drift",
    )

    seen = {}

    def fake_exec(workflow, **kwargs):
        seen["guard"] = kwargs.get("before_execute")
        assert seen["guard"]() is False
        return trial_runner.DockerExecutionResult(stage="import", status="guard_rejected")

    monkeypatch.setattr(live_runner, "execute_workflow_in_container", fake_exec)
    sent = live_runner.send_notification_email(
        kind="failure",
        container="live-test",
        gmail_credential_id="private-gmail",
        send_to="owner@example.test",
        before_execute=lambda: False,
    )
    assert sent is False
    assert callable(seen["guard"])


def test_sheets_late_guard_covers_live_run_and_notifications(owner, monkeypatch):
    client, draft, history, bindings, _, factory, email = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200

    # Live run: revoke grant right before execute via _RUN_BEFORE_EXECUTE.
    def revoking_runner(**_kwargs):
        guard = runs._RUN_BEFORE_EXECUTE.get()
        assert callable(guard)
        assert guard() is True
        bindings.rows[0]["version"] += 1
        assert guard() is False
        return runs.RunOutcome(status="failed", error_code="activation_drift")

    factory.return_value = revoking_runner
    _, dispatch = runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    dispatch()
    assert history.rows[0]["errorCode"] == "activation_drift"
    assert history.rows[0]["counts"] == {"found": 0, "written": 0, "skipped": 0}
    assert not history.rows[0]["leaseHeld"]
    email.assert_not_called()

    # Restore valid activation for notification guard checks.
    bindings.rows[0]["version"] = 1
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    captured_guards = {}

    def capture_send(name):
        def _send(**kwargs):
            captured_guards[name] = kwargs.get("before_execute")
            assert callable(captured_guards[name])
            assert captured_guards[name]() is True
            return True
        return _send

    monkeypatch.setattr(runs, "send_failure_email", capture_send("failure"))
    monkeypatch.setattr(runs, "send_no_new_invoices_email", capture_send("no_new"))

    # Skipped run (no activationFingerprint) uses current valid approval/consent and wires late guard.
    skipped_id = runs.record_skipped_run(
        DRAFT_ID, REVISION, reason="a previous run is still active or needs review",
    )
    assert skipped_id is not None
    # record_skipped_run called mocked _maybe_send_failure_email; invoke real helper directly.
    _actual_failure_email(history, skipped_id, DRAFT_ID)
    assert captured_guards["failure"]() is True
    monkeypatch.setattr(settings, "live_run_enabled", False)
    assert captured_guards["failure"]() is False
    monkeypatch.setattr(settings, "live_run_enabled", True)
    monkeypatch.setattr(settings, "spreadsheet", "excel")
    assert captured_guards["failure"]() is False
    monkeypatch.setattr(settings, "spreadsheet", "sheets")
    draft["state"]["plan"] = "mutated"
    assert captured_guards["failure"]() is False
    draft["state"]["plan"] = "invoice"

    # Started run lacking activationFingerprint must never send failure email.
    started_id = "d" * 32
    history.rows.append({
        "_id": started_id, "draftId": DRAFT_ID, "lineageId": DRAFT_ID, "revision": REVISION,
        "trigger": "manual", "status": "failed", "startedAt": "now", "finishedAt": "now",
        "deadlineAt": runs._now_ms(), "executionStarted": True, "leaseHeld": True,
        "counts": None, "errorCode": "run_outcome_unknown",
    })
    send_mock = Mock(return_value=True)
    monkeypatch.setattr(runs, "send_failure_email", send_mock)
    _actual_failure_email(history, started_id, DRAFT_ID)
    send_mock.assert_not_called()

    # No-new-invoices email also wires late guard.
    setup = runs.LiveRunSettings(
        container="live-test", gmail_credential_id="private-gmail", label_id="handled",
        spreadsheet="sheets", sheets_credential_id="private-sheets",
        spreadsheet_id="target-sheet", sheet_name="Invoices",
    )
    ok_id = "e" * 32
    history.rows.append({
        "_id": ok_id, "draftId": DRAFT_ID, "lineageId": DRAFT_ID, "revision": REVISION,
        "trigger": "manual", "status": "succeeded", "startedAt": "now", "finishedAt": "now",
        "deadlineAt": runs._now_ms(), "executionStarted": True, "leaseHeld": False,
        "counts": {"found": 0, "written": 0, "skipped": 0}, "errorCode": None,
        "activationFingerprint": draft["activation"]["fingerprint"],
    })
    runs._maybe_send_no_new_invoices_email(history, ok_id, draft["state"], setup)
    assert captured_guards["no_new"]() is True
    bindings.rows[1]["version"] += 1
    assert captured_guards["no_new"]() is False


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"deadline_offset": -1}, False),
        ({"status": "succeeded"}, False),
        ({"leaseHeld": False}, False),
        ({}, True),
    ],
    ids=["expired_deadline", "terminal_status", "released_lease", "valid_running"],
)
def test_sheets_late_guard_requires_live_running_lease(owner, overrides, expected):
    client, draft, history, _, _, factory, _ = owner
    assert confirm(client, preview(client)["snapshotToken"]).status_code == 200
    seen = {}

    def checking_runner(**_kwargs):
        guard = runs._RUN_BEFORE_EXECUTE.get()
        assert callable(guard)
        row = history.rows[0]
        if "deadline_offset" in overrides:
            row["deadlineAt"] = runs._now_ms() + overrides["deadline_offset"]
        for key, value in overrides.items():
            if key != "deadline_offset":
                row[key] = value
        seen["allowed"] = guard()
        return runs.RunOutcome(status="succeeded")

    factory.return_value = checking_runner
    _, dispatch = runs.reserve_run(DRAFT_ID, REVISION, trigger="manual")
    dispatch()
    assert seen["allowed"] is expected
