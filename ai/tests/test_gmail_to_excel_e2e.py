import json
from copy import deepcopy

import pytest
from test_gmail_to_sheets_e2e import (
    FIXTURES,
    EmptyRetrieval,
    RecordingRuntime,
    load_fixture,
)

from teachonce_ai.adapters.n8n_parameter_validation import validate_parameters
from teachonce_ai.backend_packet import adapt_backend_packet
from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.contracts.workflow_draft import (
    WorkflowConfirmation,
    WorkflowDraft,
    workflow_draft_hash,
)
from teachonce_ai.local_pipeline import (
    LocalPipelineDependencies,
    _build_finalization,
    load_local_dependencies,
    run_local_pipeline,
)
from teachonce_ai.minimal_checker import check_workflow
from teachonce_ai.plan import PlanModelError, finalize_workflow
from teachonce_ai.ports import (
    CapabilityCatalogSnapshot,
    NodeValidationResult,
    PlanningPolicySnapshot,
    WorkflowValidationResult,
)
from teachonce_ai.runtime import _IMPORT_PROFILE

PLAN_RESPONSE = {
    "goal": "Log new Gmail invoice emails to Excel online and notify the user by email.",
    "summary": "Map invoice email fields, append one row to Excel online, then send an email.",
    "businessPhases": [{
        "businessPhaseId": "phase_invoice_log",
        "sequence": 1,
        "name": "Log invoice email and notify user",
        "stepIds": ["step_trigger", "step_map", "step_excel_append", "step_notify"],
        "provenance": [{
            "kind": "observed",
            "evidenceActionIds": [
                "action_gmail_received",
                "action_excel_append",
                "action_gmail_notify",
            ],
        }],
    }],
    "steps": [
        {
            "stepId": "step_trigger",
            "sequence": 1,
            "name": "Receive matching Gmail invoice email",
            "description": "Receive a Gmail message matching the invoice filter.",
            "kind": "trigger",
            "capability": "gmail.email_received",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": "conn_gmail_review",
            "config": [{
                "fieldPath": "filterIntent",
                "value": "from:billing@example.test subjectIncludes:Invoice",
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
            "stepId": "step_map",
            "sequence": 2,
            "name": "Map invoice email fields",
            "description": "Map From, Subject, Received, and Message link fields into a row.",
            "kind": "transform",
            "capability": "n8n.map_fields",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_trigger"}],
            "connectionRef": None,
            "config": [{
                "fieldPath": "columnMapping",
                "value": {
                    "from": "From",
                    "subject": "Subject",
                    "received": "Received",
                    "message_link": "Message link",
                },
                "required": True,
                "provenance": [{
                    "kind": "observed",
                    "evidenceActionIds": ["action_excel_append"],
                }],
            }],
            "inputMapping": [{
                "targetInput": "message",
                "sourceStepId": "step_trigger",
                "sourceOutput": "message",
                "provenance": [{
                    "kind": "observed",
                    "evidenceRefIds": ["evt_gmail_message"],
                }],
            }],
            "provenance": [
                {"kind": "inferred"},
                {"kind": "policy", "policyRefs": ["policy_technical_capability_review"]},
            ],
        },
        {
            "stepId": "step_excel_append",
            "sequence": 3,
            "name": "Append row to Excel online worksheet",
            "description": "Append one invoice row to the Excel online worksheet.",
            "kind": "write",
            "capability": "microsoft_excel.append_rows",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_map"}],
            "connectionRef": "conn_excel_review",
            "config": [
                {
                    "fieldPath": "resourceRef",
                    "value": "excel:invoice-log",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_excel_append"],
                    }],
                },
                {
                    "fieldPath": "tabName",
                    "value": "Invoices",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_excel_append"],
                    }],
                },
                {
                    "fieldPath": "idempotencyKey",
                    "value": "gmailMessageId",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_excel_append"],
                    }],
                },
            ],
            "inputMapping": [{
                "targetInput": "rows",
                "sourceStepId": "step_map",
                "sourceOutput": "rows",
                "provenance": [{
                    "kind": "observed",
                    "evidenceRefIds": ["evt_excel_append"],
                }],
            }],
            "provenance": [{
                "kind": "observed",
                "evidenceActionIds": ["action_excel_append"],
            }],
        },
        {
            "stepId": "step_notify",
            "sequence": 4,
            "name": "Notify user by Gmail",
            "description": "Send a notification email after appending the invoice row.",
            "kind": "write",
            "capability": "gmail.send_message",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_excel_append"}],
            "connectionRef": "conn_gmail_send_review",
            "config": [
                {
                    "fieldPath": "sendTo",
                    "value": "owner@example.com",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_notify"],
                    }],
                },
                {
                    "fieldPath": "subject",
                    "value": "New invoice email logged",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_notify"],
                    }],
                },
                {
                    "fieldPath": "message",
                    "value": "A new invoice email was logged to Excel online.",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_notify"],
                    }],
                },
            ],
            "inputMapping": [{
                "targetInput": "appended",
                "sourceStepId": "step_excel_append",
                "sourceOutput": "appended",
                "provenance": [{
                    "kind": "observed",
                    "evidenceRefIds": ["evt_gmail_notify"],
                }],
            }],
            "provenance": [{
                "kind": "observed",
                "evidenceActionIds": ["action_gmail_notify"],
            }],
        },
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "readiness": {"status": "needs_review", "issues": [{
        "issueId": "TECHNICAL_CAPABILITY_REVIEW",
        "severity": "blocking",
        "message": "Field mapping is inferred and write steps require user confirmation.",
    }]},
    "errorPolicy": {"mode": "manual", "notifyOwner": True, "maxAttempts": 0},
}

