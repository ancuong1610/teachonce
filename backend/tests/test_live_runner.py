from __future__ import annotations

import copy
import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import ai_provider, live_runner, runs, schedules
from app.core.config import Settings, settings
from app.live_runner import (
    FAILURE_EMAIL_BODY,
    FAILURE_EMAIL_SUBJECT,
    LIVE_LOCK_WAIT_SECONDS,
    LIVE_WORKFLOW_ID_PATTERN,
    LIVE_WORKFLOW_NAME_PATTERN,
    LiveExecutionResult,
    LiveSafetyError,
    build_failure_email_workflow,
    live_workflow_id,
    parse_live_execution_result,
    prepare_live_workflow,
    run_live_workflow,
    send_failure_email,
    validate_failure_email_workflow,
    validate_live_workflow,
)
from app.main import app
from app.trial_runner import (
    CONTAINER_KILL_GRACE_SECONDS,
    MIN_TRIAL_TIMEOUT_SECONDS,
    TRIAL_NO_SAVE_SETTINGS,
    DockerExecutionResult,
    _get_container_lock,
    max_live_duration_seconds,
)
from test_runs import Collection, DRAFT_ID, REVISION
from test_schedules import CONFIG, DUE, NOW, OLD, ScheduleCollection, _inline

GMAIL_CRED = "gmail-cred-1"
EXCEL_CRED = "excel-cred-1"
WORKBOOK_ID = "wb-123"
WORKSHEET_ID = "ws-456"
LABEL_ID = "Label_789"
SEND_TO = "owner@example.test"
CONTAINER = "live-n8n-test"
FIXED_NOW = datetime(2026, 5, 10, 9, 15, tzinfo=UTC)


def _valid_raw_workflow() -> dict:
    return {
        "name": "Original draft name",
        "active": False,
        "pinData": {},
        "nodeGroups": [],
        "settings": {"executionOrder": "v1"},
        "nodes": [
            {
                "id": "step_start",
                "name": "Manual Trigger",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "step_search",
                "name": "Search Gmail",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.1,
                "position": [240, 0],
                "parameters": {
                    "resource": "message",
                    "operation": "getAll",
                    "returnAll": False,
                    "limit": 50,
                    "filters": {"q": "invoice -label:teachonce-processed"},
                },
                "credentials": {"gmailOAuth2": {"id": GMAIL_CRED, "name": "Gmail account"}},
            },
            {
                "id": "step_map",
                "name": "Map Fields",
                "type": "n8n-nodes-base.set",
                "typeVersion": 3.4,
                "position": [480, 0],
                "parameters": {"mode": "manual", "assignments": {"assignments": []}},
            },
            {
                "id": "step_excel_append",
                "name": "Append Excel",
                "type": "n8n-nodes-base.microsoftExcel",
                "typeVersion": 2.1,
                "position": [720, 0],
                "parameters": {
                    "resource": "worksheet",
                    "operation": "append",
                    "workbook": {"__rl": True, "mode": "id", "value": WORKBOOK_ID},
                    "worksheet": {"__rl": True, "mode": "id", "value": WORKSHEET_ID},
                },
                "credentials": {
                    "microsoftExcelOAuth2Api": {
                        "id": EXCEL_CRED,
                        "name": "Microsoft Excel account",
                    }
                },
            },
            {
                "id": "step_mark_processed",
                "name": "Mark Processed",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.1,
                "position": [960, 240],
                "parameters": {
                    "resource": "message",
                    "operation": "addLabels",
                    "labelIds": [LABEL_ID],
                },
                "credentials": {"gmailOAuth2": {"id": GMAIL_CRED, "name": "Gmail account"}},
            },
            {
                "id": "step_notify",
                "name": "Send Summary",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.1,
                "position": [1200, 240],
                "executeOnce": True,
                "parameters": {
                    "resource": "message",
                    "operation": "send",
                    "sendTo": SEND_TO,
                    "subject": "Invoice log summary",
                    "message": "Your invoice emails have been added to Excel.",
                },
                "credentials": {"gmailOAuth2": {"id": GMAIL_CRED, "name": "Gmail account"}},
            },
        ],
        "connections": {
            "Manual Trigger": {
                "main": [[{"node": "Search Gmail", "type": "main", "index": 0}]]
            },
            "Search Gmail": {
                "main": [[
                    {"node": "Map Fields", "type": "main", "index": 0},
                    {"node": "Mark Processed", "type": "main", "index": 0},
                ]]
            },
            "Map Fields": {
                "main": [[{"node": "Append Excel", "type": "main", "index": 0}]]
            },
            "Mark Processed": {
                "main": [[{"node": "Send Summary", "type": "main", "index": 0}]]
            },
        },
    }


def _prepared() -> dict:
    return prepare_live_workflow(
        _valid_raw_workflow(),
        workflow_id=live_workflow_id(),
        timezone="UTC",
        now=FIXED_NOW,
    )


def _validate(wf: dict) -> None:
    validate_live_workflow(
        wf,
        expected_workbook_id=WORKBOOK_ID,
        expected_worksheet_id=WORKSHEET_ID,
        expected_gmail_credential_id=GMAIL_CRED,
        expected_excel_credential_id=EXCEL_CRED,
        expected_label_id=LABEL_ID,
        expected_send_to=SEND_TO,
    )


def _node(wf: dict, name: str) -> dict:
    return next(n for n in wf["nodes"] if n["name"] == name)


def _run_payload(
    *,
    finished: bool = True,
    status: str = "success",
    run_data: dict | None = None,
    error: dict | None = None,
) -> str:
    body: dict = {
        "finished": finished,
        "status": status,
        "data": {"resultData": {"runData": run_data if run_data is not None else {}}},
    }
    if error is not None:
        body["error"] = error
    return "n8n banner line\n" + json.dumps(body)


def _node_run(count: int = 1, *, status: str = "success", error: dict | None = None) -> list[dict]:
    entry: dict = {
        "executionStatus": status,
        "data": {"main": [[{"json": {"id": f"m{i}"}} for i in range(count)]]},
    }
    if error is not None:
        entry["error"] = error
    return [entry]


