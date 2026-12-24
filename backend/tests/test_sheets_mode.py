from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app import ai_provider, runs
from app.core.config import Settings, settings
from app.draft_provider import DraftProviderError, TrialNotConfiguredError
from app.live_runner import (
    LiveSafetyError,
    live_workflow_id,
    parse_live_execution_result,
    prepare_live_workflow,
    validate_live_workflow,
)
from app.packet import application
from app.trial_runner import (
    TRIAL_GMAIL_SEARCH_LIMIT,
    DockerExecutionResult,
    TrialExecutionResult,
    TrialSafetyError,
    _parse_execution_result,
    prepare_trial_workflow,
    trial_workflow_id,
    validate_trial_workflow,
)


def _sheets_trial_workflow(*, spreadsheet_id: str = "sheet-123", sheet_name: str = "Invoices"):
    wf = {
        "id": trial_workflow_id(),
        "name": "draft",
        "active": False,
        "settings": {"executionOrder": "v1"},
        "nodes": [
            {"id": "1", "name": "Start", "type": "n8n-nodes-base.manualTrigger", "typeVersion": 1, "position": [0, 0], "parameters": {}},
            {
                "id": "2",
                "name": "Search Gmail",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "position": [200, 0],
                "parameters": {"resource": "message", "operation": "getAll", "filters": {"q": "invoice"}, "limit": 50},
                "credentials": {"gmailOAuth2": {"id": "gmail-cred", "name": "Gmail"}},
            },
            {
                "id": "3",
                "name": "Map",
                "type": "n8n-nodes-base.set",
                "typeVersion": 3.4,
                "position": [400, 0],
                "parameters": {"mode": "manual", "includeOtherFields": False},
            },
            {
                "id": "4",
                "name": "Append Sheet",
                "type": "n8n-nodes-base.googleSheets",
                "typeVersion": 4.7,
                "position": [600, 0],
                "parameters": {
                    "resource": "sheet",
                    "operation": "append",
                    "documentId": {"__rl": True, "mode": "id", "value": spreadsheet_id},
                    "sheetName": {"__rl": True, "mode": "name", "value": sheet_name},
                    "columns": {"mappingMode": "autoMapInputData", "value": {}},
                    "options": {"handlingExtraData": "error", "cellFormat": "RAW"},
                },
                "credentials": {"googleSheetsOAuth2Api": {"id": "sheets-cred", "name": "Google Sheets"}},
            },
            {
                "id": "5",
                "name": "Mark",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "position": [400, 200],
                "parameters": {"resource": "message", "operation": "addLabels", "labelIds": ["Label_1"]},
                "credentials": {"gmailOAuth2": {"id": "gmail-cred", "name": "Gmail"}},
            },
            {
                "id": "6",
                "name": "Notify",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "position": [600, 200],
                "parameters": {"resource": "message", "operation": "send", "sendTo": "me@example.com", "subject": "s", "message": "m"},
                "credentials": {"gmailOAuth2": {"id": "gmail-cred", "name": "Gmail"}},
                "executeOnce": True,
            },
        ],
        "connections": {
            "Start": {"main": [[{"node": "Search Gmail", "type": "main", "index": 0}]]},
            "Search Gmail": {"main": [[{"node": "Map", "type": "main", "index": 0}, {"node": "Mark", "type": "main", "index": 0}]]},
            "Map": {"main": [[{"node": "Append Sheet", "type": "main", "index": 0}]]},
            "Mark": {"main": [[{"node": "Notify", "type": "main", "index": 0}]]},
        },
    }
    return wf


def test_config_spreadsheet_validation():
    assert Settings(_env_file=None).spreadsheet == "excel"
    assert Settings(_env_file=None).trial_sheet_name == "Invoices"
    assert Settings(_env_file=None, TEACHONCE_SPREADSHEET="sheets").spreadsheet == "sheets"
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TEACHONCE_SPREADSHEET="notion")


def test_packet_recognizes_sheets_hosts():
    assert application("https://docs.google.com/spreadsheets/d/abc/edit") == "docs.google.com"
    assert application("https://sheets.google.com/create") == "sheets.google.com"


