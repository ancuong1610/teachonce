import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from teachonce_ai.backend_packet import adapt_backend_packet
from teachonce_ai.build import BuildService
from teachonce_ai.contracts.build_result import BuildContext
from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.contracts.workflow_ir_v2 import ConfirmedWorkflowIR
from teachonce_ai.minimal_checker import check_workflow
from teachonce_ai.plan import PlanModelError, PlanService
from teachonce_ai.ports import (
    CapabilityCatalogSnapshot,
    NodeValidationResult,
    PlanningPolicySnapshot,
    WorkflowValidationResult,
)
from teachonce_ai.review_profile import create_review_profile
from teachonce_ai.runtime import _IMPORT_PROFILE, RuntimeImportResult

FIXTURES = Path(__file__).parents[1] / "fixtures/backend"

PLAN_RESPONSE = {
    "goal": "Append matching Gmail CSV attachments to the vendor import sheet.",
    "summary": "Read one CSV attachment, approve it, then append its rows.",
    "businessPhases": [{
        "businessPhaseId": "phase_import",
        "sequence": 1,
        "name": "Import vendor CSV",
        "stepIds": ["step_trigger", "step_attachment", "step_approval", "step_append"],
        "provenance": [{
            "kind": "observed",
            "evidenceActionIds": ["action_gmail_received", "action_sheets_append"],
        }],
    }],
    "steps": [
        {
            "stepId": "step_trigger",
            "sequence": 1,
            "name": "Receive matching Gmail message",
            "description": "Receive a vendor message with one CSV attachment.",
            "kind": "trigger",
            "capability": "gmail.email_received",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": "conn_gmail_review",
            "config": [{
                "fieldPath": "filterIntent",
                "value": "from:vendor@example.test subjectIncludes:Daily import hasAttachment:true",
                "required": True,
                "provenance": [{
                    "kind": "observed",
                    "evidenceActionIds": ["action_gmail_received"],
                }],
            }],
            "inputMapping": [],
            "provenance": [{
                "kind": "observed",
                "evidenceActionIds": ["action_gmail_received"],
            }],
        },
        {
            "stepId": "step_attachment",
            "sequence": 2,
            "name": "Read CSV attachment",
            "description": "Read the single CSV attachment from the Gmail message.",
            "kind": "read",
            "capability": "gmail.get_attachment",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_trigger"}],
            "connectionRef": "conn_gmail_review",
            "config": [
                {
                    "fieldPath": "mimeType",
                    "value": "text/csv",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_received"],
                    }],
                },
                {
                    "fieldPath": "maxAttachments",
                    "value": 1,
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_received"],
                    }],
                },
            ],
            "inputMapping": [],
            "provenance": [{
                "kind": "observed",
                "evidenceActionIds": ["action_gmail_received"],
            }],
        },
        {
            "stepId": "step_approval",
            "sequence": 3,
            "name": "Approve imported rows",
            "description": "Require approval before writing rows.",
            "kind": "control",
            "capability": "n8n.noOp",
            "capabilityVersion": "1",
            "outcomes": ["approved", "rejected"],
            "dependsOn": [{"stepId": "step_attachment"}],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{
                "kind": "policy",
                "policyRefs": ["policy_manual_review_failures"],
            }],
        },
        {
            "stepId": "step_append",
            "sequence": 4,
            "name": "Append rows to Google Sheets",
            "description": "Append approved CSV rows to the logical sheet destination.",
            "kind": "write",
            "capability": "google_sheets.append_rows",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_approval", "requiredOutcome": "approved"}],
            "connectionRef": "conn_google_sheets_review",
            "config": [
                {
                    "fieldPath": "resourceRef",
                    "value": "sheets:vendor-import",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_sheets_append"],
                    }],
                },
                {
                    "fieldPath": "tabName",
                    "value": "Imports",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_sheets_append"],
                    }],
                },
                {
                    "fieldPath": "idempotencyKey",
                    "value": "gmailMessageId",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_sheets_append"],
                    }],
                },
                {
                    "fieldPath": "columnMapping",
                    "value": {
                        "vendor_name": "Vendor",
                        "invoice_date": "Invoice Date",
                        "amount": "Amount",
                    },
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_sheets_append"],
                    }],
                },
            ],
            "inputMapping": [{
                "targetInput": "rows",
                "sourceExpression": "steps.step_attachment.rows",
                "provenance": [{
                    "kind": "observed",
                    "evidenceRefIds": ["evt_gmail_csv"],
                }],
            }],
            "provenance": [{
                "kind": "observed",
                "evidenceActionIds": ["action_sheets_append"],
            }],
        },
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "readiness": {"status": "confirmable", "issues": []},
    "errorPolicy": {"mode": "manual", "notifyOwner": True, "maxAttempts": 0},
}