def _fake_docker_runner(exec_stdout: str = "", exec_rc: int = 0):
    calls: list[list[str]] = []
    imported_workflow: dict = {}

    def runner(cmd: list[str], *, timeout: int):
        calls.append(list(cmd))
        if cmd[1] == "cp":
            imported_workflow.update(json.loads(Path(cmd[2]).read_text(encoding="utf-8")))
            return {"returncode": 0, "stdout": "", "stderr": ""}
        if "chown" in cmd:
            return {"returncode": 0, "stdout": "", "stderr": ""}
        if "import:workflow" in cmd:
            return {"returncode": 0, "stdout": "Successfully imported 1 workflow.\n", "stderr": ""}
        if "export:workflow" in cmd:
            return {"returncode": 0, "stdout": json.dumps([imported_workflow]), "stderr": ""}
        if "execute" in cmd:
            return {"returncode": exec_rc, "stdout": exec_stdout, "stderr": ""}
        if "rm" in cmd:
            return {"returncode": 0, "stdout": "", "stderr": ""}
        raise AssertionError(f"unexpected command: {cmd}")

    return runner, calls


# --- B1: prepare_live_workflow ---


def test_prepare_live_workflow_hardens_deep_copy():
    original = _valid_raw_workflow()
    snapshot = copy.deepcopy(original)
    wf_id = live_workflow_id()
    prepared = prepare_live_workflow(original, workflow_id=wf_id, timezone="Europe/Berlin", now=FIXED_NOW)

    assert original == snapshot
    assert prepared["id"] == wf_id
    assert LIVE_WORKFLOW_ID_PATTERN.fullmatch(prepared["id"])
    assert prepared["name"] == "TeachOnce run 2026-05-10 11:15"
    assert LIVE_WORKFLOW_NAME_PATTERN.fullmatch(prepared["name"])
    assert prepared["active"] is False
    assert prepared["settings"] == {
        "executionOrder": "v1",
        **TRIAL_NO_SAVE_SETTINGS,
        "timezone": "Europe/Berlin",
    }
    assert _node(prepared, "Search Gmail")["parameters"]["limit"] == 50
    assert all(not n.get("disabled") for n in prepared["nodes"])
    _validate(prepared)


# --- B2: validate_live_workflow (positive + one negative case per rule) ---


def test_validate_live_workflow_accepts_valid_workflow():
    _validate(_prepared())


@pytest.mark.parametrize("mutator", [
    lambda wf: wf.update(active=True),
    lambda wf: wf.update(id="trial_" + "a" * 24),
    lambda wf: wf.update(name="TeachOnce trial 2026-05-10 09:15"),
    lambda wf: wf["settings"].update(errorWorkflow="wf-err"),
    lambda wf: wf["settings"].pop("timezone"),
    lambda wf: wf["settings"].update(executionOrder="v0"),
    lambda wf: wf["settings"].update(saveDataSuccessExecution="all"),
    lambda wf: wf["settings"].update(saveManualExecutions=True),
    lambda wf: wf["settings"].update(timezone="Mars/Phobos"),
    lambda wf: wf["nodes"].pop(),
    lambda wf: wf["nodes"].append({
        "id": "extra", "name": "Extra", "type": "n8n-nodes-base.noOp",
        "typeVersion": 1, "position": [0, 0], "parameters": {},
    }),
    lambda wf: _node(wf, "Map Fields").update(type="n8n-nodes-base.code"),
    lambda wf: _node(wf, "Send Summary").update(name="Search Gmail"),
    lambda wf: _node(wf, "Mark Processed").update(disabled=True),
    lambda wf: _node(wf, "Append Excel").update(onError="continueRegularOutput"),
    lambda wf: _node(wf, "Append Excel").update(continueOnFail=True),
    lambda wf: _node(wf, "Search Gmail").update(alwaysOutputData=True),
    lambda wf: _node(wf, "Append Excel").update(retryOnFail=True),
    lambda wf: _node(wf, "Mark Processed").update(retryOnFail=True),
    lambda wf: _node(wf, "Send Summary").update(retryOnFail=True),
    lambda wf: _node(wf, "Search Gmail")["credentials"]["gmailOAuth2"].update(id="wrong-cred"),
    lambda wf: _node(wf, "Append Excel")["credentials"]["microsoftExcelOAuth2Api"].update(id="wrong-cred"),
    lambda wf: _node(wf, "Map Fields").update(credentials={"gmailOAuth2": {"id": GMAIL_CRED}}),
    lambda wf: _node(wf, "Append Excel")["parameters"]["workbook"].update(value="wrong-wb"),
    lambda wf: _node(wf, "Append Excel")["parameters"]["workbook"].update(value="={{ $json.wb }}"),
    lambda wf: _node(wf, "Append Excel")["parameters"]["worksheet"].update(value="wrong-ws"),
    lambda wf: _node(wf, "Mark Processed")["parameters"].update(labelIds=["Label_other"]),
    lambda wf: _node(wf, "Mark Processed")["parameters"].update(labelIds=[LABEL_ID, "extra"]),
    lambda wf: _node(wf, "Search Gmail")["parameters"].update(returnAll=True),
    lambda wf: _node(wf, "Search Gmail")["parameters"].update(limit=0),
    lambda wf: _node(wf, "Search Gmail")["parameters"].update(limit=51),
    lambda wf: _node(wf, "Search Gmail")["parameters"].update(limit=True),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(sendTo="other@example.test"),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(sendTo="={{ $json.to }}"),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(cc="spy@example.test"),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(bcc="spy@example.test"),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(replyTo="spy@example.test"),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(attachments=[]),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(options={"ccList": "spy@example.test"}),
    lambda wf: wf["connections"].pop("Mark Processed"),
    lambda wf: wf["connections"].update({
        "Append Excel": {"main": [[{"node": "Mark Processed", "type": "main", "index": 0}]]}
    }),
    lambda wf: wf["connections"]["Search Gmail"]["main"][0].append(
        {"node": "Send Summary", "type": "main", "index": 0}
    ),
    lambda wf: _node(wf, "Map Fields").update(position=[480, 240]),
    lambda wf: _node(wf, "Map Fields").update(position=[480, 500]),
])
def test_validate_live_workflow_rejects_every_violation(mutator):
    wf = _prepared()
    mutator(wf)
    with pytest.raises(LiveSafetyError):
        _validate(wf)


# --- B3: parse_live_execution_result ---


def test_parse_lock_busy_and_pre_import_failures():
    wf = _prepared()
    assert parse_live_execution_result(wf, DockerExecutionResult(stage="lock", status="lock_busy")) == (
        live_runner.LiveExecutionResult(status="failed", error_code="run_busy")
    )
    assert parse_live_execution_result(wf, DockerExecutionResult(stage="setup", status="failed")).status == "failed"
    assert parse_live_execution_result(wf, DockerExecutionResult(stage="import", status="failed")).status == "failed"
    assert parse_live_execution_result(wf, DockerExecutionResult(stage="import", status="timeout")).status == "unknown"


