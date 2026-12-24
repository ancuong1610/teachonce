from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
from test_gmail_to_excel_e2e import ExcelReviewMcp

from teachonce_ai import drafting
from teachonce_ai.backend_packet import adapt_backend_packet
from teachonce_ai.change import build_change_request
from teachonce_ai.contracts.n8n_mcp import NodeDefinition
from teachonce_ai.intent import (
    FIXED_MESSAGE_SHEETS,
    IntentNotSupported,
    build_request,
    plan_gmail_to_excel,
    recorded_sites,
    resolve_intent,
)
from teachonce_ai.intent import IntentOutput
from teachonce_ai.local_pipeline import load_local_dependencies

FIXTURES = Path(__file__).parents[1] / "fixtures/backend"


class _StaticModel:
    model_id = "test-model"

    def __init__(self, response):
        self.response = response
        self.requests = []

    def generate(self, request, *, max_output_tokens):
        self.requests.append(request)
        return deepcopy(self.response)


def _backend_packet(sheet_host: str = "docs.google.com", description: str = "Copy invoice emails to Google Sheets and email me@example.com"):
    return {
        "schemaVersion": "1.0.0",
        "packetId": "packet_sheets_001",
        "session": {
            "sessionId": "session_sheets_001",
            "taskName": "Gmail to Google Sheets",
            "locale": "en",
            "timezone": "UTC",
            "startedAt": "2026-01-01T10:00:00+00:00",
            "endedAt": "2026-01-01T10:05:00+00:00",
            "rrwebEventCount": 2,
        },
        "privacy": {
            "reviewedByUser": True,
            "credentialsIncluded": False,
            "allowedForAI": True,
        },
        "goalHint": {
            "summary": description,
            "userAnnotations": [{"kind": "task_description", "text": description}],
        },
        "availableConnections": [],
        "phases": [
            {"phaseId": "phase_1", "sequence": 1, "label": "Invoices", "actionIds": ["a1", "a2"]},
        ],
        "actions": [
            {
                "actionId": "a1",
                "phaseId": "phase_1",
                "sequence": 1,
                "timestampMs": 1000,
                "sourceEventIndex": 0,
                "kind": "click",
                "application": "mail.google.com",
                "target": "Search",
                "input": None,
                "result": {"downloadRef": None},
                "evidenceRefs": ["evt_0"],
                "confidence": 1.0,
            },
            {
                "actionId": "a2",
                "phaseId": "phase_1",
                "sequence": 2,
                "timestampMs": 2000,
                "sourceEventIndex": 1,
                "kind": "click",
                "application": sheet_host,
                "target": "Sheet",
                "input": None,
                "result": {"downloadRef": None},
                "evidenceRefs": ["evt_1"],
                "confidence": 1.0,
            },
        ],
        "captures": [],
    }


def test_sheets_hosts_and_intent_instructions():
    for host in ("docs.google.com", "sheets.google.com"):
        adapted = adapt_backend_packet(_backend_packet(sheet_host=host))
        assert recorded_sites(adapted, spreadsheet="sheets") == (True, True)
        assert recorded_sites(adapted, spreadsheet="excel") == (True, False)

    docs_packet = adapt_backend_packet(_backend_packet(sheet_host="docs.google.com/document/d/abc"))
    assert recorded_sites(docs_packet, spreadsheet="sheets") == (True, False)

    spreadsheets_packet = adapt_backend_packet(
        _backend_packet(sheet_host="docs.google.com/spreadsheets/d/abc")
    )
    assert recorded_sites(spreadsheets_packet, spreadsheet="sheets") == (True, True)

    req = build_request(spreadsheets_packet, "copy invoices to Google Sheets", spreadsheet="sheets")
    assert "Google Sheets" in req["instructions"]
    assert "Excel" not in req["instructions"]


def test_sheets_description_mentioning_sheets_not_contradiction():
    packet = adapt_backend_packet(_backend_packet())
    intent = IntentOutput(
        match="unclear",
        emailSearch="invoice",
        columns=["From", "Subject"],
        summaryEmailTo=None,
    )
    resolved = resolve_intent(
        intent,
        packet,
        "Copy invoice emails to Google Sheets",
        spreadsheet="sheets",
    )
    assert resolved["query"] == "invoice"

    with pytest.raises(IntentNotSupported):
        resolve_intent(
            intent,
            packet,
            "Copy invoice emails to Excel",
            spreadsheet="sheets",
        )