BUILD_RESPONSE = {
    "schemaVersion": "2.0.0",
    "workflow": {
        "name": "Gmail invoice emails to Excel online review",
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
                "id": "map_fields",
                "name": "Map Invoice Fields",
                "type": "n8n-nodes-base.set",
                "typeVersion": 3.4,
                "position": [240, 0],
                "parameters": {},
            },
            {
                "id": "excel_append",
                "name": "Append to Excel Online",
                "type": "n8n-nodes-base.microsoftExcel",
                "typeVersion": 2.2,
                "position": [480, 0],
                "parameters": {},
            },
            {
                "id": "gmail_notify",
                "name": "Send Notification Email",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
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
                "main": [[{"node": "Map Invoice Fields", "type": "main", "index": 0}]]
            },
            "Map Invoice Fields": {
                "main": [[{"node": "Append to Excel Online", "type": "main", "index": 0}]]
            },
            "Append to Excel Online": {
                "main": [[{"node": "Send Notification Email", "type": "main", "index": 0}]]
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
            "slot": "excel_target",
            "connectionRef": "conn_excel_review",
            "requiredCredentialType": "microsoftExcelOAuth2Api",
        },
        {
            "slot": "gmail_notify",
            "connectionRef": "conn_gmail_send_review",
            "requiredCredentialType": "gmailOAuth2",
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
                "irStepId": "step_map",
                "status": "implemented",
                "nodeIds": ["map_fields"],
            },
            {
                "irStepId": "step_excel_append",
                "status": "implemented",
                "nodeIds": ["excel_append"],
            },
            {
                "irStepId": "step_notify",
                "status": "implemented",
                "nodeIds": ["gmail_notify"],
            },
        ],
    },
    "diagnostics": [],
}


class DeterministicExcelModel:
    model_id = "gmail-to-excel-fixture-model"

    def __init__(self, plan_response=PLAN_RESPONSE):
        self.calls = []
        self.plan_response = plan_response

    def generate(self, request, *, max_output_tokens):
        self.calls.append(request)
        if "packet" in request:
            return json.loads(json.dumps(self.plan_response))
        raise ValueError("Use compile_review_workflow to bind real parameters")