def test_parse_success_zero_mails_and_full_proof():
    wf = _prepared()
    zero_out = _run_payload(run_data={"Manual Trigger": _node_run(1), "Search Gmail": _node_run(0)})
    res_zero = parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=zero_out)
    )
    assert res_zero == live_runner.LiveExecutionResult(
        status="succeeded", found=0, written=0, skipped=0, verified_apps=("gmail",)
    )

    full_out = _run_payload(run_data={
        "Manual Trigger": _node_run(1),
        "Search Gmail": _node_run(3),
        "Map Fields": _node_run(3),
        "Append Excel": _node_run(3),
        "Mark Processed": _node_run(3),
        "Send Summary": _node_run(1),
    })
    res_full = parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=full_out)
    )
    assert res_full == live_runner.LiveExecutionResult(
        status="succeeded", found=3, written=3, skipped=0, verified_apps=("gmail", "excel")
    )


def test_parse_proved_nothing_written_vs_unknown():
    wf = _prepared()
    search_err = _run_payload(
        finished=False,
        status="error",
        run_data={"Search Gmail": _node_run(0, status="error", error={"name": "ApiError"})},
    )
    assert parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="ok", returncode=1, stdout=search_err)
    ).status == "failed"

    map_err = _run_payload(
        finished=False,
        status="error",
        run_data={
            "Search Gmail": _node_run(2),
            "Map Fields": _node_run(0, status="error", error={"name": "MapError"}),
        },
    )
    res_map = parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="ok", returncode=1, stdout=map_err)
    )
    assert res_map.status == "failed" and res_map.found == 2 and res_map.written == 0 and res_map.skipped == 2

    for bad_run_data in (
        {"Search Gmail": _node_run(2), "Append Excel": _node_run(0, status="error", error={"name": "E"})},
        {"Search Gmail": _node_run(2), "Append Excel": _node_run(2), "Mark Processed": _node_run(0, status="error", error={"name": "E"})},
        {"Search Gmail": _node_run(2), "Append Excel": _node_run(2), "Mark Processed": _node_run(2), "Send Summary": _node_run(0, status="error", error={"name": "E"})},
    ):
        assert parse_live_execution_result(
            wf,
            DockerExecutionResult(stage="execute", status="ok", returncode=1, stdout=_run_payload(run_data=bad_run_data)),
        ).status == "unknown"


@pytest.mark.parametrize("run_data", [
    {},
    {"Search Gmail": _node_run(2), "Append Excel": _node_run(1), "Mark Processed": _node_run(2), "Send Summary": _node_run(1)},
    {"Search Gmail": _node_run(2), "Append Excel": _node_run(2), "Send Summary": _node_run(1)},
    {"Search Gmail": _node_run(2), "Append Excel": _node_run(2), "Mark Processed": _node_run(2)},
    {"Search Gmail": _node_run(2), "Append Excel": _node_run(2), "Mark Processed": _node_run(2), "Send Summary": _node_run(1) + _node_run(1)},
])
def test_parse_incomplete_proof_is_unknown(run_data):
    wf = _prepared()
    run_data = {"Manual Trigger": _node_run(1), "Map Fields": _node_run(2), **run_data}
    res = parse_live_execution_result(
        wf,
        DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=_run_payload(run_data=run_data)),
    )
    assert res.status == "unknown"
    assert res.error_code == "run_outcome_unknown"
    assert res.skipped >= 0


@pytest.mark.parametrize("node_name", ["Map Fields", "Append Excel", "Mark Processed", "Send Summary"])
def test_empty_search_with_downstream_execution_is_unknown(node_name):
    run_data = {
        "Manual Trigger": _node_run(1),
        "Search Gmail": _node_run(0),
        node_name: _node_run(1),
    }
    result = parse_live_execution_result(
        _prepared(),
        DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=_run_payload(run_data=run_data)),
    )
    assert result.status == "unknown"
    assert result.error_code == "run_outcome_unknown"
    assert result.verified_apps == ()


@pytest.mark.parametrize(("node_name", "runs_data"), [
    ("Manual Trigger", _node_run(0)),
    ("Search Gmail", [{"executionStatus": "success", "data": {"main": [None]}}]),
    ("Map Fields", _node_run(1)),
    ("Append Excel", _node_run(1) + _node_run(1)),
    ("Send Summary", _node_run(0)),
    ("Send Summary", _node_run(2)),
    ("Send Summary", [{"executionStatus": "success", "data": {"main": [[None]]}}]),
])
def test_success_requires_consistent_outputs_from_each_node(node_name, runs_data):
    run_data = {
        "Manual Trigger": _node_run(1),
        "Search Gmail": _node_run(2),
        "Map Fields": _node_run(2),
        "Append Excel": _node_run(2),
        "Mark Processed": _node_run(2),
        "Send Summary": _node_run(1),
        node_name: runs_data,
    }
    result = parse_live_execution_result(
        _prepared(),
        DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=_run_payload(run_data=run_data)),
    )
    assert result.status == "unknown"
    assert result.error_code == "run_outcome_unknown"


def test_parse_timeout_broker_port_and_missing_output_are_unknown():
    wf = _prepared()
    assert parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="timeout")
    ).status == "unknown"
    assert parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="ok", returncode=124, stdout="")
    ).status == "unknown"
    assert parse_live_execution_result(
        wf, DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout="not json")
    ).status == "unknown"
    assert parse_live_execution_result(
        wf,
        DockerExecutionResult(
            stage="execute", status="ok", returncode=1,
            stdout="", stderr="Task Broker's port 5690 is already in use",
        ),
    ).status == "unknown"


# --- A: shared lock timeout ---


def test_live_run_returns_busy_when_container_lock_held():
    wf = _prepared()
    lock = _get_container_lock("busy-lock-test-container")
    runner, calls = _fake_docker_runner()
    assert lock.acquire(timeout=1)
    try:
        res = run_live_workflow(
            wf,
            container="busy-lock-test-container",
            expected_workbook_id=WORKBOOK_ID,
            expected_worksheet_id=WORKSHEET_ID,
            expected_gmail_credential_id=GMAIL_CRED,
            expected_excel_credential_id=EXCEL_CRED,
            expected_label_id=LABEL_ID,
            expected_send_to=SEND_TO,
            lock_timeout_seconds=0.02,
            runner=runner,
        )
    finally:
        lock.release()
    assert res.status == "failed" and res.error_code == "run_busy"
    assert calls == []


# --- D: failure email ---