def test_trial_runner_sheets_validation_and_safeguards():
    prepared = prepare_trial_workflow(_sheets_trial_workflow(), workflow_id=trial_workflow_id())
    validate_trial_workflow(
        prepared,
        spreadsheet="sheets",
        expected_spreadsheet_id="sheet-123",
        expected_sheet_name="Invoices",
        expected_gmail_credential_id="gmail-cred",
        expected_sheets_credential_id="sheets-cred",
    )

    # Excel mode rejects Google Sheets workflow.
    with pytest.raises(TrialSafetyError, match="disallowed_node_type"):
        validate_trial_workflow(
            prepared,
            spreadsheet="excel",
            expected_workbook_id="wb-1",
            expected_worksheet_id="ws-1",
            expected_gmail_credential_id="gmail-cred",
            expected_excel_credential_id="excel-cred",
        )

    # Wrong spreadsheet ID rejected.
    with pytest.raises(TrialSafetyError, match="spreadsheet_mismatch"):
        validate_trial_workflow(
            prepared,
            spreadsheet="sheets",
            expected_spreadsheet_id="other-sheet",
            expected_sheet_name="Invoices",
            expected_gmail_credential_id="gmail-cred",
            expected_sheets_credential_id="sheets-cred",
        )

    # Wrong sheet name rejected.
    with pytest.raises(TrialSafetyError, match="sheet_name_mismatch"):
        validate_trial_workflow(
            prepared,
            spreadsheet="sheets",
            expected_spreadsheet_id="sheet-123",
            expected_sheet_name="OtherTab",
            expected_gmail_credential_id="gmail-cred",
            expected_sheets_credential_id="sheets-cred",
        )

    # Wrong credential rejected.
    with pytest.raises(TrialSafetyError, match="disallowed_credential"):
        validate_trial_workflow(
            prepared,
            spreadsheet="sheets",
            expected_spreadsheet_id="sheet-123",
            expected_sheet_name="Invoices",
            expected_gmail_credential_id="gmail-cred",
            expected_sheets_credential_id="wrong-cred",
        )

    # Disallowed mapping mode rejected.
    bad_mode = deepcopy(prepared)
    next(n for n in bad_mode["nodes"] if n["type"] == "n8n-nodes-base.googleSheets")["parameters"]["columns"]["mappingMode"] = "defineBelow"
    with pytest.raises(TrialSafetyError, match="disallowed_sheets_operation"):
        validate_trial_workflow(
            bad_mode,
            spreadsheet="sheets",
            expected_spreadsheet_id="sheet-123",
            expected_sheet_name="Invoices",
            expected_gmail_credential_id="gmail-cred",
            expected_sheets_credential_id="sheets-cred",
        )

    # Success result counts rows written.
    stdout = json.dumps({
        "finished": True,
        "status": "success",
        "data": {
            "resultData": {
                "runData": {
                    "Search Gmail": [{"executionStatus": "success", "data": {"main": [[{}, {}]]}}],
                    "Append Sheet": [{"executionStatus": "success", "data": {"main": [[{}, {}]]}}],
                }
            }
        },
    })
    parsed = _parse_execution_result(prepared, 0, stdout, "", spreadsheet="sheets")
    assert parsed.status == "succeeded"
    assert parsed.gmail_count == 2
    assert parsed.rows_written == 2
    assert parsed.unconfirmed is False


def test_live_runner_sheets_validation_and_parsing():
    raw = _sheets_trial_workflow()
    search_node = next(n for n in raw["nodes"] if n["name"] == "Search Gmail")
    search_node["parameters"]["limit"] = 50
    prepared = prepare_live_workflow(raw, workflow_id=live_workflow_id())

    validate_live_workflow(
        prepared,
        spreadsheet="sheets",
        expected_spreadsheet_id="sheet-123",
        expected_sheet_name="Invoices",
        expected_gmail_credential_id="gmail-cred",
        expected_sheets_credential_id="sheets-cred",
        expected_label_id="Label_1",
        expected_send_to="me@example.com",
    )

    with pytest.raises(LiveSafetyError, match="disallowed_node"):
        validate_live_workflow(
            prepared,
            spreadsheet="excel",
            expected_workbook_id="wb-1",
            expected_worksheet_id="ws-1",
            expected_gmail_credential_id="gmail-cred",
            expected_excel_credential_id="excel-cred",
            expected_label_id="Label_1",
            expected_send_to="me@example.com",
        )

    stdout = json.dumps({
        "finished": True,
        "status": "success",
        "data": {
            "resultData": {
                # The strict parser needs one successful run of every node, trigger and map included.
                "runData": {
                    n["name"]: [{"executionStatus": "success", "data": {"main": [[{}]]}}]
                    for n in prepared["nodes"]
                }
            }
        },
    })
    res = parse_live_execution_result(
        prepared,
        DockerExecutionResult(stage="execute", status="ok", returncode=0, stdout=stdout),
        spreadsheet="sheets",
    )
    assert res.status == "succeeded"
    assert res.verified_apps == ("gmail", "sheets")