class ExcelReviewMcp:
    metadata_version = "gmail-to-excel-test-mcp"
    catalog = NodeCatalog(
        runtimeVersion="2.38.7", catalogHash="c" * 64, nodeCount=4
    )

    def __init__(self):
        excel_properties = [
            {
                "name": "resource",
                "type": "options",
                "default": "workbook",
                "required": True,
                "options": [{"value": "workbook"}, {"value": "worksheet"}],
            },
            {
                "name": "operation",
                "type": "options",
                "default": "append",
                "required": True,
                "displayOptions": {"show": {"resource": ["worksheet"]}},
                "options": [{"value": "append"}, {"value": "readRows"}],
            },
            {
                "name": "workbook",
                "type": "resourceLocator",
                "required": True,
                "displayOptions": {"show": {"resource": ["worksheet"]}},
            },
            {
                "name": "worksheet",
                "type": "resourceLocator",
                "required": True,
                "displayOptions": {"show": {"resource": ["worksheet"]}},
            },
            {
                "name": "dataMode",
                "type": "options",
                "default": "autoMap",
                "displayOptions": {
                    "show": {"resource": ["worksheet"], "operation": ["append"]}
                },
                "options": [{"value": "autoMap"}, {"value": "defineBelow"}],
            },
        ]
        gmail_properties = [
            {
                "name": "resource",
                "type": "options",
                "default": "message",
                "required": True,
                "options": [{"value": "message"}, {"value": "draft"}],
            },
            {
                "name": "operation",
                "type": "options",
                "default": "send",
                "required": True,
                "displayOptions": {"show": {"resource": ["message"]}},
                "options": [{"value": "send"}, {"value": "get"}],
            },
            {
                "name": "sendTo",
                "type": "string",
                "default": "",
                "required": True,
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["send"]}
                },
            },
            {
                "name": "subject",
                "type": "string",
                "default": "",
                "required": True,
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["send"]}
                },
            },
            {
                "name": "message",
                "type": "string",
                "default": "",
                "required": True,
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["send"]}
                },
            },
        ]
        versions = {
            "n8n-nodes-base.gmailTrigger": ([1.4], []),
            "n8n-nodes-base.set": ([3.4], []),
            "n8n-nodes-base.microsoftExcel": ([2.2], excel_properties),
            "n8n-nodes-base.gmail": ([2.2], gmail_properties),
        }
        self.definitions = {
            node_type: NodeDefinition(
                nodeType=node_type,
                versions=node_versions,
                displayName=node_type.rsplit(".", 1)[-1],
                group=["trigger" if node_type.endswith("Trigger") else "transform"],
                properties=properties,
                versionProperties={str(node_versions[0]): properties} if properties else {},
            )
            for node_type, (node_versions, properties) in versions.items()
        }

    def search_nodes(self, query):
        return []

    def get_node_definition(self, node_type):
        return self.definitions[node_type]

    def validate_node(self, node_json):
        node = json.loads(node_json)
        definition = self.definitions[node["type"]]
        version = node["typeVersion"]
        properties = definition.version_properties.get(str(version), definition.properties)
        errors = validate_parameters(properties, node.get("parameters", {}), version)
        return NodeValidationResult(
            valid=not errors,
            errors=errors,
            warnings=[],
            summary="valid" if not errors else "invalid",
        )

    def validate_workflow(self, workflow_json):
        return WorkflowValidationResult(
            valid=True,
            errors=[],
            warnings=[],
            nodeCount=4,
            triggerCount=1,
            summary="valid",
        )


def gmail_to_excel_dependencies(
    *,
    plan_response=PLAN_RESPONSE,
    policy_name="gmail-to-excel-review-policy.json",
):
    return LocalPipelineDependencies(
        model=DeterministicExcelModel(plan_response=plan_response),
        retrieval=EmptyRetrieval(),
        catalog=CapabilityCatalogSnapshot.model_validate(
            load_fixture("gmail-to-excel-review-catalog.json")
        ),
        policy=PlanningPolicySnapshot.model_validate(load_fixture(policy_name)),
        profile=_IMPORT_PROFILE,
        runtime=RecordingRuntime(),
        corpus_version="gmail-to-excel-review-1",
        mcp=ExcelReviewMcp(),
    )


def test_excel_reference_packet_has_no_secrets_or_runtime_resource_ids():
    packet = adapt_backend_packet(load_fixture("gmail-to-excel-e2e-interaction-packet.json"))

    assert [action.action_id for action in packet.actions] == [
        "action_gmail_received",
        "action_excel_append",
        "action_gmail_notify",
    ]
    serialized = json.dumps(packet.model_dump(mode="json"), sort_keys=True)
    assert "workbookId" not in serialized
    assert "spreadsheetId" not in serialized


def test_excel_review_task_loads_expected_catalog_and_policy():
    dependencies = load_local_dependencies(
        model_fixture=True, review_only=True, review_task="gmail-to-excel"
    )

    assert dependencies.catalog.catalog_version == "gmail-to-excel-review-catalog-1"
    assert dependencies.policy.policy_version == "gmail-to-excel-review-policy-1"
    by_id = {cap.capability_id: cap for cap in dependencies.catalog.capabilities}
    assert by_id["microsoft_excel.append_rows"].risk == "write"
    assert by_id["gmail.send_message"].risk == "write"


def test_default_profile_still_rejects_excel_reference_workflow():
    diagnostics = check_workflow(BUILD_RESPONSE["workflow"], _IMPORT_PROFILE)

    assert {
        diagnostic.code
        for diagnostic in diagnostics
        if diagnostic.severity == "error"
    } == {"NODE_TYPE_PROHIBITED"}


def test_excel_write_steps_stop_at_draft_without_confirmation(tmp_path):
    dependencies = gmail_to_excel_dependencies()
    result = run_local_pipeline(
        FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
        mode="auto-confirm",
        import_inactive=True,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )

    assert result.stage == "draft"
    assert len(dependencies.model.calls) == 1
    assert dependencies.runtime.calls == []
    draft = WorkflowDraft.model_validate(
        json.loads(result.draft_path.read_text(encoding="utf-8"))
    )
    assert draft.readiness.status == "needs_review"
    assert "TECHNICAL_CAPABILITY_REVIEW" in {
        issue.issue_id for issue in draft.readiness.issues if issue.severity == "blocking"
    }
    assert {step.step_id for step in draft.steps if step.kind == "write"} == {
        "step_excel_append",
        "step_notify",
    }