def test_failure_email_allowlist_and_send():
    wf = build_failure_email_workflow(
        workflow_id=live_workflow_id(),
        send_to=SEND_TO,
        gmail_credential_id=GMAIL_CRED,
        timezone="UTC",
        now=FIXED_NOW,
    )
    validate_failure_email_workflow(
        wf, expected_gmail_credential_id=GMAIL_CRED, expected_send_to=SEND_TO
    )

    bad_subject = copy.deepcopy(wf)
    bad_subject["nodes"][1]["parameters"]["subject"] = "Different"
    with pytest.raises(LiveSafetyError):
        validate_failure_email_workflow(
            bad_subject, expected_gmail_credential_id=GMAIL_CRED, expected_send_to=SEND_TO
        )

    bad_body = copy.deepcopy(wf)
    bad_body["nodes"][1]["parameters"]["message"] = "Leaked count: 5"
    with pytest.raises(LiveSafetyError):
        validate_failure_email_workflow(
            bad_body, expected_gmail_credential_id=GMAIL_CRED, expected_send_to=SEND_TO
        )

    bad_cc = copy.deepcopy(wf)
    bad_cc["nodes"][1]["parameters"]["cc"] = "other@example.test"
    with pytest.raises(LiveSafetyError):
        validate_failure_email_workflow(
            bad_cc, expected_gmail_credential_id=GMAIL_CRED, expected_send_to=SEND_TO
        )

    ok_out = _run_payload(run_data={"Start": _node_run(1), "Send failure email": _node_run(1)})
    runner, calls = _fake_docker_runner(exec_stdout=ok_out)
    assert send_failure_email(
        container=CONTAINER, gmail_credential_id=GMAIL_CRED, send_to=SEND_TO,
        timezone="UTC", runner=runner, now=FIXED_NOW,
    ) is True
    assert len(calls) == 6
    assert "export:workflow" in calls[3]

    bad_runner, _ = _fake_docker_runner(exec_stdout=_run_payload(run_data={"Start": _node_run(1)}))
    assert send_failure_email(
        container=CONTAINER, gmail_credential_id=GMAIL_CRED, send_to=SEND_TO,
        timezone="UTC", runner=bad_runner, now=FIXED_NOW,
    ) is False


# --- C: config, acknowledge, counts/needsReview, failure email integration, skipped schedule ---


def test_config_timeout_minimum_and_no_notification_email():
    assert not hasattr(Settings(), "live_run_notification_email")
    with pytest.raises(ValidationError):
        Settings(TEACHONCE_LIVE_RUN_TIMEOUT_SECONDS=MIN_TRIAL_TIMEOUT_SECONDS - 1)


def test_default_config_never_calls_command(monkeypatch):
    cmd = Mock()
    monkeypatch.setattr(live_runner, "execute_workflow_in_container", cmd)
    monkeypatch.setattr(settings, "live_run_enabled", False)
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    client = TestClient(app)
    resp = client.post(f"/api/v1/drafts/{DRAFT_ID}/runs", json={"revision": REVISION})
    assert resp.status_code == 503
    assert resp.json() == {"detail": {"code": "run_not_configured", "message": "Live runs are not set up yet"}}
    cmd.assert_not_called()


def test_deadline_counts_needs_review_and_acknowledge(monkeypatch):
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    for name, val in {
        "live_run_enabled": True,
        "live_run_container_name": CONTAINER,
        "live_run_gmail_credential_id": GMAIL_CRED,
        "live_run_excel_credential_id": EXCEL_CRED,
        "live_run_workbook_id": WORKBOOK_ID,
        "live_run_worksheet_id": WORKSHEET_ID,
        "live_run_label_id": LABEL_ID,
        "live_run_timeout_seconds": 60,
    }.items():
        monkeypatch.setattr(settings, name, val)

    now = [1000]
    monkeypatch.setattr(runs, "_now_ms", lambda: now[0])
    runner = Mock()
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    monkeypatch.setattr(runs, "_maybe_send_failure_email", Mock())

    tasks = BackgroundTasks()
    started = runs.start_run(DRAFT_ID, runs.StartRunRequest(revision=REVISION), tasks)
    run_id = started["runId"]
    expected_deadline = (
        1000
        + (
            runs.COMPILE_BUDGET_SECONDS
            + max_live_duration_seconds(60, lock_wait_seconds=LIVE_LOCK_WAIT_SECONDS)
        )
        * 1000
    )
    assert history.rows[0]["deadlineAt"] == expected_deadline

    client = TestClient(app)
    running_view = client.get(f"/api/v1/runs/{run_id}").json()
    assert running_view["counts"] is None
    assert running_view["needsReview"] is False
    assert client.post(f"/api/v1/runs/{run_id}/acknowledge").status_code == 409

    # Expire run, but stay within kill margin
    now[0] = expected_deadline + (CONTAINER_KILL_GRACE_SECONDS * 1000) - 1
    expired_view = client.get(f"/api/v1/runs/{run_id}").json()
    assert expired_view["status"] == "failed"
    assert expired_view["error"]["code"] == "run_outcome_unknown"
    assert expired_view["counts"] is None
    assert expired_view["needsReview"] is True
    assert client.post(f"/api/v1/runs/{run_id}/acknowledge").status_code == 409

    # Past kill margin: acknowledge releases lease, keeps status failed, idempotent
    now[0] = expected_deadline + (CONTAINER_KILL_GRACE_SECONDS * 1000)
    acked = client.post(f"/api/v1/runs/{run_id}/acknowledge")
    assert acked.status_code == 200
    body = acked.json()
    assert body["status"] == "failed"
    assert body["needsReview"] is False
    assert body["counts"] is None
    assert not history.rows[0]["leaseHeld"]
    assert client.post(f"/api/v1/runs/{run_id}/acknowledge").json() == body


def test_failure_email_claimed_once_and_does_not_alter_run(monkeypatch):
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    for name, val in {
        "live_run_enabled": True,
        "live_run_container_name": CONTAINER,
        "live_run_gmail_credential_id": GMAIL_CRED,
        "live_run_excel_credential_id": EXCEL_CRED,
        "live_run_workbook_id": WORKBOOK_ID,
        "live_run_worksheet_id": WORKSHEET_ID,
        "live_run_label_id": LABEL_ID,
        "live_run_timeout_seconds": 60,
    }.items():
        monkeypatch.setattr(settings, name, val)

    fake_send = Mock(return_value=False)
    monkeypatch.setattr(runs, "send_failure_email", fake_send)
    monkeypatch.setattr(runs, "_import_drafting", lambda: object())
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: object())
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    monkeypatch.setattr(runs, "get_run_runner", lambda _: Mock(return_value=runs.RunOutcome(status="failed")))

    client = TestClient(app)
    run_id = client.post(f"/api/v1/drafts/{DRAFT_ID}/runs", json={"revision": REVISION}).json()["runId"]
    detail = client.get(f"/api/v1/runs/{run_id}").json()
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "run_failed"
    assert detail["failureEmail"] == "not_sent"
    assert fake_send.call_count == 1
    # Second call must be a no-op
    runs._maybe_send_failure_email(history, run_id, DRAFT_ID)
    assert fake_send.call_count == 1