def test_sheets_create_draft_change_and_cross_mode_rejection():
    intent_reply = {
        "match": "gmail_invoices_to_excel",
        "emailSearch": "subject:invoice",
        "columns": ["From", "Subject", "Received date"],
        "summaryEmailTo": "me@example.com",
    }
    model = _StaticModel(intent_reply)
    sheets_deps = drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=model)
    excel_deps = drafting.load_drafting_dependencies(task="gmail-to-excel", model=model)
    packet = _backend_packet()

    draft = drafting.create_draft(packet, draft_id="draft_sheets_1", dependencies=sheets_deps)
    assert draft.status == "needs_answers"
    assert "Google Sheets" in draft.goal
    assert "excel" not in draft.goal.lower()
    assert "workbook" not in draft.goal.lower()
    caps = [step.capability for step in draft.workflow_draft.steps]
    assert "google_sheets.append_rows" in caps
    assert "microsoft_excel.append_rows" not in caps

    notify_step = next(s for s in draft.workflow_draft.steps if s.capability == "gmail.send_message")
    msg_field = next(f for f in notify_step.config if f.field_path == "message")
    assert msg_field.value == FIXED_MESSAGE_SHEETS

    # Cross-mode rejection: sheets draft cannot be answered or changed under excel deps.
    with pytest.raises(drafting.DraftingError) as exc:
        drafting.answer_questions(
            draft,
            [{"id": draft.questions[0].id, "value": "subject:invoice"}],
            packet=packet,
            dependencies=excel_deps,
        )
    assert exc.value.code == "VERSION_MISMATCH"

    # Answering all questions makes the draft ready.
    answers = [
        {"id": q.id, "value": q.suggested_answer}
        for q in draft.questions
    ]
    ready = drafting.answer_questions(draft, answers, packet=packet, dependencies=sheets_deps)
    assert ready.status == "ready"

    # Trial requirements name Google Sheets slots.
    reqs = drafting.trial_requirements(ready, sheets_deps)
    req_keys = {item["key"] for item in reqs}
    assert req_keys == {"gmailCredentialId", "sheetsCredentialId", "spreadsheetId", "sheetName", "labelId"}

    # Change proposal works in sheets mode and names Google Sheets.
    change_model = _StaticModel({
        "supported": True,
        "emailSearch": "from:acme.example invoice",
        "columns": None,
        "summaryEmailTo": None,
    })
    sheets_change_deps = drafting.load_drafting_dependencies(
        task="gmail-invoices-to-sheets", model=change_model
    )
    changed = drafting.propose_change(
        ready,
        "only invoices from acme.example",
        packet=packet,
        draft_id="draft_sheets_2",
        dependencies=sheets_change_deps,
    )
    assert changed.status == "needs_answers"
    assert "Google Sheets" in change_model.requests[0]["instructions"]

    change_req = build_change_request({"emailSearch": "invoice", "columns": ["From"], "summaryEmailTo": None}, "only from acme", spreadsheet="sheets")
    assert "Google Sheets" in change_req["instructions"]
    assert "Excel" not in change_req["instructions"]


def test_apply_trial_setup_google_sheets():
    workflow = {
        "active": False,
        "nodes": [
            {"id": "1", "name": "Start", "type": "n8n-nodes-base.manualTrigger", "parameters": {}},
            {
                "id": "2",
                "name": "Search",
                "type": "n8n-nodes-base.gmail",
                "parameters": {"resource": "message", "operation": "getAll"},
            },
            {
                "id": "3",
                "name": "Sheets",
                "type": "n8n-nodes-base.googleSheets",
                "typeVersion": 4.7,
                "parameters": {
                    "resource": "sheet",
                    "operation": "append",
                    "columns": {"mappingMode": "autoMapInputData"},
                    "documentId": {"__rl": True, "mode": "id", "value": ""},
                    "sheetName": {"__rl": True, "mode": "name", "value": ""},
                },
            },
            {
                "id": "4",
                "name": "Label",
                "type": "n8n-nodes-base.gmail",
                "parameters": {"resource": "message", "operation": "addLabels", "labelIds": []},
            },
        ],
    }
    setup = {
        "gmailCredentialId": "cred-gmail",
        "sheetsCredentialId": "cred-sheets",
        "spreadsheetId": "sheet-id-123",
        "sheetName": "Invoices",
        "labelId": "Label_123",
    }
    configured = drafting.apply_trial_setup(workflow, setup)
    sheets_node = next(n for n in configured["nodes"] if n["type"] == "n8n-nodes-base.googleSheets")
    assert sheets_node["credentials"]["googleSheetsOAuth2Api"]["id"] == "cred-sheets"
    assert sheets_node["parameters"]["documentId"] == {"__rl": True, "mode": "id", "value": "sheet-id-123"}
    assert sheets_node["parameters"]["sheetName"] == {"__rl": True, "mode": "name", "value": "Invoices"}
    assert sheets_node["parameters"]["columns"]["mappingMode"] == "autoMapInputData"
    assert sheets_node["parameters"]["options"] == {"handlingExtraData": "error", "cellFormat": "RAW"}


