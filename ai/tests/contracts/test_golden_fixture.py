import json
from pathlib import Path

from teachonce_ai.contracts.clarification import ClarificationAnswer, ClarificationQuestion
from teachonce_ai.contracts.interaction_packet import InteractionPacket
from teachonce_ai.contracts.n8n_artifact import N8nArtifact
from teachonce_ai.contracts.process_draft import ProcessDraft
from teachonce_ai.contracts.workflow_ir import WorkflowIR

FIXTURE_DIR = Path(__file__).parents[2] / "fixtures" / "gmail-to-sheets"


def load_json(name: str):
    return json.loads((FIXTURE_DIR / name).read_text())


def load_catalog():
    return json.loads(
        (FIXTURE_DIR.parents[1] / "capability-catalog" / "mvp-capabilities.json").read_text()
    )


def test_all_golden_artifacts_match_contracts():
    InteractionPacket.model_validate(load_json("interaction-packet.json"))
    ProcessDraft.model_validate(load_json("expected-process-draft.json"))
    ClarificationQuestion.model_validate(load_json("expected-clarification.json"))
    answers = load_json("confirmed-answers.json")
    assert [ClarificationAnswer.model_validate(item) for item in answers]
    WorkflowIR.model_validate(load_json("expected-workflow-ir.json"))
    N8nArtifact.model_validate(load_json("expected-n8n-artifact.json"))


def test_packet_uses_exact_ids_active_revisions_and_logical_order():
    packet = InteractionPacket.model_validate(load_json("interaction-packet.json"))
    assert packet.packet_id == "pkt_gmail_sheets_001"
    assert packet.session.session_id == "ses_gmail_sheets_001"
    assert [phase.phase_id for phase in packet.recording_phases] == [
        f"phase_{number:03}" for number in range(1, 7)
    ]
    assert [phase.revision for phase in packet.recording_phases] == [2, 1, 1, 1, 1, 1]
    assert [phase.replaces_revision for phase in packet.recording_phases] == [
        1,
        None,
        None,
        None,
        None,
        None,
    ]
    assert [action.action_id for action in packet.actions] == [
        f"act_{number:03}" for number in range(1, 13)
    ]
    assert [capture.capture_id for capture in packet.captures] == [
        f"cap_{number:03}" for number in range(1, 7)
    ]
    assert [phase.sequence for phase in packet.recording_phases] == [1, 2, 3, 4, 5, 6]
    assert {
        phase.phase_id: [
            action.sequence for action in packet.actions if action.phase_id == phase.phase_id
        ]
        for phase in packet.recording_phases
    } == {f"phase_{number:03}": [1, 2] for number in range(1, 7)}
    observed = [action.observed_at for action in packet.actions]
    assert observed != sorted(observed)


def test_all_action_capture_and_draft_evidence_references_resolve():
    packet = load_json("interaction-packet.json")
    draft = load_json("expected-process-draft.json")
    question = load_json("expected-clarification.json")
    workflow_ir = load_json("expected-workflow-ir.json")
    action_ids = {action["actionId"] for action in packet["actions"]}
    capture_ids = {capture["captureId"] for capture in packet["captures"]}
    referenced_captures = {
        capture_id for action in packet["actions"] for capture_id in action["evidenceRefs"]
    }
    referenced_actions = set(draft["goal"]["evidenceActionIds"])
    referenced_actions.update(question["evidenceActionIds"])
    referenced_actions.update(
        action_id
        for phase in draft["businessPhases"]
        for action_id in phase["evidenceActionIds"]
    )
    referenced_actions.update(
        action_id for step in workflow_ir["steps"] for action_id in step["evidenceActionIds"]
    )
    referenced_actions.update(annotation["actionId"] for annotation in packet["userAnnotations"])
    active_phases = {
        (phase["phaseId"], phase["revision"]) for phase in packet["recordingPhases"]
    }
    referenced_phases = {
        (source["phaseId"], source["revision"])
        for phase in draft["businessPhases"]
        for source in phase["sourcePhaseRefs"]
    }
    assert referenced_captures == capture_ids
    assert referenced_actions <= action_ids
    assert referenced_phases <= active_phases
    assert {capture["actionId"] for capture in packet["captures"]} <= action_ids
    assert question["key"] in {item["key"] for item in draft["unknowns"]}