def test_scheduled_firing_records_skipped_when_previous_run_active(monkeypatch):
    docs, run_history, schedule_history = Collection(), Collection(), ScheduleCollection()
    docs.rows.append({"draftId": OLD, "status": "approved", "revision": REVISION, "state": {}})
    monkeypatch.setattr(schedules, "drafts_collection", lambda: docs)
    monkeypatch.setattr(runs, "drafts_collection", lambda: docs)
    monkeypatch.setattr(runs, "runs_collection", lambda: run_history)
    monkeypatch.setattr(schedules, "schedules_collection", lambda: schedule_history)
    monkeypatch.setattr(schedules, "_now", lambda: NOW)
    for name in ("container_name", "gmail_credential_id", "excel_credential_id", "workbook_id", "worksheet_id", "label_id"):
        monkeypatch.setattr(settings, f"live_run_{name}", "synthetic-only")
    monkeypatch.setattr(settings, "live_run_enabled", True)
    monkeypatch.setattr(runs, "get_run_runner", lambda _: Mock())
    monkeypatch.setattr(runs, "_maybe_send_failure_email", Mock())

    client = TestClient(app)
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=CONFIG).status_code == 200
    run_history.rows.append({
        "_id": "1" * 32, "draftId": OLD, "lineageId": OLD, "revision": REVISION, "trigger": "manual",
        "status": "running", "startedAt": "2026-03-01T05:00:00+00:00", "finishedAt": None,
        "deadlineAt": runs._now_ms() + 60_000, "executionStarted": True, "leaseHeld": True,
        "counts": {"found": 0, "written": 0, "skipped": 0}, "errorCode": None,
    })

    schedules._poll(schedule_history, NOW, DUE, threading.Event(), _inline)
    assert len(run_history.rows) == 2
    skipped = run_history.rows[1]
    assert skipped["trigger"] == "schedule"
    assert skipped["status"] == "failed"
    assert skipped["errorCode"] == "run_skipped"
    assert not skipped["leaseHeld"]
    assert skipped["counts"] is None
    assert "previous run is still active or needs review" in skipped["errorMessage"]


# --- Work order corrections ---


def _configure_live_env(monkeypatch, drafts, history, *, timeout_seconds: int = 300):
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    for name, val in {
        "live_run_enabled": True,
        "live_run_container_name": CONTAINER,
        "live_run_gmail_credential_id": GMAIL_CRED,
        "live_run_excel_credential_id": EXCEL_CRED,
        "live_run_workbook_id": WORKBOOK_ID,
        "live_run_worksheet_id": WORKSHEET_ID,
        "live_run_label_id": LABEL_ID,
        "live_run_timeout_seconds": timeout_seconds,
    }.items():
        monkeypatch.setattr(settings, name, val)


@pytest.mark.parametrize(("scenario", "notice_outputs", "expected_claim"), [
    ("empty", 1, "sent"),
    ("empty", 0, "attempted"),
    ("positive", 1, None),
    ("contradictory_empty", 1, None),
    ("contradictory_positive", 1, None),
])
def test_live_run_notice_and_lease_follow_execution_proof(
    monkeypatch, scenario, notice_outputs, expected_claim,
):
    class FakeDrafting:
        class DraftingError(Exception):
            pass

        @staticmethod
        def build_run_workflow(*_args, **_kwargs):
            return _valid_raw_workflow()

    drafts, history = Collection(), Collection()
    initial_state = {"provider": "ai", "recipient": SEND_TO}
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": initial_state.copy(),
    })
    _configure_live_env(monkeypatch, drafts, history)

    def restore(_drafting, state):
        config = SimpleNamespace(field_path="sendTo", value=state["recipient"])
        step = SimpleNamespace(capability="gmail.send_message", config=[config])
        return SimpleNamespace(workflow_draft=SimpleNamespace(steps=[step]))

    monkeypatch.setattr(runs, "_import_drafting", FakeDrafting)
    monkeypatch.setattr(runs, "restore_ai_draft", restore)
    monkeypatch.setattr(runs, "get_run_runner", lambda setup: runs._build_run_executor(
        setup, FakeDrafting(), object(),
    ))
    failure_notice = Mock()
    monkeypatch.setattr(runs, "_maybe_send_failure_email", failure_notice)
    notice_workflows = []

    def execute(workflow, *, temp_prefix, **_kwargs):
        if temp_prefix == "teachonce-live":
            found = int(scenario in ("positive", "contradictory_positive"))
            run_data = {"Manual Trigger": _node_run(), "Search Gmail": _node_run(found)}
            if found:
                run_data.update({
                    "Map Fields": _node_run(),
                    "Append Excel": _node_run(),
                    "Mark Processed": _node_run(),
                    "Send Summary": _node_run(int(scenario == "positive")),
                })
            if scenario == "contradictory_empty":
                run_data["Append Excel"] = _node_run()
            # The outcome belongs to the revision that ran, even if the draft changes.
            drafts.rows[0]["state"]["recipient"] = "different@example.test"
        else:
            assert temp_prefix == "teachonce-notify"
            assert history.rows[0]["noNewInvoicesEmail"] == "attempted"
            notice_workflows.append(workflow)
            run_data = {
                "Start": _node_run(),
                "Send no new invoices email": _node_run(notice_outputs),
            }
        return DockerExecutionResult(
            stage="execute", status="ok", returncode=0, stdout=_run_payload(run_data=run_data),
        )

    monkeypatch.setattr(live_runner, "execute_workflow_in_container", execute)
    client = TestClient(app)
    response = client.post(f"/api/v1/drafts/{DRAFT_ID}/runs", json={"revision": REVISION})
    assert response.status_code == 202
    run_id = response.json()["runId"]
    record = history.find_one({"_id": run_id})
    ambiguous_run = scenario.startswith("contradictory")
    assert record["status"] == ("failed" if ambiguous_run else "succeeded")
    assert record["errorCode"] == ("run_outcome_unknown" if ambiguous_run else None)
    assert record["leaseHeld"] is ambiguous_run
    assert failure_notice.call_count == int(ambiguous_run)

    if expected_claim is None:
        assert "noNewInvoicesEmail" not in record
        assert not notice_workflows
        return

    assert record["noNewInvoicesEmail"] == expected_claim
    runs._maybe_send_no_new_invoices_email(history, run_id, initial_state, runs._live_settings())
    assert len(notice_workflows) == 1
    notice = notice_workflows[0]
    assert notice["active"] is False
    assert len(notice["nodes"]) == 2
    assert notice["nodes"][1]["parameters"] == {
        "resource": "message",
        "operation": "send",
        "sendTo": SEND_TO,
        "subject": "TeachOnce found no new invoices",
        "message": "Your TeachOnce workflow finished and found no new invoices.",
    }