BUILD_RESPONSE = {
    "schemaVersion": "2.0.0",
    "workflow": {
        "name": "Gmail CSV to Google Sheets review",
        "nodes": [
            {
                "id": "gmail_trigger",
                "name": "Gmail Trigger",
                "type": "n8n-nodes-base.gmailTrigger",
                "typeVersion": 1.4,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "gmail_attachment",
                "name": "Read Gmail Attachment",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "position": [240, 0],
                "parameters": {},
            },
            {
                "id": "approval",
                "name": "Approval Required",
                "type": "n8n-nodes-base.noOp",
                "typeVersion": 1,
                "position": [480, 0],
                "parameters": {},
            },
            {
                "id": "sheets_append",
                "name": "Append to Google Sheets",
                "type": "n8n-nodes-base.googleSheets",
                "typeVersion": 4.7,
                "position": [720, 0],
                "parameters": {},
            },
        ],
        "active": False,
        "pinData": {},
        "settings": {},
        "nodeGroups": [],
        "connections": {
            "Gmail Trigger": {
                "main": [[{"node": "Read Gmail Attachment", "type": "main", "index": 0}]]
            },
            "Read Gmail Attachment": {
                "main": [[{"node": "Approval Required", "type": "main", "index": 0}]]
            },
            "Approval Required": {
                "main": [[{"node": "Append to Google Sheets", "type": "main", "index": 0}]]
            },
        },
    },
    "connectionSlots": [
        {
            "slot": "gmail_source",
            "connectionRef": "conn_gmail_review",
            "requiredCredentialType": "gmailOAuth2",
        },
        {
            "slot": "sheets_target",
            "connectionRef": "conn_google_sheets_review",
            "requiredCredentialType": "googleSheetsOAuth2Api",
        },
    ],
    "report": {
        "totalIrSteps": 4,
        "implementedSteps": 4,
        "incompleteSteps": 0,
        "unsupportedSteps": 0,
        "steps": [
            {
                "irStepId": "step_trigger",
                "status": "implemented",
                "nodeIds": ["gmail_trigger"],
            },
            {
                "irStepId": "step_attachment",
                "status": "implemented",
                "nodeIds": ["gmail_attachment"],
            },
            {
                "irStepId": "step_approval",
                "status": "implemented",
                "nodeIds": ["approval"],
            },
            {
                "irStepId": "step_append",
                "status": "implemented",
                "nodeIds": ["sheets_append"],
            },
        ],
    },
    "diagnostics": [],
}


class DeterministicModel:
    model_id = "gmail-to-sheets-fixture-model"

    def __init__(self):
        self.calls = []

    def generate(self, request, *, max_output_tokens):
        self.calls.append(request)
        response = PLAN_RESPONSE if "packet" in request else BUILD_RESPONSE
        return json.loads(json.dumps(response))


class EmptyRetrieval:
    def search(self, query, *, corpus_version, limit):
        return []


class ReviewMcp:
    metadata_version = "gmail-to-sheets-test-mcp"
    catalog = NodeCatalog(
        runtimeVersion="2.38.7", catalogHash="a" * 64, nodeCount=5
    )

    def __init__(self):
        versions = {
            "n8n-nodes-base.gmailTrigger": [1.4],
            "n8n-nodes-base.gmail": [2.2],
            "n8n-nodes-base.googleSheets": [4.7],
            "n8n-nodes-base.manualTrigger": [1],
            "n8n-nodes-base.noOp": [1],
        }
        self.definitions = {
            node_type: NodeDefinition(
                nodeType=node_type,
                versions=node_versions,
                displayName=node_type.rsplit(".", 1)[-1],
                group=["trigger" if node_type.endswith("Trigger") else "transform"],
                properties=[],
            )
            for node_type, node_versions in versions.items()
        }

    def search_nodes(self, query):
        return []

    def get_node_definition(self, node_type):
        return self.definitions[node_type]

    def validate_node(self, node_json):
        return NodeValidationResult(valid=True, errors=[], warnings=[], summary="valid")

    def validate_workflow(self, workflow_json):
        return WorkflowValidationResult(
            valid=True,
            errors=[],
            warnings=[],
            nodeCount=4,
            triggerCount=1,
            summary="valid",
        )