def test_workflow_source_chain_resolves():
    packet = load_json("interaction-packet.json")
    draft = load_json("expected-process-draft.json")
    question = load_json("expected-clarification.json")
    answers = load_json("confirmed-answers.json")
    workflow_ir = load_json("expected-workflow-ir.json")
    artifact = load_json("expected-n8n-artifact.json")
    assert draft["sourcePacket"] == {
        "packetId": packet["packetId"],
        "schemaVersion": packet["schemaVersion"],
    }
    assert workflow_ir["source"] == {
        "packetId": packet["packetId"],
        "draftId": draft["draftId"],
        "confirmedQuestionIds": [question["questionId"]],
    }
    assert {item["questionId"] for item in answers} == {question["questionId"]}
    assert artifact["workflowIrRef"] == {
        "workflowId": workflow_ir["workflowId"],
        "revision": workflow_ir["revision"],
    }


def test_fixture_encodes_exact_gmail_to_sheets_contract():
    draft = load_json("expected-process-draft.json")
    question = load_json("expected-clarification.json")
    answers = load_json("confirmed-answers.json")
    workflow_ir = load_json("expected-workflow-ir.json")
    artifact = load_json("expected-n8n-artifact.json")
    expected_filter = (
        'from:reports@example.com subject:"Daily Orders" has:attachment filename:csv'
    )
    assert draft["draftId"] == "draft_gmail_sheets_001"
    assert draft["revision"] == 1
    assert len(draft["unknowns"]) == 1
    assert draft["unknowns"][0]["key"] == "gmail_trigger_filter"
    assert draft["unknowns"][0]["blocking"] is True
    assert question["questionId"] == "q_gmail_trigger_filter_001"
    assert answers[0]["schemaVersion"] == "1.0.0"
    assert answers[0]["value"] == expected_filter
    assert workflow_ir["workflowId"] == "wf_gmail_sheets_001"
    assert workflow_ir["revision"] == 1
    assert workflow_ir["trigger"]["config"]["filter"] == expected_filter
    assert workflow_ir["trigger"]["connectionRef"] == "conn_gmail_test"
    assert artifact["compilation"]["compilerVersion"] == "0.1.0"
    assert artifact["compilation"]["catalogVersion"] == "0.1.0"
    assert artifact["target"]["compatibilityProfile"] == "mvp-gmail-sheets-v1"