def test_confirmable_write_steps_stop_at_draft_when_policy_requires_confirmation(tmp_path):
    confirmable_plan = deepcopy(PLAN_RESPONSE)
    confirmable_plan["readiness"] = {"status": "confirmable", "issues": []}
    dependencies = gmail_to_excel_dependencies(plan_response=confirmable_plan)
    result = run_local_pipeline(
        FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
        mode="auto-confirm",
        import_inactive=True,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )

    assert result.stage == "draft"
    assert len(dependencies.model.calls) == 1
    assert dependencies.runtime.calls == []
    draft = WorkflowDraft.model_validate(
        json.loads(result.draft_path.read_text(encoding="utf-8"))
    )
    assert draft.readiness.status == "confirmable"
    assert draft.readiness.issues == []


def test_confirmable_write_risk_capability_stops_at_draft_even_if_step_kind_not_write(tmp_path):
    confirmable_plan = deepcopy(PLAN_RESPONSE)
    confirmable_plan["readiness"] = {"status": "confirmable", "issues": []}
    for step in confirmable_plan["steps"]:
        if step["kind"] == "write":
            step["kind"] = "transform"
    dependencies = gmail_to_excel_dependencies(plan_response=confirmable_plan)
    result = run_local_pipeline(
        FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
        mode="auto-confirm",
        import_inactive=True,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )

    assert result.stage == "draft"
    assert len(dependencies.model.calls) == 1
    assert dependencies.runtime.calls == []


def test_confirmable_write_steps_auto_confirm_without_write_confirmation_policy(tmp_path):
    confirmable_plan = deepcopy(PLAN_RESPONSE)
    confirmable_plan["readiness"] = {"status": "confirmable", "issues": []}
    dependencies = gmail_to_excel_dependencies(
        plan_response=confirmable_plan,
        policy_name="gmail-to-sheets-review-policy.json",
    )
    result = run_local_pipeline(
        FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
        mode="auto-confirm",
        import_inactive=True,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )

    assert result.stage == "imported"
    assert len(dependencies.runtime.calls) == 1


def test_excel_reference_packet_reaches_inactive_review_import(tmp_path):
    dependencies = gmail_to_excel_dependencies()
    draft_result = run_local_pipeline(
        FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
        mode="manual",
        import_inactive=False,
        review_only=True,
        output_dir=tmp_path,
        dependencies=dependencies,
    )
    draft = WorkflowDraft.model_validate(
        json.loads(draft_result.draft_path.read_text(encoding="utf-8"))
    )
    unaccepted_confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_excel_without_acceptance",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": [],
    })
    with pytest.raises((ValueError, PlanModelError)):
        finalize_workflow(draft, unaccepted_confirmation)

    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_gmail_excel_review",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    result = _build_finalization(
        finalize_workflow(draft, confirmation),
        dependencies=dependencies,
        import_inactive=True,
        review_only=True,
    )

    assert draft_result.stage == "draft"
    assert result.stage == "imported"
    assert len(dependencies.model.calls) == 2
    assert "packet" in dependencies.model.calls[0]
    assert "confirmedWorkflowIr" in dependencies.model.calls[1]
    assert len(dependencies.runtime.calls) == 1
    workflow, profile = dependencies.runtime.calls[0]
    assert workflow.active is False
    assert profile.artifact_mode == "review"
    assert {node["type"] for node in workflow.nodes} == {
        "n8n-nodes-base.gmailTrigger",
        "n8n-nodes-base.set",
        "n8n-nodes-base.microsoftExcel",
        "n8n-nodes-base.gmail",
    }
    assert all("credentials" not in node for node in workflow.nodes)
    nodes_by_type = {node["type"]: node for node in workflow.nodes}
    assert nodes_by_type["n8n-nodes-base.microsoftExcel"]["parameters"] == {
        "resource": "worksheet",
        "operation": "append",
        "dataMode": "autoMap",
        "worksheet": {"value": "Invoices"},
        "workbook": {"value": ""},
    }
    assert nodes_by_type["n8n-nodes-base.gmail"]["parameters"] == {
        "resource": "message",
        "operation": "send",
        "sendTo": "owner@example.com",
        "subject": "New invoice email logged",
        "message": "A new invoice email was logged to Excel online.",
    }
    assert [(slot.slot, slot.connection_ref) for slot in result.build.connection_slots] == [
        ("conn_excel_review", "conn_excel_review"),
    ]
    assert result.build.executable is False