def _expired_running_doc(run_id: str, deadline_at: int) -> dict:
    return {
        "_id": run_id,
        "draftId": DRAFT_ID,
        "lineageId": DRAFT_ID,
        "revision": REVISION,
        "trigger": "manual",
        "status": "running",
        "startedAt": "2026-03-01T05:00:00+00:00",
        "finishedAt": None,
        "deadlineAt": deadline_at,
        "executionStarted": True,
        "leaseHeld": True,
        "counts": {"found": 0, "written": 0, "skipped": 0},
        "errorCode": None,
    }


@pytest.mark.parametrize("action", ["get_run", "list_runs", "acknowledge", "start_409"])
def test_expire_run_sends_failure_email_without_blocking_response(monkeypatch, action):
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    _configure_live_env(monkeypatch, drafts, history)

    now_ms = 100_000
    monkeypatch.setattr(runs, "_now_ms", lambda: now_ms)
    run_id = "a" * 32
    history.rows.append(_expired_running_doc(run_id, now_ms - 10_000))

    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    call_count = 0

    def slow_send(**_kwargs):
        nonlocal call_count
        call_count += 1
        started.set()
        release.wait(timeout=5)
        finished.set()
        return True

    monkeypatch.setattr(runs, "send_failure_email", slow_send)
    monkeypatch.setattr(runs, "_import_drafting", lambda: object())
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: object())
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)

    client = TestClient(app)
    if action == "get_run":
        resp = client.get(f"/api/v1/runs/{run_id}")
        assert resp.status_code == 200
        assert resp.json()["error"]["code"] == "run_outcome_unknown"
    elif action == "list_runs":
        resp = client.get(f"/api/v1/drafts/{DRAFT_ID}/runs")
        assert resp.status_code == 200
        assert resp.json()[0]["error"]["code"] == "run_outcome_unknown"
    elif action == "acknowledge":
        resp = client.post(f"/api/v1/runs/{run_id}/acknowledge")
        assert resp.status_code == 200
        assert resp.json()["needsReview"] is False
    else:
        resp = client.post(f"/api/v1/drafts/{DRAFT_ID}/runs", json={"revision": REVISION})
        assert resp.status_code == 409

    # Response returned while failure email is still blocked.
    assert started.wait(timeout=2)
    assert not finished.is_set()
    release.set()
    assert finished.wait(timeout=2)
    assert call_count == 1

    # Second claim must be a no-op.
    runs._maybe_send_failure_email(history, run_id, DRAFT_ID)
    assert call_count == 1


def test_invalid_container_name_is_503_and_trial_safety_error_is_failed(monkeypatch):
    from app.trial_runner import TrialSafetyError

    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    _configure_live_env(monkeypatch, drafts, history)
    monkeypatch.setattr(settings, "draft_provider", "ai")
    monkeypatch.setattr(settings, "live_run_container_name", "bad container name!")

    client = TestClient(app)
    resp = client.post(f"/api/v1/drafts/{DRAFT_ID}/runs", json={"revision": REVISION})
    assert resp.status_code == 503
    assert resp.json() == {"detail": runs.SETUP_ERROR_DETAIL}

    # Any TrialSafetyError raised before docker starts -> failed/run_failed, never unknown.
    class FakeDrafting:
        class DraftingError(Exception):
            pass

        @staticmethod
        def build_run_workflow(*_args, **_kwargs):
            return _valid_raw_workflow()

    setup = runs.LiveRunSettings(
        container=CONTAINER,
        gmail_credential_id=GMAIL_CRED,
        excel_credential_id=EXCEL_CRED,
        workbook_id=WORKBOOK_ID,
        worksheet_id=WORKSHEET_ID,
        label_id=LABEL_ID,
        timeout_seconds=60,
    )
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: object())
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    monkeypatch.setattr(
        runs,
        "run_live_workflow",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(TrialSafetyError("bad_container_name")),
    )
    executor = runs._build_run_executor(setup, FakeDrafting(), object())
    outcome = executor(run_id="b" * 32, draft_id=DRAFT_ID, revision=REVISION, state={})
    assert outcome.status == "failed"
    assert outcome.error_code == "run_failed"


def test_compile_exceeding_deadline_budget_fails_without_starting_docker(monkeypatch):
    class FakeDrafting:
        class DraftingError(Exception):
            pass

        def build_run_workflow(self, *_args, **_kwargs):
            return _prepared()

    setup = runs.LiveRunSettings(
        container=CONTAINER,
        gmail_credential_id=GMAIL_CRED,
        excel_credential_id=EXCEL_CRED,
        workbook_id=WORKBOOK_ID,
        worksheet_id=WORKSHEET_ID,
        label_id=LABEL_ID,
        timeout_seconds=60,
    )
    required_ms = (
        max_live_duration_seconds(60, lock_wait_seconds=LIVE_LOCK_WAIT_SECONDS) * 1000
    )
    now = [1000]
    monkeypatch.setattr(runs, "_now_ms", lambda: now[0])
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: object())
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    monkeypatch.setattr(runs, "prepare_live_workflow", lambda wf, **_: wf)
    run_live = Mock()
    monkeypatch.setattr(runs, "run_live_workflow", run_live)

    # 1 ms short of covering lock wait + max docker duration.
    deadline_at_ms = now[0] + required_ms - 1
    executor = runs._build_run_executor(setup, FakeDrafting(), object())
    outcome = executor(
        run_id="b" * 32,
        draft_id=DRAFT_ID,
        revision=REVISION,
        state={},
        deadline_at_ms=deadline_at_ms,
    )
    assert outcome.status == "failed"
    assert outcome.error_code == "run_failed"
    run_live.assert_not_called()