class RecordingRuntime:
    def __init__(self):
        self.calls = []

    def import_inactive(self, workflow, profile):
        self.calls.append((workflow, profile))
        return RuntimeImportResult(imported=True, diagnostics=[])


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def gmail_to_sheets_dependencies():
    from teachonce_ai.local_pipeline import LocalPipelineDependencies

    return LocalPipelineDependencies(
        model=DeterministicModel(),
        retrieval=EmptyRetrieval(),
        catalog=CapabilityCatalogSnapshot.model_validate(
            load_fixture("gmail-to-sheets-review-catalog.json")
        ),
        policy=PlanningPolicySnapshot.model_validate(
            load_fixture("gmail-to-sheets-review-policy.json")
        ),
        profile=_IMPORT_PROFILE,
        runtime=RecordingRuntime(),
        corpus_version="gmail-to-sheets-review-1",
        mcp=ReviewMcp(),
    )


def test_reference_packet_has_no_secrets_or_runtime_resource_ids():
    packet = adapt_backend_packet(load_fixture("gmail-to-sheets-e2e-interaction-packet.json"))

    assert [action.action_id for action in packet.actions] == [
        "action_gmail_received",
        "action_sheets_append",
    ]
    assert "spreadsheetId" not in json.dumps(packet.model_dump(mode="json"), sort_keys=True)


def test_default_profile_still_rejects_reference_workflow():
    diagnostics = check_workflow(BUILD_RESPONSE["workflow"], _IMPORT_PROFILE)

    assert {
        diagnostic.code
        for diagnostic in diagnostics
        if diagnostic.severity == "error"
    } == {"NODE_TYPE_PROHIBITED"}


def test_reference_packet_reaches_inactive_review_import(tmp_path):
    from teachonce_ai.local_pipeline import run_local_pipeline

    dependencies = gmail_to_sheets_dependencies()
    result = run_local_pipeline(
        FIXTURES / "gmail-to-sheets-e2e-interaction-packet.json",
        mode="auto-confirm",
        import_inactive=True,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )

    assert result.stage == "imported"
    assert len(dependencies.model.calls) == 2
    assert "packet" in dependencies.model.calls[0]
    assert "ir" in dependencies.model.calls[1]
    assert "nodeDefinitions" in dependencies.model.calls[1]
    assert len(dependencies.runtime.calls) == 1
    workflow, profile = dependencies.runtime.calls[0]
    assert workflow.active is False
    assert profile.artifact_mode == "review"
    assert {node["type"] for node in workflow.nodes} == {
        "n8n-nodes-base.gmailTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.noOp",
        "n8n-nodes-base.googleSheets",
    }
    assert all("credentials" not in node for node in workflow.nodes)
    assert {slot.slot for slot in result.build.connection_slots} == {
        "gmail_source",
        "sheets_target",
    }
    assert result.build.executable is False


@pytest.mark.parametrize("evidence_ref_only", [False, True])
def test_plan_rejects_generic_capability_for_observed_gmail_action(evidence_ref_only):
    response = deepcopy(PLAN_RESPONSE)
    response["steps"][0].update({"capability": "n8n.noOp", "capabilityVersion": "1"})
    if evidence_ref_only:
        response["steps"][0]["provenance"] = [{
            "kind": "observed",
            "evidenceRefIds": ["evt_gmail_message"],
        }]

    class FixedModel:
        model_id = "fixed"

        def __init__(self):
            self.requests = []

        def generate(self, request, *, max_output_tokens):
            self.requests.append(request)
            return response

    packet = adapt_backend_packet(load_fixture("gmail-to-sheets-e2e-interaction-packet.json"))
    model = FixedModel()
    with pytest.raises(PlanModelError):
        PlanService(model=model, retrieval=EmptyRetrieval()).plan(
            packet,
            draft_id="draft_wrong",
            approved_action_ids=[action.action_id for action in packet.actions],
            approved_evidence_refs=[
                reference for action in packet.actions for reference in action.evidence_refs
            ],
            catalog=CapabilityCatalogSnapshot.model_validate(
                load_fixture("gmail-to-sheets-review-catalog.json")
            ),
            policy=PlanningPolicySnapshot.model_validate(
                load_fixture("gmail-to-sheets-review-policy.json")
            ),
            corpus_version="test",
        )

    assert model.requests[1]["validationDiagnostics"][0]["message"] == (
        "capability does not match observed application"
    )