class _SheetsReviewMcp(ExcelReviewMcp):
    metadata_version = "gmail-invoices-to-sheets-test-mcp"

    def __init__(self):
        super().__init__()
        sheets_properties = [
            {"name": "resource", "type": "options", "options": [{"value": "sheet"}]},
            {"name": "operation", "type": "options", "options": [{"value": "append"}, {"value": "read"}]},
            {"name": "sheetName", "type": "resourceLocator"},
            {"name": "documentId", "type": "resourceLocator"},
            {"name": "columns", "type": "resourceMapper"},
        ]
        self.definitions["n8n-nodes-base.googleSheets"] = NodeDefinition(
            nodeType="n8n-nodes-base.googleSheets",
            versions=[4.7],
            displayName="Google Sheets",
            group=["transform"],
            properties=sheets_properties,
            versionProperties={"4.7": sheets_properties},
        )


def test_sheets_end_to_end_build_trial_and_run_workflow():
    intent_reply = {
        "match": "gmail_invoices_to_excel",
        "emailSearch": "subject:invoice",
        "columns": ["From", "Subject", "Received date"],
        "summaryEmailTo": "me@example.com",
    }
    model = _StaticModel(intent_reply)
    mcp = _SheetsReviewMcp()
    deps = replace(
        drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=model),
        mcp=mcp,
    )
    packet = _backend_packet()

    draft = drafting.create_draft(packet, draft_id="draft_sheets_e2e", dependencies=deps)
    assert draft.status == "needs_answers"
    answers = [{"id": q.id, "value": q.suggested_answer} for q in draft.questions]
    ready = drafting.answer_questions(draft, answers, packet=packet, dependencies=deps)
    assert ready.status == "ready"

    confirmation = {
        "confirmed": True,
        "actorId": "user-review",
        "confirmedAt": "2026-12-21T20:00:00Z",
    }
    setup = {
        "gmailCredentialId": "cred-gmail",
        "sheetsCredentialId": "cred-sheets",
        "spreadsheetId": "sheet-id-123",
        "sheetName": "Invoices",
        "labelId": "Label_123",
    }

    trial_wf = drafting.build_trial_workflow(
        ready, confirmation=confirmation, dependencies=deps
    )
    configured = drafting.apply_trial_setup(trial_wf, setup)
    sheets_node = next(n for n in configured["nodes"] if n["type"] == "n8n-nodes-base.googleSheets")
    assert sheets_node["parameters"]["columns"] == {
        "mappingMode": "autoMapInputData",
        "value": {},
    }
    assert sheets_node["parameters"]["documentId"] == {
        "__rl": True,
        "mode": "id",
        "value": "sheet-id-123",
    }
    assert sheets_node["parameters"]["sheetName"] == {
        "__rl": True,
        "mode": "name",
        "value": "Invoices",
    }

    run_wf = drafting.build_run_workflow(
        ready, confirmation=confirmation, setup=setup, dependencies=deps
    )
    run_sheets_node = next(n for n in run_wf["nodes"] if n["type"] == "n8n-nodes-base.googleSheets")
    assert run_sheets_node["parameters"]["columns"] == {
        "mappingMode": "autoMapInputData",
        "value": {},
    }
    assert run_sheets_node["parameters"]["options"] == {"handlingExtraData": "error", "cellFormat": "RAW"}


def test_unsupported_recording_says_what_is_missing():
    unclear = IntentOutput(match="unclear", emailSearch=None, columns=[], summaryEmailTo=None)
    model = _StaticModel(unclear.model_dump(by_alias=True))
    deps = drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=model)
    payload = _backend_packet()
    for action in payload["actions"]:
        action["application"] = "mail.google.com"
    with pytest.raises(drafting.DraftingError) as error:
        drafting.create_draft(payload, draft_id="d", dependencies=deps)
    assert "did not see your sheet in Google Sheets" in error.value.message


def test_outdated_reason_names_the_spreadsheet_switch():
    reply = {"match": "gmail_invoices_to_excel", "emailSearch": "subject:invoice",
             "columns": ["From"], "summaryEmailTo": "me@example.com"}
    model = _StaticModel(reply)
    sheets = drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=model)
    excel = drafting.load_drafting_dependencies(task="gmail-to-excel", model=model)
    excel_packet = _backend_packet()
    for action in excel_packet["actions"]:
        if "docs.google.com" in action["application"]:
            action["application"] = "excel.cloud.microsoft"
    old = drafting.create_draft(excel_packet, draft_id="d", dependencies=excel)
    assert drafting.outdated_reason(old, excel) is None
    assert "Excel" in drafting.outdated_reason(old, sheets)