def test_ai_provider_sheets_settings_and_wording(monkeypatch):
    monkeypatch.setattr(settings, "spreadsheet", "sheets")
    monkeypatch.setattr(settings, "trial_container_name", "my-n8n")
    monkeypatch.setattr(settings, "trial_gmail_credential_id", "g1")
    monkeypatch.setattr(settings, "trial_sheets_credential_id", "s1")
    monkeypatch.setattr(settings, "trial_spreadsheet_id", "sp1")
    monkeypatch.setattr(settings, "trial_sheet_name", "Invoices")
    monkeypatch.setattr(settings, "trial_label_id", "L1")
    # Excel settings left empty — must NOT be required in sheets mode.
    monkeypatch.setattr(settings, "trial_excel_credential_id", "")
    monkeypatch.setattr(settings, "trial_workbook_id", "")
    monkeypatch.setattr(settings, "trial_worksheet_id", "")

    assert ai_provider.default_task() == "gmail-invoices-to-sheets"
    cfg = ai_provider._read_trial_settings()
    assert cfg["sheetsCredentialId"] == "s1"
    assert cfg["spreadsheetId"] == "sp1"
    assert cfg["sheetName"] == "Invoices"

    monkeypatch.setattr(settings, "trial_spreadsheet_id", "")
    with pytest.raises(TrialNotConfiguredError):
        ai_provider._read_trial_settings()

    class _Step:
        def __init__(self, sid):
            self.id = sid

    class _WfStep:
        def __init__(self, seq, cap):
            self.sequence = seq
            self.capability = cap

    class _Wf:
        steps = [_WfStep(1, "workflow.manual_start"), _WfStep(2, "gmail.search_messages"), _WfStep(3, "google_sheets.append_rows")]

    class _Draft:
        steps = [_Step("step_1"), _Step("step_2"), _Step("step_3")]
        workflow_draft = _Wf()

    result = ai_provider._map_execution_to_trial_result(
        _Draft(),
        TrialExecutionResult(status="succeeded", gmail_count=1, rows_written=1),
        spreadsheet="sheets",
    )
    assert "Google Sheet" in result.message
    assert "excel" not in result.message.lower()
    assert "workbook" not in result.message.lower()
    assert any("Google Sheet" in s.summary for s in result.steps)


def test_runs_live_settings_and_connections_sheets_mode(monkeypatch):
    monkeypatch.setattr(settings, "spreadsheet", "sheets")
    monkeypatch.setattr(settings, "live_run_enabled", True)
    monkeypatch.setattr(settings, "live_run_container_name", "my-n8n")
    monkeypatch.setattr(settings, "live_run_gmail_credential_id", "g1")
    monkeypatch.setattr(settings, "live_run_sheets_credential_id", "s1")
    monkeypatch.setattr(settings, "live_run_spreadsheet_id", "sp1")
    monkeypatch.setattr(settings, "live_run_sheet_name", "Invoices")
    monkeypatch.setattr(settings, "live_run_label_id", "L1")
    monkeypatch.setattr(settings, "live_run_excel_credential_id", "")
    monkeypatch.setattr(settings, "live_run_workbook_id", "")
    monkeypatch.setattr(settings, "live_run_worksheet_id", "")

    setup = runs._live_settings()
    assert setup.spreadsheet == "sheets"
    assert setup.sheets_credential_id == "s1"
    assert "Google Sheet" in (runs._run_error_message("run_failed") or "")
    assert "workbook" not in (runs._run_error_message("run_failed") or "").lower()