def test_golden_business_semantics_are_pinned():
    draft = load_json("expected-process-draft.json")
    workflow_ir = load_json("expected-workflow-ir.json")
    artifact = load_json("expected-n8n-artifact.json")
    steps = {step["capability"]: step for step in workflow_ir["steps"]}

    assert {
        "draft": {
            "attachment": draft["observedEntities"][0],
            "target": draft["observedEntities"][1],
            "duplicate": draft["assumptions"][0],
            "approval": draft["assumptions"][1],
            "error": draft["assumptions"][2],
            "connections": draft["assumptions"][3],
        },
        "workflow": {
            "attachmentName": steps["gmail.get_attachment"]["config"]["fileName"],
            "columns": steps["table.parse"]["config"]["columns"],
            "duplicate": steps["table.remove_duplicates"]["config"],
            "approval": steps["approval.request"]["config"],
            "target": steps["google_sheets.append_rows"]["config"],
            "errorPolicy": workflow_ir["errorPolicy"],
            "sheetsConnection": steps["google_sheets.append_rows"]["connectionRef"],
        },
        "artifactSlotRefs": {
            slot["slot"]: slot["connectionRef"] for slot in artifact["connectionSlots"]
        },
    } == {
        "draft": {
            "attachment": {
                "attachmentName": "daily-orders.csv",
                "columns": ["order_id", "customer_name", "amount"],
            },
            "target": {"spreadsheetRef": "sheet_daily_orders", "sheetName": "Orders"},
            "duplicate": {
                "duplicateKey": "order_id",
                "duplicateBehavior": (
                    "Skip duplicate rows within the file and rows already present in the Sheet"
                ),
            },
            "approval": {"approval": "Required after preview and before append"},
            "error": {
                "errorBehavior": "Stop and notify workflow owner through TeachOnce runtime state"
            },
            "connections": {
                "gmailConnectionRef": "conn_gmail_test",
                "sheetsConnectionRef": "conn_sheets_test",
            },
        },
        "workflow": {
            "attachmentName": "daily-orders.csv",
            "columns": ["order_id", "customer_name", "amount"],
            "duplicate": {
                "key": "order_id",
                "behavior": (
                    "Skip duplicate rows within the file and rows already present in the Sheet"
                ),
                "spreadsheetRef": "sheet_daily_orders",
                "sheetName": "Orders",
            },
            "approval": {"timing": "after_preview_before_append", "required": True},
            "target": {"spreadsheetRef": "sheet_daily_orders", "sheetName": "Orders"},
            "errorPolicy": {
                "default": "stop_and_notify_owner_via_teachonce_runtime_state"
            },
            "sheetsConnection": "conn_sheets_test",
        },
        "artifactSlotRefs": {
            "gmail_source": "conn_gmail_test",
            "sheets_target": "conn_sheets_test",
        },
    }


def test_artifact_bindings_match_slots_and_workflow_connections():
    workflow_ir = load_json("expected-workflow-ir.json")
    artifact = load_json("expected-n8n-artifact.json")
    slots = {slot["slot"]: slot["connectionRef"] for slot in artifact["connectionSlots"]}
    append = next(
        step
        for step in workflow_ir["steps"]
        if step["capability"] == "google_sheets.append_rows"
    )

    assert artifact["validation"]["bindingsRequired"] == list(slots)
    assert slots == {
        "gmail_source": workflow_ir["trigger"]["connectionRef"],
        "sheets_target": append["connectionRef"],
    }


def test_ir_uses_every_catalog_capability_and_gates_append_with_approval():
    catalog = load_catalog()
    workflow_ir = load_json("expected-workflow-ir.json")
    expected = {item["id"] for item in catalog["capabilities"]}
    used = {workflow_ir["trigger"]["capability"]}
    used.update(step["capability"] for step in workflow_ir["steps"])
    assert used == expected

    steps = {step["stepId"]: step for step in workflow_ir["steps"]}
    append = next(
        step for step in steps.values() if step["capability"] == "google_sheets.append_rows"
    )
    pending = list(append["dependsOn"])
    ancestors = set()
    while pending:
        step_id = pending.pop()
        if step_id not in ancestors:
            ancestors.add(step_id)
            pending.extend(steps[step_id]["dependsOn"])
    assert any(steps[step_id]["capability"] == "approval.request" for step_id in ancestors)


def test_unbound_profile_keeps_artifact_non_importable_and_secret_free():
    catalog = load_catalog()
    artifact = load_json("expected-n8n-artifact.json")
    profile = catalog["compatibilityProfiles"][artifact["target"]["compatibilityProfile"]]
    assert profile["status"] == "requires_runtime_version_binding"
    assert artifact["workflow"] == {
        "name": "Import daily orders",
        "nodes": [],
        "connections": {},
        "settings": {},
    }
    assert not any([
        artifact["validation"]["schemaValid"],
        artifact["validation"]["graphValid"],
        artifact["validation"]["capabilitiesValid"],
    ])
    assert artifact["validation"]["bindingsRequired"] == ["gmail_source", "sheets_target"]
    assert artifact["validation"]["warnings"] == ["COMPATIBILITY_PROFILE_NOT_BOUND"]
    serialized = json.dumps(artifact).lower()
    assert all(
        secret_key not in serialized
        for secret_key in ["accesstoken", "refreshtoken", "clientsecret", "password"]
    )