def test_remaining_time_check_covers_lock_wait_and_docker_duration(monkeypatch):
    class FakeDrafting:
        class DraftingError(Exception):
            pass

        def build_run_workflow(self, *_args, **_kwargs):
            return _prepared()

    setup = runs.LiveRunSettings(
        container=CONTAINER,
        gmail_credential_id=GMAIL_CRED,
        excel_credential_id=EXCEL_CRED,
        workbook_id=WORKBOOK_ID,
        worksheet_id=WORKSHEET_ID,
        label_id=LABEL_ID,
        timeout_seconds=60,
    )
    docker_only_ms = max_live_duration_seconds(60, lock_wait_seconds=0) * 1000
    required_ms = (
        max_live_duration_seconds(60, lock_wait_seconds=LIVE_LOCK_WAIT_SECONDS) * 1000
    )
    now = [10_000]
    deadline_at_ms = now[0] + required_ms
    drafts = Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID,
        "revision": REVISION,
        "status": "approved",
        "state": {"provider": "ai"},
    })
    history = Collection()
    history.rows.append({
        "_id": "f" * 32,
        "draftId": DRAFT_ID,
        "lineageId": DRAFT_ID,
        "revision": REVISION,
        "trigger": "manual",
        "status": "running",
        "startedAt": "2026-01-01T00:00:00+00:00",
        "finishedAt": None,
        "deadlineAt": deadline_at_ms,
        "executionStarted": False,
        "leaseHeld": True,
        "counts": runs.RunCounts().model_dump(),
        "errorCode": None,
    })

    def fake_run_live(*_args, **_kwargs):
        # Waiting for the lock consumes the full lock wait budget.
        now[0] += LIVE_LOCK_WAIT_SECONDS * 1000
        # Remaining time still covers the entire docker execution budget.
        assert deadline_at_ms - now[0] >= docker_only_ms
        # Docker execution finishes within its budget, still before deadlineAt.
        now[0] += docker_only_ms - 1
        return LiveExecutionResult(status="succeeded", found=1, written=1, skipped=0)

    monkeypatch.setattr(runs, "_now_ms", lambda: now[0])
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: object())
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    monkeypatch.setattr(runs, "prepare_live_workflow", lambda wf, **_: wf)
    monkeypatch.setattr(runs, "run_live_workflow", fake_run_live)

    executor = runs._build_run_executor(setup, FakeDrafting(), object())
    runs._execute_run(history, "f" * 32, DRAFT_ID, REVISION, setup, executor)

    assert history.rows[0]["status"] == "succeeded"
    assert history.rows[0]["leaseHeld"] is False


@pytest.mark.parametrize("mutator", [
    lambda wf: _node(wf, "Send Summary")["parameters"].update(unknownParam="x"),
    lambda wf: _node(wf, "Send Summary")["parameters"].update(options={"appendAttribution": False}),
    lambda wf: _node(wf, "Send Summary").pop("executeOnce"),
    lambda wf: _node(wf, "Send Summary").update(executeOnce=False),
    lambda wf: _node(wf, "Append Excel")["parameters"].update(unknownParam="x"),
    lambda wf: _node(wf, "Append Excel").update(executeOnce=True),
    lambda wf: _node(wf, "Mark Processed")["parameters"].update(unknownParam="x"),
    lambda wf: _node(wf, "Mark Processed").update(executeOnce=True),
    lambda wf: _node(wf, "Search Gmail")["parameters"].update(unknownParam="x"),
    lambda wf: _node(wf, "Map Fields")["parameters"].update(unknownParam="x"),
    lambda wf: _node(wf, "Manual Trigger")["parameters"].update(unknownParam="x"),
    lambda wf: _node(wf, "Manual Trigger").update(notes="extra"),
])
def test_validate_live_workflow_enforces_strict_allowlists(mutator):
    wf = _prepared()
    mutator(wf)
    with pytest.raises(LiveSafetyError):
        _validate(wf)


def test_parse_requires_label_count_equal_search_count():
    wf = _prepared()
    run_data = {
        "Manual Trigger": _node_run(1),
        "Search Gmail": _node_run(2),
        "Map Fields": _node_run(2),
        "Append Excel": _node_run(2),
        "Mark Processed": _node_run(1),
        "Send Summary": _node_run(1),
    }
    res = parse_live_execution_result(
        wf,
        DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=_run_payload(run_data=run_data)),
    )
    assert res.status == "unknown"
    assert res.error_code == "run_outcome_unknown"


def test_no_failure_email_for_schedule_changed_or_replaced_draft(monkeypatch):
    setup = runs.LiveRunSettings(
        container=CONTAINER,
        gmail_credential_id=GMAIL_CRED,
        excel_credential_id=EXCEL_CRED,
        workbook_id=WORKBOOK_ID,
        worksheet_id=WORKSHEET_ID,
        label_id=LABEL_ID,
        timeout_seconds=60,
    )
    email_mock = Mock()
    monkeypatch.setattr(runs, "_maybe_send_failure_email", email_mock)

    # Case 1: schedule_changed -> no failure email
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    _configure_live_env(monkeypatch, drafts, history)
    run_1 = "1" * 32
    history.rows.append({**_expired_running_doc(run_1, runs._now_ms() + 60_000), "executionStarted": False})
    runs._execute_run(
        history, run_1, DRAFT_ID, REVISION, setup, Mock(), schedule_current=lambda: False,
    )
    assert history.rows[0]["errorCode"] == "schedule_changed"
    email_mock.assert_not_called()

    # Case 2: draft_changed with status == "replaced" -> no failure email
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "replaced",
        "state": {"provider": "ai", "draft": "{}"},
    })
    _configure_live_env(monkeypatch, drafts, history)
    run_2 = "2" * 32
    history.rows.append({**_expired_running_doc(run_2, runs._now_ms() + 60_000), "executionStarted": False})
    runs._execute_run(history, run_2, DRAFT_ID, REVISION, setup, Mock())
    assert history.rows[0]["errorCode"] == "draft_changed"
    email_mock.assert_not_called()

    # Case 3: draft_changed with status != "replaced" -> failure email IS sent
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "ready",
        "state": {"provider": "ai", "draft": "{}"},
    })
    _configure_live_env(monkeypatch, drafts, history)
    run_3 = "3" * 32
    history.rows.append({**_expired_running_doc(run_3, runs._now_ms() + 60_000), "executionStarted": False})
    runs._execute_run(history, run_3, DRAFT_ID, REVISION, setup, Mock())
    assert history.rows[0]["errorCode"] == "draft_changed"
    email_mock.assert_called_once_with(history, run_3, DRAFT_ID, setup)