def _sheets_node(workflow):
    return next(n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.googleSheets")


@pytest.mark.parametrize(
    "mutator,expected_match",
    [
        (lambda p: p.__setitem__("extraParam", "x"), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("options", {"cellFormat": "RAW"}), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("options", "bad"), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData"}), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {"a": "b"}}), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {}, "schema": []}), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {}, "matchingColumns": []}), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {}, "extra": 1}), "disallowed_sheets_operation"),
        (lambda p: p.__setitem__("documentId", {"__rl": True, "mode": "id", "value": "sheet-123", "cachedResultName": "X"}), "spreadsheet_mismatch"),
        (lambda p: p.__setitem__("sheetName", {"__rl": True, "mode": "name", "value": "Invoices", "cachedResultName": "X"}), "sheet_name_mismatch"),
        (lambda p: p.__setitem__("documentId", {"__rl": True, "mode": "url", "value": "sheet-123"}), "spreadsheet_mismatch"),
        (lambda p: p.__setitem__("sheetName", {"__rl": True, "mode": "id", "value": "Invoices"}), "sheet_name_mismatch"),
    ],
)
def test_trial_runner_sheets_strict_parameter_and_locator_rejections(mutator, expected_match):
    prepared = prepare_trial_workflow(_sheets_trial_workflow(), workflow_id=trial_workflow_id())
    mutator(_sheets_node(prepared)["parameters"])
    with pytest.raises(TrialSafetyError, match=expected_match):
        validate_trial_workflow(
            prepared,
            spreadsheet="sheets",
            expected_spreadsheet_id="sheet-123",
            expected_sheet_name="Invoices",
            expected_gmail_credential_id="gmail-cred",
            expected_sheets_credential_id="sheets-cred",
        )


@pytest.mark.parametrize(
    "options",
    [
        None,
        {},
        {"cellFormat": "RAW"},
        {"handlingExtraData": "error"},
        {"handlingExtraData": "error", "cellFormat": "USER_ENTERED"},
        {"handlingExtraData": "insertInNewColumn", "cellFormat": "RAW"},
    ],
)
def test_trial_and_live_runner_require_exact_sheets_options(options):
    """Missing or looser options would let n8n rewrite headers or run email text as formulas."""
    for prepare, validate, workflow_id, extra, error, match in (
        (prepare_trial_workflow, validate_trial_workflow, trial_workflow_id(), {},
         TrialSafetyError, "disallowed_sheets_operation"),
        (prepare_live_workflow, validate_live_workflow, live_workflow_id(),
         {"expected_label_id": "Label_1", "expected_send_to": "me@example.com"},
         LiveSafetyError, "disallowed_sheets_parameter"),
    ):
        raw = _sheets_trial_workflow()
        next(n for n in raw["nodes"] if n["name"] == "Search Gmail")["parameters"]["limit"] = 50
        prepared = prepare(raw, workflow_id=workflow_id)
        params = _sheets_node(prepared)["parameters"]
        if options is None:
            params.pop("options", None)
        else:
            params["options"] = options
        with pytest.raises(error, match=match):
            validate(
                prepared,
                spreadsheet="sheets",
                expected_spreadsheet_id="sheet-123",
                expected_sheet_name="Invoices",
                expected_gmail_credential_id="gmail-cred",
                expected_sheets_credential_id="sheets-cred",
                **extra,
            )


@pytest.mark.parametrize(
    "mutator,expected_match",
    [
        (lambda p: p.__setitem__("extraParam", "x"), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("options", {"cellFormat": "RAW"}), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("options", "bad"), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData"}), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {"a": "b"}}), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {}, "schema": []}), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("columns", {"mappingMode": "autoMapInputData", "value": {}, "matchingColumns": []}), "disallowed_sheets_parameter"),
        (lambda p: p.__setitem__("documentId", {"__rl": True, "mode": "id", "value": "sheet-123", "cachedResultName": "X"}), "spreadsheet_mismatch"),
        (lambda p: p.__setitem__("sheetName", {"__rl": True, "mode": "name", "value": "Invoices", "cachedResultName": "X"}), "sheet_name_mismatch"),
    ],
)
def test_live_runner_sheets_strict_parameter_and_locator_rejections(mutator, expected_match):
    prepared = prepare_live_workflow(_sheets_trial_workflow(), workflow_id=live_workflow_id())
    mutator(_sheets_node(prepared)["parameters"])
    with pytest.raises(LiveSafetyError, match=expected_match):
        validate_live_workflow(
            prepared,
            spreadsheet="sheets",
            expected_spreadsheet_id="sheet-123",
            expected_sheet_name="Invoices",
            expected_gmail_credential_id="gmail-cred",
            expected_sheets_credential_id="sheets-cred",
            expected_label_id="Label_1",
            expected_send_to="me@example.com",
        )


def test_sheets_end_to_end_draft_to_trial_and_live_validation():
    from dataclasses import replace

    from teachonce_ai import drafting
    from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
    from teachonce_ai.ports import NodeValidationResult, WorkflowValidationResult

    class _StaticModel:
        model_id = "test-model"

        def generate(self, request, *, max_output_tokens):
            return {
                "match": "gmail_invoices_to_excel",
                "emailSearch": "subject:invoice",
                "columns": ["From", "Subject", "Received date"],
                "summaryEmailTo": "me@example.com",
            }

    class _SheetsReviewMcp:
        metadata_version = "sheets-backend-e2e-mcp"
        catalog = NodeCatalog(runtimeVersion="2.38.7", catalogHash="c" * 64, nodeCount=4)

        def __init__(self):
            gmail_props = [
                {"name": "resource", "type": "options", "options": [{"value": "message"}, {"value": "draft"}]},
                {"name": "operation", "type": "options", "options": [{"value": "send"}, {"value": "get"}, {"value": "getAll"}, {"value": "addLabels"}]},
                {"name": "messageId", "type": "string"},
                {"name": "labelIds", "type": "multiOptions"},
                {"name": "sendTo", "type": "string"},
                {"name": "subject", "type": "string"},
                {"name": "message", "type": "string"},
                {"name": "limit", "type": "number"},
                {"name": "filters", "type": "collection", "options": [{"name": "q", "type": "string"}]},
            ]
            set_props = [
                {"name": "mode", "type": "options", "options": [{"value": "manual"}, {"value": "raw"}]},
                {"name": "assignments", "type": "assignmentCollection", "default": {"assignments": []}},
                {"name": "includeOtherFields", "type": "boolean"},
            ]
            sheets_props = [
                {"name": "resource", "type": "options", "options": [{"value": "sheet"}]},
                {"name": "operation", "type": "options", "options": [{"value": "append"}, {"value": "read"}]},
                {"name": "sheetName", "type": "resourceLocator"},
                {"name": "documentId", "type": "resourceLocator"},
                {"name": "columns", "type": "resourceMapper"},
            ]
            self.definitions = {
                "n8n-nodes-base.manualTrigger": NodeDefinition(
                    nodeType="n8n-nodes-base.manualTrigger",
                    versions=[1],
                    displayName="Manual Trigger",
                    group=["trigger"],
                    properties=[],
                    versionProperties={"1": []},
                ),
                "n8n-nodes-base.gmail": NodeDefinition(
                    nodeType="n8n-nodes-base.gmail",
                    versions=[2.2],
                    displayName="Gmail",
                    group=["transform"],
                    properties=gmail_props,
                    versionProperties={"2.2": gmail_props},
                ),
                "n8n-nodes-base.set": NodeDefinition(
                    nodeType="n8n-nodes-base.set",
                    versions=[3.4],
                    displayName="Edit Fields",
                    group=["transform"],
                    properties=set_props,
                    versionProperties={"3.4": set_props},
                ),
                "n8n-nodes-base.googleSheets": NodeDefinition(
                    nodeType="n8n-nodes-base.googleSheets",
                    versions=[4.7],
                    displayName="Google Sheets",
                    group=["transform"],
                    properties=sheets_props,
                    versionProperties={"4.7": sheets_props},
                ),
            }

        def search_nodes(self, query):
            return []

        def get_node_definition(self, node_type):
            return self.definitions[node_type]

        def validate_node(self, node_json):
            return NodeValidationResult(valid=True, errors=[], warnings=[], summary="valid")

        def validate_workflow(self, workflow_json):
            return WorkflowValidationResult(valid=True, errors=[], warnings=[], nodeCount=6, triggerCount=1, summary="valid")

    packet = {
        "schemaVersion": "1.0.0",
        "packetId": "packet_sheets_e2e",
        "session": {
            "sessionId": "session_sheets_e2e",
            "taskName": "Gmail to Google Sheets",
            "locale": "en",
            "timezone": "UTC",
            "startedAt": "2026-01-01T10:00:00+00:00",
            "endedAt": "2026-01-01T10:05:00+00:00",
            "rrwebEventCount": 2,
        },
        "privacy": {"reviewedByUser": True, "credentialsIncluded": False, "allowedForAI": True},
        "goalHint": {
            "summary": "Copy invoice emails to Google Sheets and email me@example.com",
            "userAnnotations": [{"kind": "task_description", "text": "Copy invoice emails to Google Sheets and email me@example.com"}],
        },
        "availableConnections": [],
        "phases": [{"phaseId": "phase_1", "sequence": 1, "label": "Invoices", "actionIds": ["a1", "a2"]}],
        "actions": [
            {"actionId": "a1", "phaseId": "phase_1", "sequence": 1, "timestampMs": 1000, "sourceEventIndex": 0, "kind": "click", "application": "mail.google.com", "target": "Search", "input": None, "result": {"downloadRef": None}, "evidenceRefs": ["evt_0"], "confidence": 1.0},
            {"actionId": "a2", "phaseId": "phase_1", "sequence": 2, "timestampMs": 2000, "sourceEventIndex": 1, "kind": "click", "application": "docs.google.com/spreadsheets/d/sheet-123", "target": "Sheet", "input": None, "result": {"downloadRef": None}, "evidenceRefs": ["evt_1"], "confidence": 1.0},
        ],
        "captures": [],
    }
    setup = {
        "gmailCredentialId": "gmail-cred",
        "sheetsCredentialId": "sheets-cred",
        "spreadsheetId": "sheet-123",
        "sheetName": "Invoices",
        "labelId": "Label_1",
    }
    confirmation = {"confirmed": True, "actorId": "user-review", "confirmedAt": "2026-12-21T20:00:00Z"}
    deps = replace(
        drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=_StaticModel()),
        mcp=_SheetsReviewMcp(),
    )

    draft = drafting.create_draft(packet, draft_id="draft_sheets_e2e", dependencies=deps)
    answers = [{"id": q.id, "value": q.suggested_answer} for q in draft.questions]
    ready = drafting.answer_questions(draft, answers, packet=packet, dependencies=deps)

    # Trial path: build_trial_workflow -> apply_trial_setup -> prepare_trial_workflow -> validate_trial_workflow
    trial_raw = drafting.build_trial_workflow(ready, confirmation=confirmation, dependencies=deps)
    trial_configured = drafting.apply_trial_setup(trial_raw, setup)
    trial_prepared = prepare_trial_workflow(trial_configured, workflow_id=trial_workflow_id())
    validate_trial_workflow(
        trial_prepared,
        spreadsheet="sheets",
        expected_spreadsheet_id="sheet-123",
        expected_sheet_name="Invoices",
        expected_gmail_credential_id="gmail-cred",
        expected_sheets_credential_id="sheets-cred",
    )

    # Preview path: the same compiled workflow, cut before the append.
    preview = prepare_trial_workflow(trial_configured, workflow_id=trial_workflow_id(), preview=True)
    validate_trial_workflow(
        preview,
        spreadsheet="sheets",
        expected_gmail_credential_id="gmail-cred",
        expected_sheets_credential_id="sheets-cred",
        preview=True,
    )
    assert sorted(n["type"].split(".")[1] for n in preview["nodes"]) == ["gmail", "manualTrigger", "set"]

    # Real run path: build_run_workflow -> prepare_live_workflow -> validate_live_workflow
    run_wf = drafting.build_run_workflow(ready, confirmation=confirmation, setup=setup, dependencies=deps)
    live_prepared = prepare_live_workflow(run_wf, workflow_id=live_workflow_id())
    validate_live_workflow(
        live_prepared,
        spreadsheet="sheets",
        expected_spreadsheet_id="sheet-123",
        expected_sheet_name="Invoices",
        expected_gmail_credential_id="gmail-cred",
        expected_sheets_credential_id="sheets-cred",
        expected_label_id="Label_1",
        expected_send_to="me@example.com",
    )