def _sheets_deps(response):
    model = _StaticModel(response)
    deps = drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=model)
    return deps, model


def _real_shaped_packet():
    """Synthetic, shaped like the converter's output for a real Gmail + Sheets recording:
    bare hosts, page loads, icon controls named by their tag, typing in cells, no description."""
    steps = [
        ("open_page", "mail.google.com", "page"),
        ("click", "mail.google.com", "Search mail"),
        ("type", "mail.google.com", "input"),
        ("click", "mail.google.com", "div"),
        ("open_page", "docs.google.com", "page"),
        ("click", "docs.google.com", "div"),
        ("type", "docs.google.com", "div"),
    ]
    packet = _backend_packet()
    packet["goalHint"] = {"summary": "Recorded task", "userAnnotations": []}
    packet["actions"] = [
        {
            **packet["actions"][0],
            "actionId": f"action_{n}",
            "sequence": n,
            "timestampMs": n * 1000,
            "sourceEventIndex": n,
            "kind": kind,
            "application": host,
            "target": target,
            "input": {"classification": "sensitive", "capturePolicy": "masked"}
            if kind == "type"
            else None,
            "evidenceRefs": [f"evt_{n}"],
        }
        for n, (kind, host, target) in enumerate(steps, 1)
    ]
    packet["phases"][0]["actionIds"] = [a["actionId"] for a in packet["actions"]]
    return packet


def test_real_shaped_gmail_and_sheets_recording_becomes_a_draft():
    deps, model = _sheets_deps(
        {"match": "unclear", "emailSearch": None, "columns": [], "summaryEmailTo": None}
    )
    result = drafting.create_draft(_real_shaped_packet(), draft_id="d", dependencies=deps)

    assert len(model.requests) == 1
    assert [step.app for step in result.steps] == [None, "gmail", None, "sheets", "gmail", "gmail"]
    assert [q.id.rsplit("_", 1)[-1] for q in result.questions] == ["query", "columns", "email"]


def test_recording_with_only_screenshots_says_nothing_was_recorded():
    packet = _backend_packet()
    packet["actions"] = []
    packet["phases"][0]["actionIds"] = []
    deps, model = _sheets_deps({})

    with pytest.raises(drafting.DraftingError) as error:
        drafting.create_draft(packet, draft_id="d", dependencies=deps)

    assert error.value.code == "UNSUPPORTED_OPERATIONS"
    assert "recorded no clicks or typing" in error.value.message
    assert model.requests == []


def test_amount_column_reads_the_full_message_and_never_changes_headers():
    model = _StaticModel({
        "match": "gmail_invoices_to_excel",
        "emailSearch": "subject:invoice",
        "columns": ["From", "Subject", "Received date", "Amount"],
        "summaryEmailTo": "me@example.com",
    })
    deps = replace(
        drafting.load_drafting_dependencies(task="gmail-invoices-to-sheets", model=model),
        mcp=_SheetsReviewMcp(),
    )
    packet = _backend_packet()
    draft = drafting.create_draft(packet, draft_id="draft_amount", dependencies=deps)
    answers = [{"id": q.id, "value": q.suggested_answer} for q in draft.questions]
    ready = drafting.answer_questions(draft, answers, packet=packet, dependencies=deps)
    workflow = drafting.build_run_workflow(
        ready,
        confirmation={"confirmed": True, "actorId": "u", "confirmedAt": "2026-12-21T20:00:00Z"},
        setup={
            "gmailCredentialId": "g", "sheetsCredentialId": "s", "spreadsheetId": "i",
            "sheetName": "Invoices", "labelId": "L",
        },
        dependencies=deps,
    )
    nodes = {n["type"]: n for n in workflow["nodes"] if n["type"] != "n8n-nodes-base.gmail"}
    search = next(n for n in workflow["nodes"] if n["parameters"].get("operation") == "getAll")
    assert search["parameters"]["simple"] is False
    assigned = nodes["n8n-nodes-base.set"]["parameters"]["assignments"]["assignments"]
    assert [a["name"] for a in assigned] == ["From", "Subject", "Received", "Amount"]
    assert "$json.date" in assigned[2]["value"]
    options = nodes["n8n-nodes-base.googleSheets"]["parameters"]["options"]
    assert options == {"handlingExtraData": "error", "cellFormat": "RAW"}