def test_failure_email_timeout_is_clamped_to_min_through_60(monkeypatch):
    seen_timeouts: list[int] = []

    def fake_exec(workflow, *, timeout_seconds, **_kwargs):
        seen_timeouts.append(timeout_seconds)
        return DockerExecutionResult(
            stage="execute",
            status="ok",
            returncode=0,
            stdout=_run_payload(run_data={"Start": _node_run(1), "Send failure email": _node_run(1)}),
        )

    monkeypatch.setattr(live_runner, "execute_workflow_in_container", fake_exec)
    send_failure_email(
        container=CONTAINER, gmail_credential_id=GMAIL_CRED, send_to=SEND_TO,
        timezone="UTC", timeout_seconds=1, now=FIXED_NOW,
    )
    send_failure_email(
        container=CONTAINER, gmail_credential_id=GMAIL_CRED, send_to=SEND_TO,
        timezone="UTC", timeout_seconds=45, now=FIXED_NOW,
    )
    send_failure_email(
        container=CONTAINER, gmail_credential_id=GMAIL_CRED, send_to=SEND_TO,
        timezone="UTC", timeout_seconds=300, now=FIXED_NOW,
    )
    assert seen_timeouts == [MIN_TRIAL_TIMEOUT_SECONDS, 45, 60]

    # _maybe_send_failure_email also clamps setup.timeout_seconds before calling send_failure_email.
    drafts, history = Collection(), Collection()
    drafts.rows.append({
        "draftId": DRAFT_ID, "revision": REVISION, "status": "approved",
        "state": {"provider": "ai", "draft": "{}"},
    })
    _configure_live_env(monkeypatch, drafts, history, timeout_seconds=300)
    run_id = "c" * 32
    history.rows.append(_expired_running_doc(run_id, runs._now_ms() - 1000))
    email_spy = Mock(return_value=True)
    monkeypatch.setattr(runs, "send_failure_email", email_spy)
    monkeypatch.setattr(runs, "_import_drafting", lambda: object())
    monkeypatch.setattr(runs, "restore_ai_draft", lambda *_: object())
    monkeypatch.setattr(runs, "extract_confirmed_send_to", lambda *_: SEND_TO)
    runs._maybe_send_failure_email(history, run_id, DRAFT_ID)
    assert email_spy.call_args.kwargs["timeout_seconds"] == 60


def test_scheduled_run_keeps_run_busy_recorded_by_executor(monkeypatch):
    docs, run_history, schedule_history = Collection(), Collection(), ScheduleCollection()
    docs.rows.append({"draftId": OLD, "status": "approved", "revision": REVISION, "state": {}})
    monkeypatch.setattr(schedules, "drafts_collection", lambda: docs)
    monkeypatch.setattr(runs, "drafts_collection", lambda: docs)
    monkeypatch.setattr(runs, "runs_collection", lambda: run_history)
    monkeypatch.setattr(schedules, "schedules_collection", lambda: schedule_history)
    monkeypatch.setattr(schedules, "_now", lambda: NOW)
    for name in ("container_name", "gmail_credential_id", "excel_credential_id", "workbook_id", "worksheet_id", "label_id"):
        monkeypatch.setattr(settings, f"live_run_{name}", "synthetic-only")
    monkeypatch.setattr(settings, "live_run_enabled", True)
    monkeypatch.setattr(
        runs,
        "get_run_runner",
        lambda _: Mock(return_value=runs.RunOutcome(status="failed", error_code="run_busy")),
    )
    monkeypatch.setattr(runs, "_maybe_send_failure_email", Mock())

    client = TestClient(app)
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=CONFIG).status_code == 200
    schedules._poll(schedule_history, NOW, DUE, threading.Event(), _inline)

    assert len(run_history.rows) == 1
    recorded = run_history.rows[0]
    assert recorded["trigger"] == "schedule"
    assert recorded["status"] == "failed"
    assert recorded["errorCode"] == "run_busy"
    assert not recorded["leaseHeld"]


def test_real_builder_workflow_passes_validation_and_rejects_extra_keys():
    import sys
    from dataclasses import replace
    from pathlib import Path

    ai_tests = str(Path(__file__).resolve().parents[2] / "ai" / "tests")
    added = ai_tests not in sys.path
    if added:
        sys.path.insert(0, ai_tests)
    try:
        from intent_helpers import DESCRIBED, DESCRIPTION_WITH_ADDRESS, FakeIntentModel, packet
        from test_gmail_to_excel_e2e import ExcelReviewMcp
    finally:
        if added and ai_tests in sys.path:
            sys.path.remove(ai_tests)

    from teachonce_ai.drafting import (
        answer_questions,
        build_run_workflow,
        create_draft,
        load_drafting_dependencies,
    )

    model = FakeIntentModel(DESCRIBED)
    deps = replace(load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    p = packet(DESCRIPTION_WITH_ADDRESS)
    draft = create_draft(p, draft_id="draft_real_builder", dependencies=deps)
    answers = [{"id": q.id, "value": q.suggested_answer} for q in draft.questions]
    ready = answer_questions(draft, answers, packet=p, dependencies=deps)
    assert ready.status == "ready"

    raw_wf = build_run_workflow(
        ready,
        confirmation={"confirmed": True, "actorId": "test", "confirmedAt": "2026-12-21T20:00:00Z"},
        setup={
            "gmailCredentialId": GMAIL_CRED,
            "excelCredentialId": EXCEL_CRED,
            "workbookId": WORKBOOK_ID,
            "worksheetId": WORKSHEET_ID,
            "labelId": LABEL_ID,
        },
        dependencies=deps,
    )
    prepared = prepare_live_workflow(raw_wf, workflow_id=live_workflow_id(), timezone="UTC", now=FIXED_NOW)
    send_to = ai_provider.extract_confirmed_send_to(ready)
    assert send_to

    # Real builder output passes unchanged.
    validate_live_workflow(
        prepared,
        expected_workbook_id=WORKBOOK_ID,
        expected_worksheet_id=WORKSHEET_ID,
        expected_gmail_credential_id=GMAIL_CRED,
        expected_excel_credential_id=EXCEL_CRED,
        expected_label_id=LABEL_ID,
        expected_send_to=send_to,
    )

    # Mutate each node once with an extra node-level key and once with an extra parameter key.
    assert len(prepared["nodes"]) == 6
    for idx in range(len(prepared["nodes"])):
        mutated_node = copy.deepcopy(prepared)
        mutated_node["nodes"][idx]["extraKey"] = True
        with pytest.raises(LiveSafetyError):
            validate_live_workflow(
                mutated_node,
                expected_workbook_id=WORKBOOK_ID,
                expected_worksheet_id=WORKSHEET_ID,
                expected_gmail_credential_id=GMAIL_CRED,
                expected_excel_credential_id=EXCEL_CRED,
                expected_label_id=LABEL_ID,
                expected_send_to=send_to,
            )

        mutated_param = copy.deepcopy(prepared)
        mutated_param["nodes"][idx]["parameters"]["extraParam"] = "nope"
        with pytest.raises(LiveSafetyError):
            validate_live_workflow(
                mutated_param,
                expected_workbook_id=WORKBOOK_ID,
                expected_worksheet_id=WORKSHEET_ID,
                expected_gmail_credential_id=GMAIL_CRED,
                expected_excel_credential_id=EXCEL_CRED,
                expected_label_id=LABEL_ID,
                expected_send_to=send_to,
            )