def test_non_gmail_binding_requires_no_source_mapping_change():
    catalog = CapabilityCatalogSnapshot.model_validate(
        load_fixture("chat-to-transform-review-catalog.json")
    )

    class ChatMcp(ReviewMcp):
        catalog = NodeCatalog(
            runtimeVersion="2.38.7", catalogHash="b" * 64, nodeCount=1
        )

        def __init__(self):
            self.definitions = {
                "n8n-nodes-base.exampleTrigger": NodeDefinition(
                    nodeType="n8n-nodes-base.exampleTrigger",
                    versions=[1],
                    displayName="Example Trigger",
                    group=["trigger"],
                    properties=[],
                )
            }

    ir = ConfirmedWorkflowIR.model_validate({
        "irVersion": "2.0.0",
        "workflowId": "wf_chat",
        "revision": 1,
        "status": "confirmed",
        "goal": "Receive chat messages",
        "summary": "Receive one chat message.",
        "businessPhases": [{
            "businessPhaseId": "phase_chat",
            "sequence": 1,
            "name": "Receive chat",
            "stepIds": ["step_chat"],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["action_chat"]}],
        }],
        "steps": [{
            "stepId": "step_chat",
            "sequence": 1,
            "name": "Receive message",
            "description": "Receive one chat message.",
            "kind": "trigger",
            "capability": "chat.message_received",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["action_chat"]}],
        }],
        "assumptions": [],
        "alternatives": [],
        "unsupportedOperations": [],
        "risks": [],
        "errorPolicy": {"mode": "stop", "notifyOwner": True, "maxAttempts": 0},
        "source": {
            "sourcePacketId": "pkt_chat",
            "sourcePacketHash": "a" * 64,
            "draftId": "draft_chat",
            "draftRevision": 1,
            "draftContentHash": "b" * 64,
            "confirmationId": "confirm_chat",
            "catalogVersion": catalog.catalog_version,
            "policyVersion": "policy-1"
        }
    })
    response = {
        "schemaVersion": "2.0.0",
        "workflow": {
            "name": "Chat review",
            "nodes": [{
                "id": "chat_trigger",
                "name": "Chat Trigger",
                "type": "n8n-nodes-base.exampleTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            }],
            "active": False,
            "pinData": {},
            "settings": {},
            "nodeGroups": [],
            "connections": {},
        },
        "connectionSlots": [],
        "report": {
            "totalIrSteps": 1,
            "implementedSteps": 1,
            "incompleteSteps": 0,
            "unsupportedSteps": 0,
            "steps": [{
                "irStepId": "step_chat",
                "status": "implemented",
                "nodeIds": ["chat_trigger"],
            }],
        },
        "diagnostics": [],
    }
    mcp = ChatMcp()
    profile = create_review_profile(catalog, mcp)
    class FixedBuildModel:
        model_id = "chat-fixture"

        def generate(self, request, *, max_output_tokens):
            return response

    result = BuildService(FixedBuildModel(), "safe", mcp).build(
        ir,
        profile,
        BuildContext(corpusVersion="test"),
        build_id="build_chat",
        capability_catalog=catalog,
    )

    assert result.importable
    assert result.workflow.nodes[0]["type"] == "n8n-nodes-base.exampleTrigger"

    drifted_catalog = catalog.model_copy(update={"catalog_version": "replacement-catalog"})
    drifted = BuildService(FixedBuildModel(), "safe", mcp).build(
        ir,
        profile,
        BuildContext(corpusVersion="test"),
        build_id="build_chat_drifted",
        capability_catalog=drifted_catalog,
    )
    assert drifted.diagnostics[0].code == "CAPABILITY_CATALOG_VERSION_DRIFT"


def test_build_rejects_node_that_does_not_match_catalog_binding(tmp_path):
    class WrongBuildModel(DeterministicModel):
        def generate(self, request, *, max_output_tokens):
            self.calls.append(request)
            if "packet" in request:
                return deepcopy(PLAN_RESPONSE)
            response = deepcopy(BUILD_RESPONSE)
            response["workflow"]["nodes"][0]["type"] = "n8n-nodes-base.noOp"
            return response

    dependencies = replace(gmail_to_sheets_dependencies(), model=WrongBuildModel())

    from teachonce_ai.local_pipeline import run_local_pipeline

    result = run_local_pipeline(
        FIXTURES / "gmail-to-sheets-e2e-interaction-packet.json",
        mode="auto-confirm",
        import_inactive=True,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )

    assert result.stage == "build_failed"
    assert result.build.diagnostics[0].code == "BUILD_CAPABILITY_BINDING_MISMATCH"
    assert not dependencies.runtime.calls
