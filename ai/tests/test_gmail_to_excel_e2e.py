import json
from copy import deepcopy

import pytest
from test_gmail_to_sheets_e2e import (
    FIXTURES,
    EmptyRetrieval,
    RecordingRuntime,
    load_fixture,
)

from teachonce_ai.adapters.local_n8n_catalog import _connection_targets
from teachonce_ai.adapters.n8n_parameter_validation import expressions, validate_parameters
from teachonce_ai.backend_packet import adapt_backend_packet
from teachonce_ai.build import BuildService, compile_review_workflow
from teachonce_ai.contracts.build_result import BuildContext
from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.contracts.workflow_draft import (
    WorkflowConfirmation,
    WorkflowDraft,
    WorkflowEditRequest,
    workflow_draft_hash,
)
from teachonce_ai.local_pipeline import (
    LocalPipelineDependencies,
    _build_finalization,
    load_local_dependencies,
    run_local_pipeline,
)
from teachonce_ai.minimal_checker import check_workflow
from teachonce_ai.plan import PlanModelError, PlanService, finalize_workflow
from teachonce_ai.ports import (
    CapabilityCatalogSnapshot,
    ExpressionCheckResult,
    NodeValidationResult,
    PlanningPolicySnapshot,
    WorkflowValidationResult,
)
from teachonce_ai.review_profile import BindingResolutionError, resolve_n8n_bindings
from teachonce_ai.runtime import _IMPORT_PROFILE

PLAN_RESPONSE = {
    "goal": (
        "Search Gmail for invoice emails, log to Excel online, "
        "mark processed emails, and notify user."
    ),
    "summary": (
        "Start manually, search invoice emails, map fields, append one row to "
        "Excel online, mark processed emails, then send one notification email."
    ),
    "businessPhases": [{
        "businessPhaseId": "phase_invoice_log",
        "sequence": 1,
        "name": "Search, log invoice email, mark processed, and notify user",
        "stepIds": [
            "step_start",
            "step_search",
            "step_map",
            "step_excel_append",
            "step_mark_processed",
            "step_notify",
        ],
        "provenance": [{
            "kind": "observed",
            "evidenceActionIds": [
                "action_gmail_search",
                "action_excel_append",
                "action_gmail_notify",
            ],
        }],
    }],
    "steps": [
        {
            "stepId": "step_start",
            "sequence": 1,
            "name": "Start workflow manually",
            "description": "Start when the user presses run.",
            "kind": "trigger",
            "capability": "workflow.manual_start",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [
                {"kind": "policy", "policyRefs": ["policy_start_is_user_choice"]},
            ],
        },
        {
            "stepId": "step_search",
            "sequence": 2,
            "name": "Search Gmail for invoice emails",
            "description": "Search Gmail messages matching the invoice query.",
            "kind": "read",
            "capability": "gmail.search_messages",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_start"}],
            "connectionRef": "conn_gmail_review",
            "config": [
                {
                    "fieldPath": "query",
                    "value": "from:billing@example.test subject:Invoice",
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_search"],
                    }],
                },
                {
                    "fieldPath": "limit",
                    "value": 50,
                    "required": True,
                    "provenance": [{
                        "kind": "observed",
                        "evidenceActionIds": ["action_gmail_search"],
                    }],
                },
            ],
            "inputMapping": [{
                "targetInput": "trigger",
                "sourceStepId": "step_start",
                "sourceOutput": "trigger",
                "provenance": [
                    {"kind": "policy", "policyRefs": ["policy_start_is_user_choice"]},
                ],
            }],
            "provenance": [{
                "kind": "observed",
                "evidenceActionIds": ["action_gmail_search"],
            }],
        },
        {
            "stepId": "step_map",
            "sequence": 3,
            "name": "Map invoice email fields",
            "description": "Map From, Subject, and Received fields into a row.",
            "kind": "transform",
            "capability": "n8n.map_fields",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_search"}],
            "connectionRef": None,
            "config": [{
                "fieldPath": "columnMapping",
                "value": {
                    "From": "From",
                    "Subject": "Subject",
                    "internalDate": "Received",
                },
                "required": True,
                "provenance": [{
                    "kind": "observed",
                    "evidenceActionIds": ["action_excel_append"],
                }],
            }],
            "inputMapping": [{
                "targetInput": "messages",
                "sourceStepId": "step_search",
                "sourceOutput": "messages",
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
            "sequence": 4,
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
            "stepId": "step_mark_processed",
            "sequence": 5,
            "name": "Mark emails as processed",
            "description": "Add the processed label after Excel append succeeds.",
            "kind": "write",
            "capability": "gmail.mark_processed",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_excel_append"}],
            "connectionRef": "conn_gmail_review",
            "config": [],
            "inputMapping": [{
                "targetInput": "messages",
                "sourceStepId": "step_search",
                "sourceOutput": "messages",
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
            "stepId": "step_notify",
            "sequence": 6,
            "name": "Notify user by Gmail",
            "description": "Send a notification email after marking emails as processed.",
            "kind": "write",
            "capability": "gmail.send_message",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_mark_processed"}],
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
                "targetInput": "processed",
                "sourceStepId": "step_mark_processed",
                "sourceOutput": "processed",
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
        "message": (
            "Deduplication and field mapping are inferred and "
            "write steps require user confirmation."
        ),
    }]},
    "errorPolicy": {"mode": "manual", "notifyOwner": True, "maxAttempts": 0},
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
                "default": "define",
                "displayOptions": {
                    "show": {"resource": ["worksheet"], "operation": ["append"]}
                },
                "options": [
                    {"value": "autoMap"},
                    {"value": "define"},
                    {"value": "raw"},
                ],
            },
        ]
        gmail_properties = [
            {"name": "simple", "type": "boolean", "default": True},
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
                "options": [
                    {"value": "send"},
                    {"value": "get"},
                    {"value": "getAll"},
                    {"value": "addLabels"},
                ],
            },
            {
                "name": "messageId",
                "type": "string",
                "default": "",
                "required": True,
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["get", "addLabels"]}
                },
            },
            {
                "name": "labelIds",
                "type": "multiOptions",
                "default": [],
                "required": True,
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["addLabels"]}
                },
                "options": [],
            },
            {
                "name": "returnAll",
                "type": "boolean",
                "default": False,
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["getAll"]}
                },
            },
            {
                "name": "limit",
                "type": "number",
                "default": 50,
                "typeOptions": {"minValue": 1, "maxValue": 500},
                "displayOptions": {
                    "show": {
                        "resource": ["message"],
                        "operation": ["getAll"],
                        "returnAll": [False],
                    }
                },
            },
            {
                "name": "filters",
                "type": "collection",
                "default": {},
                "displayOptions": {
                    "show": {"resource": ["message"], "operation": ["getAll"]}
                },
                "options": [
                    {"name": "q", "type": "string", "default": ""},
                ],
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
        set_properties = [
            {
                "name": "mode",
                "type": "options",
                "default": "manual",
                "options": [{"value": "manual"}, {"value": "raw"}],
            },
            {
                "name": "assignments",
                "type": "assignmentCollection",
                "default": {"assignments": []},
                "displayOptions": {"show": {"mode": ["manual"]}},
            },
            {
                "name": "includeOtherFields",
                "type": "boolean",
                "default": False,
            },
        ]
        versions = {
            "n8n-nodes-base.manualTrigger": ([1], []),
            "n8n-nodes-base.set": ([3.4], set_properties),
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
        parameters = node.get("parameters", {})
        errors = validate_parameters(properties, parameters, version)
        if expressions(parameters):
            errors.append("Expressions cannot be verified without the n8n expression runtime")
        return NodeValidationResult(
            valid=not errors,
            errors=errors,
            warnings=[],
            summary="valid" if not errors else "invalid",
        )

    def validate_workflow(self, workflow_json):
        workflow = json.loads(workflow_json)
        nodes = workflow.get("nodes", [])
        node_names = set()
        errors = []
        trigger_count = 0
        for node in nodes:
            name = node.get("name")
            if not isinstance(name, str) or not name or name in node_names:
                errors.append("Node names must be non-empty unique strings")
            else:
                node_names.add(name)
            errors.extend(self.validate_node(json.dumps(node)).errors)
            if node.get("type", "").endswith("Trigger"):
                trigger_count += 1
        connections = workflow.get("connections", {})
        if not isinstance(connections, dict):
            errors.append("Workflow connections must be an object")
        else:
            for source, outputs in connections.items():
                if source not in node_names:
                    errors.append(f"Unknown connection source: {source}")
                try:
                    targets = _connection_targets(outputs)
                except ValueError:
                    errors.append("Invalid connection structure")
                    continue
                for target in targets:
                    if target not in node_names:
                        errors.append(f"Unknown connection target: {target}")
        return WorkflowValidationResult(
            valid=not errors,
            errors=errors,
            warnings=[],
            nodeCount=len(nodes),
            triggerCount=trigger_count,
            summary="valid" if not errors else "invalid",
        )

    def check_expressions(self, candidate_json):
        candidate = json.loads(candidate_json)
        found = expressions(candidate)
        issues = ["Expression runtime validation unavailable"] if found else []
        return ExpressionCheckResult(
            valid=not issues,
            expressionCount=len(found),
            expressions=[],
            issues=issues,
            summary="Static expression scan; expressions are never evaluated",
        )


def gmail_to_excel_dependencies(
    *,
    plan_response=PLAN_RESPONSE,
    policy_name="gmail-to-excel-review-policy.json",
    policy=None,
):
    return LocalPipelineDependencies(
        model=DeterministicExcelModel(plan_response=plan_response),
        retrieval=EmptyRetrieval(),
        catalog=CapabilityCatalogSnapshot.model_validate(
            load_fixture("gmail-to-excel-review-catalog.json")
        ),
        policy=policy or PlanningPolicySnapshot.model_validate(load_fixture(policy_name)),
        profile=_IMPORT_PROFILE,
        runtime=RecordingRuntime(),
        corpus_version="gmail-to-excel-review-1",
        mcp=ExcelReviewMcp(),
    )


def test_excel_reference_packet_has_no_secrets_or_runtime_resource_ids():
    packet = adapt_backend_packet(load_fixture("gmail-to-excel-e2e-interaction-packet.json"))

    assert [action.action_id for action in packet.actions] == [
        "action_gmail_search",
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
    assert by_id["workflow.manual_start"].risk == "read"
    assert "workflow.schedule_start" not in by_id
    assert by_id["gmail.search_messages"].risk == "read"
    assert by_id["gmail.mark_processed"].risk == "write"
    assert "workflow.skip_already_processed" not in by_id
    assert by_id["microsoft_excel.append_rows"].risk == "write"
    assert by_id["gmail.send_message"].risk == "write"
    policy_ids = {rule.policy_id for rule in dependencies.policy.rules}
    assert "policy_start_is_user_choice" in policy_ids


def test_excel_catalog_has_no_gmail_trigger():
    dependencies = load_local_dependencies(
        model_fixture=True, review_only=True, review_task="gmail-to-excel"
    )
    capability_ids = {cap.capability_id for cap in dependencies.catalog.capabilities}
    node_types = {
        binding.node_type
        for cap in dependencies.catalog.capabilities
        for binding in cap.runtime_bindings
    }
    assert "gmail.email_received" not in capability_ids
    assert "n8n-nodes-base.gmailTrigger" not in node_types


def test_default_profile_still_rejects_excel_reference_workflow():
    workflow = {
        "name": "Gmail invoice emails to Excel online review",
        "nodes": [
            {
                "id": "manual_start",
                "name": "Manual Trigger",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "gmail_search",
                "name": "Search Gmail Messages",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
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
        ],
        "active": False,
        "pinData": {},
        "settings": {"executionOrder": "v1"},
        "nodeGroups": [],
        "connections": {
            "Manual Trigger": {
                "main": [[{"node": "Search Gmail Messages", "type": "main", "index": 0}]]
            },
            "Search Gmail Messages": {
                "main": [[{"node": "Append to Excel Online", "type": "main", "index": 0}]]
            },
        },
    }
    diagnostics = check_workflow(workflow, _IMPORT_PROFILE)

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
        "step_mark_processed",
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
    excel_policy = deepcopy(load_fixture("gmail-to-excel-review-policy.json"))
    excel_policy["rules"] = [
        rule
        for rule in excel_policy["rules"]
        if rule["policyId"] != "policy_confirm_write_actions"
    ]
    dependencies = gmail_to_excel_dependencies(
        plan_response=confirmable_plan,
        policy=PlanningPolicySnapshot.model_validate(excel_policy),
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


def test_review_profile_allows_known_collection_suboption():
    catalog = CapabilityCatalogSnapshot.model_validate(
        load_fixture("gmail-to-excel-review-catalog.json")
    )
    resolved = resolve_n8n_bindings(catalog, ExcelReviewMcp(), {("gmail.search_messages", "1")})
    binding, _, _ = resolved[("gmail.search_messages", "1")]
    assert "filters.q" in {p.parameter_path for p in binding.parameter_bindings}


@pytest.mark.parametrize("bad_path", ["filters.unknown", "filters.q.nested"])
def test_review_profile_rejects_unknown_or_deep_collection_suboption(bad_path):
    raw_catalog = deepcopy(load_fixture("gmail-to-excel-review-catalog.json"))
    for capability in raw_catalog["capabilities"]:
        if capability["capabilityId"] == "gmail.search_messages":
            for param in capability["runtimeBindings"][0]["parameterBindings"]:
                if param["parameterPath"] == "filters.q":
                    param["parameterPath"] = bad_path
    catalog = CapabilityCatalogSnapshot.model_validate(raw_catalog)
    with pytest.raises(BindingResolutionError) as exc_info:
        resolve_n8n_bindings(catalog, ExcelReviewMcp(), {("gmail.search_messages", "1")})
    assert exc_info.value.code == "MCP_PARAMETER_UNRESOLVED"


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
    assert workflow.settings == {"executionOrder": "v1"}
    assert profile.artifact_mode == "review"
    assert {node["type"] for node in workflow.nodes} == {
        "n8n-nodes-base.manualTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.set",
        "n8n-nodes-base.microsoftExcel",
    }
    assert "n8n-nodes-base.gmailTrigger" not in {node["type"] for node in workflow.nodes}
    assert "n8n-nodes-base.removeDuplicates" not in {node["type"] for node in workflow.nodes}
    assert all("credentials" not in node for node in workflow.nodes)
    nodes_by_id = {node["id"]: node for node in workflow.nodes}
    assert nodes_by_id["step_start"]["type"] == "n8n-nodes-base.manualTrigger"
    assert nodes_by_id["step_start"]["typeVersion"] == 1
    assert nodes_by_id["step_search"]["type"] == "n8n-nodes-base.gmail"
    assert nodes_by_id["step_search"]["parameters"] == {
        "resource": "message",
        "operation": "getAll",
        "filters": {"q": "(from:billing@example.test subject:Invoice) -label:teachonce-processed"},
        "limit": 50,
    }
    assert nodes_by_id["step_map"]["type"] == "n8n-nodes-base.set"
    assert nodes_by_id["step_map"]["typeVersion"] == 3.4
    assert nodes_by_id["step_map"]["parameters"] == {
        "mode": "manual",
        "includeOtherFields": False,
        "assignments": {
            "assignments": [
                {
                    "name": "From",
                    "value": '={{ String($json.From ?? \'\').replace(/^[=+\\-@\\t\\r]/, "\'$&") }}',
                    "type": "string",
                },
                {
                    "name": "Subject",
                    "value": (
                        '={{ String($json.Subject ?? \'\').replace(/^[=+\\-@\\t\\r]/, "\'$&") }}'
                    ),
                    "type": "string",
                },
                {
                    "name": "Received",
                    "value": (
                        "={{ $json.internalDate != null && $json.internalDate !== '' "
                        "&& Number.isFinite(Number($json.internalDate)) "
                        "? DateTime.fromMillis(Number($json.internalDate))"
                        ".toFormat('yyyy-MM-dd HH:mm') : '' }}"
                    ),
                    "type": "string",
                },
            ]
        },
    }
    assert nodes_by_id["step_map"]["position"][1] == 0
    assert nodes_by_id["step_excel_append"]["parameters"] == {
        "resource": "worksheet",
        "operation": "append",
        "dataMode": "autoMap",
        "worksheet": {"value": ""},
        "workbook": {"value": ""},
    }
    assert "onError" not in nodes_by_id["step_excel_append"]
    assert "continueOnFail" not in nodes_by_id["step_excel_append"]
    assert nodes_by_id["step_notify"]["executeOnce"] is True
    assert nodes_by_id["step_notify"]["position"][1] == 240
    assert (
        nodes_by_id["step_notify"]["position"][0]
        > nodes_by_id["step_mark_processed"]["position"][0]
    )
    assert nodes_by_id["step_notify"]["parameters"] == {
        "resource": "message",
        "operation": "send",
        "sendTo": "owner@example.com",
        "subject": "New invoice email logged",
        "message": "A new invoice email was logged to Excel online.",
    }
    assert nodes_by_id["step_mark_processed"]["type"] == "n8n-nodes-base.gmail"
    assert nodes_by_id["step_mark_processed"]["typeVersion"] == 2.2
    assert nodes_by_id["step_mark_processed"]["position"][1] == 240
    assert nodes_by_id["step_mark_processed"]["parameters"] == {
        "resource": "message",
        "operation": "addLabels",
        "messageId": "={{ $json.id }}",
        "labelIds": [],
    }
    assert workflow.connections == {
        nodes_by_id["step_start"]["name"]: {
            "main": [[{"node": nodes_by_id["step_search"]["name"], "type": "main", "index": 0}]]
        },
        nodes_by_id["step_search"]["name"]: {
            "main": [[
                {"node": nodes_by_id["step_map"]["name"], "type": "main", "index": 0},
                {"node": nodes_by_id["step_mark_processed"]["name"], "type": "main", "index": 0},
            ]]
        },
        nodes_by_id["step_map"]["name"]: {
            "main": [[
                {"node": nodes_by_id["step_excel_append"]["name"], "type": "main", "index": 0}
            ]]
        },
        nodes_by_id["step_mark_processed"]["name"]: {
            "main": [[{"node": nodes_by_id["step_notify"]["name"], "type": "main", "index": 0}]]
        },
    }
    assert [(slot.slot, slot.connection_ref) for slot in result.build.connection_slots] == [
        ("conn_excel_review", "conn_excel_review"),
        ("conn_gmail_review", "conn_gmail_review"),
        ("labelIds:teachonce-processed", "conn_gmail_review"),
    ]
    label_warnings = [
        d for d in result.build.diagnostics if d.code == "CONNECTION_SLOT_UNRESOLVED"
    ]
    assert len(label_warnings) == 1
    assert label_warnings[0].severity == "warning"
    assert "teachonce-processed" in label_warnings[0].message
    assert result.build.executable is False


def test_non_manual_trigger_is_rejected_in_excel_profile(tmp_path):
    bad_plan = deepcopy(PLAN_RESPONSE)
    bad_plan["steps"][0] = {
        "stepId": "step_start",
        "sequence": 1,
        "name": "Start daily",
        "description": "Unrequested schedule.",
        "kind": "trigger",
        "capability": "gmail.search_messages",
        "capabilityVersion": "1",
        "outcomes": [],
        "dependsOn": [],
        "connectionRef": "conn_gmail_review",
        "config": [],
        "inputMapping": [],
        "provenance": [{"kind": "policy", "policyRefs": ["policy_start_is_user_choice"]}],
    }
    dependencies = gmail_to_excel_dependencies(plan_response=bad_plan)
    with pytest.raises(PlanModelError, match="only workflow.manual_start trigger is allowed"):
        run_local_pipeline(
            FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
            mode="manual",
            import_inactive=False,
            review_only=True,
            output_dir=tmp_path,
            dependencies=dependencies,
        )


def test_branch_order_with_mark_processed_listed_before_map(tmp_path):
    reordered_plan = deepcopy(PLAN_RESPONSE)
    steps_by_id = {step["stepId"]: step for step in reordered_plan["steps"]}
    reordered_steps = [
        steps_by_id["step_start"],
        steps_by_id["step_search"],
        steps_by_id["step_mark_processed"],
        steps_by_id["step_map"],
        steps_by_id["step_excel_append"],
        steps_by_id["step_notify"],
    ]
    for index, step in enumerate(reordered_steps, start=1):
        step["sequence"] = index
    reordered_plan["steps"] = reordered_steps
    reordered_plan["businessPhases"][0]["stepIds"] = [step["stepId"] for step in reordered_steps]

    dependencies = gmail_to_excel_dependencies(plan_response=reordered_plan)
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
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_reordered",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    resolved = resolve_n8n_bindings(
        dependencies.catalog,
        dependencies.mcp,
        {(step.capability, step.capability_version) for step in finalized.ir.steps},
    )
    compiled = compile_review_workflow(finalized.ir, resolved)
    nodes_by_id = {node["id"]: node for node in compiled.workflow.nodes}
    assert nodes_by_id["step_map"]["position"][1] == 0
    assert nodes_by_id["step_excel_append"]["position"][1] == 0
    assert nodes_by_id["step_mark_processed"]["position"][1] == 240
    assert nodes_by_id["step_notify"]["position"][1] == 240
    assert compiled.workflow.connections[nodes_by_id["step_search"]["name"]] == {
        "main": [[
            {"node": nodes_by_id["step_map"]["name"], "type": "main", "index": 0},
            {"node": nodes_by_id["step_mark_processed"]["name"], "type": "main", "index": 0},
        ]]
    }
    assert nodes_by_id["step_excel_append"]["name"] not in compiled.workflow.connections


def test_branch_order_cycle_marks_draft_incomplete(tmp_path):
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
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_cycle",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    # Introduce a mutual dependency between sibling branches directly in IR.
    cycled_steps = []
    for step in finalized.ir.steps:
        if step.step_id == "step_map":
            step = step.model_copy(
                update={
                    "depends_on": [
                        *step.depends_on,
                        step.depends_on[0].model_copy(update={"step_id": "step_mark_processed"}),
                    ]
                }
            )
        cycled_steps.append(step)
    cycled_ir = finalized.ir.model_copy(update={"steps": cycled_steps})
    resolved = resolve_n8n_bindings(
        dependencies.catalog,
        dependencies.mcp,
        {(step.capability, step.capability_version) for step in cycled_ir.steps},
    )
    compiled = compile_review_workflow(cycled_ir, resolved)
    assert any(d.code == "BRANCH_ORDER_CYCLE" for d in compiled.diagnostics)
    report_by_id = {step.ir_step_id: step for step in compiled.report.steps}
    assert report_by_id["step_map"].status == "incomplete"
    assert report_by_id["step_mark_processed"].status == "incomplete"


@pytest.mark.parametrize(
    "bad_query",
    [
        "from:billing@example.test (",
        "from:billing@example.test )",
        'subject:"unclosed',
    ],
)
def test_gmail_query_rejects_unbalanced_parens_or_quotes(tmp_path, bad_query):
    bad_plan = deepcopy(PLAN_RESPONSE)
    bad_plan["steps"][1]["config"][0]["value"] = bad_query
    dependencies = gmail_to_excel_dependencies(plan_response=bad_plan)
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
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_bad_query",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    resolved = resolve_n8n_bindings(
        dependencies.catalog,
        dependencies.mcp,
        {(step.capability, step.capability_version) for step in finalized.ir.steps},
    )
    compiled = compile_review_workflow(finalized.ir, resolved)
    steps = {step.ir_step_id: step for step in compiled.report.steps}
    assert steps["step_search"].status == "incomplete"
    assert any("unbalanced" in d.message for d in compiled.diagnostics)


def test_gmail_query_handles_empty_and_quoted_parens(tmp_path):
    from teachonce_ai.build import _format_gmail_query

    assert _format_gmail_query("") == "-label:teachonce-processed"
    assert _format_gmail_query("   ") == "-label:teachonce-processed"
    assert (
        _format_gmail_query('subject:"invoice (final)"')
        == '(subject:"invoice (final)") -label:teachonce-processed'
    )
    assert (
        _format_gmail_query("from:a@example.test OR from:b@example.test")
        == "(from:a@example.test OR from:b@example.test) -label:teachonce-processed"
    )


def test_compile_rejects_expression_in_config_key_value_and_column_name(tmp_path):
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
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_expr",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    resolved = resolve_n8n_bindings(
        dependencies.catalog,
        dependencies.mcp,
        {(step.capability, step.capability_version) for step in finalized.ir.steps},
    )

    for bad_mapping in [
        {"From": " =1+1"},
        {" =key": "From"},
        {"From": "=1+1"},
    ]:
        steps = []
        for step in finalized.ir.steps:
            if step.step_id == "step_map":
                new_config = [
                    field.model_copy(update={"value": bad_mapping})
                    if field.field_path == "columnMapping"
                    else field
                    for field in step.config
                ]
                step = step.model_copy(update={"config": new_config})
            steps.append(step)
        compiled = compile_review_workflow(
            finalized.ir.model_copy(update={"steps": steps}), resolved
        )
        report_by_id = {step.ir_step_id: step for step in compiled.report.steps}
        assert report_by_id["step_map"].status == "incomplete"


@pytest.mark.parametrize(
    "field_patch",
    [
        {"name": " =bad"},
        {"settings": {"executionOrder": "v1", "extra": "=bad"}},
        {"pinData": {"node": [{"json": {" =k": "v"}}]}},
        {"connections": {"Manual": {"main": [[{"node": "=bad", "type": "main", "index": 0}]]}}},
    ],
)
def test_build_service_rejects_expressions_in_whole_workflow(tmp_path, field_patch):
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
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_ws_expr",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    from teachonce_ai.review_profile import create_review_profile

    profile = create_review_profile(dependencies.catalog, dependencies.mcp)

    class ExprModel:
        model_id = "expr-model"
        calls = 0

        def generate(self, request, *, max_output_tokens):
            self.calls += 1
            workflow = {
                "name": "wf",
                "nodes": [
                    {
                        "id": "manual",
                        "name": "Manual",
                        "type": "n8n-nodes-base.manualTrigger",
                        "typeVersion": 1,
                        "position": [0, 0],
                        "parameters": {},
                    }
                ],
                "active": False,
                "pinData": {},
                "settings": {"executionOrder": "v1"},
                "nodeGroups": [],
                "connections": {},
                **field_patch,
            }
            return {
                "schemaVersion": "2.0.0",
                "workflow": workflow,
                "connectionSlots": [],
                "report": {
                    "totalIrSteps": 0,
                    "implementedSteps": 0,
                    "incompleteSteps": 0,
                    "unsupportedSteps": 0,
                    "steps": [],
                },
                "diagnostics": [],
            }

    model = ExprModel()
    result = BuildService(model=model, skill_text="s", mcp=dependencies.mcp).build(
        finalized.ir,
        profile,
        BuildContext(corpusVersion="gmail-to-excel-review-1"),
        build_id="build_expr",
        capability_catalog=dependencies.catalog,
    )
    # BuildService rejected the model's expression-bearing candidate and fell back to compiler.
    assert result.workflow is not None
    assert model.calls == 1
    assert result.workflow.name != " =bad"


def test_plan_service_refuses_packet_without_allowed_for_ai(tmp_path):
    class CountingRetrieval:
        def __init__(self):
            self.calls = 0

        def search(self, query, *, corpus_version, limit):
            self.calls += 1
            return []

    class CountingModel:
        model_id = "counting-model"

        def __init__(self):
            self.calls = 0

        def generate(self, request, *, max_output_tokens):
            self.calls += 1
            return deepcopy(PLAN_RESPONSE)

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
    packet = adapt_backend_packet(load_fixture("gmail-to-excel-e2e-interaction-packet.json"))
    disallowed = packet.model_copy(
        update={"privacy": packet.privacy.model_copy(update={"allowed_for_ai": False})}
    )

    retrieval = CountingRetrieval()
    model = CountingModel()
    service = PlanService(model=model, retrieval=retrieval)

    with pytest.raises(ValueError, match="not allowed for AI"):
        service.plan(
            disallowed,
            draft_id="draft_refused",
            approved_action_ids=[],
            approved_evidence_refs=[],
            catalog=dependencies.catalog,
            policy=dependencies.policy,
            corpus_version=dependencies.corpus_version,
        )
    assert retrieval.calls == 0
    assert model.calls == 0

    edit = WorkflowEditRequest.model_validate({
        "schemaVersion": "2.0.0",
        "commandId": "cmd_refused",
        "draftId": draft.draft_id,
        "baseRevision": draft.revision,
        "command": "Rename step",
    })
    with pytest.raises(ValueError, match="not allowed for AI"):
        service.revise(
            draft,
            edit,
            packet=disallowed,
            approved_action_ids=[],
            approved_evidence_refs=[],
            catalog=dependencies.catalog,
            policy=dependencies.policy,
            corpus_version=dependencies.corpus_version,
        )
    assert retrieval.calls == 0
    assert model.calls == 0


def test_assignment_name_expression_rejected():
    props = [{
        "name": "assignments",
        "type": "assignmentCollection",
        "default": {"assignments": []},
    }]
    assert validate_parameters(
        props,
        {"assignments": {"assignments": [{"name": " =bad", "value": "x", "type": "string"}]}},
        3.4,
    )
    assert validate_parameters(
        props,
        {"assignments": {"assignments": [{"name": "   ", "value": "x", "type": "string"}]}},
        3.4,
    )


def test_model_response_with_field_reference_is_rejected(tmp_path):
    bad_plan = deepcopy(PLAN_RESPONSE)
    bad_plan["steps"][1]["config"][0]["value"] = "={{ $json.id }}"
    dependencies = gmail_to_excel_dependencies(plan_response=bad_plan)
    with pytest.raises(PlanModelError, match="expressions are not allowed in model output"):
        run_local_pipeline(
            FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
            mode="manual",
            import_inactive=False,
            review_only=True,
            output_dir=tmp_path,
            dependencies=dependencies,
        )


def test_unknown_column_mapping_field_marks_map_step_incomplete(tmp_path):
    bad_plan = deepcopy(PLAN_RESPONSE)
    for step in bad_plan["steps"]:
        if step["stepId"] == "step_map":
            step["config"][0]["value"] = {"message_link": "Message link"}
    dependencies = gmail_to_excel_dependencies(plan_response=bad_plan)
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
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_bad_mapping",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    resolved = resolve_n8n_bindings(
        dependencies.catalog,
        dependencies.mcp,
        {(step.capability, step.capability_version) for step in finalized.ir.steps},
    )
    compiled = compile_review_workflow(finalized.ir, resolved)
    steps = {step.ir_step_id: step for step in compiled.report.steps}
    assert steps["step_map"].status == "incomplete"
    assert "message_link" in steps["step_map"].missing_configuration


def test_compiler_expressions_selected_by_source_field_and_cannot_be_supplied(tmp_path):
    from teachonce_ai.field_references import (
        find_expressions,
        is_compiler_field_expression,
        is_field_reference,
        render_compiler_field_expression,
    )

    from_expr = render_compiler_field_expression("From")
    subject_expr = render_compiler_field_expression("Subject")
    date_expr = render_compiler_field_expression("internalDate")

    assert from_expr == '={{ String($json.From ?? \'\').replace(/^[=+\\-@\\t\\r]/, "\'$&") }}'
    assert subject_expr == (
        '={{ String($json.Subject ?? \'\').replace(/^[=+\\-@\\t\\r]/, "\'$&") }}'
    )
    assert date_expr == (
        "={{ $json.internalDate != null && $json.internalDate !== '' "
        "&& Number.isFinite(Number($json.internalDate)) "
        "? DateTime.fromMillis(Number($json.internalDate)).toFormat('yyyy-MM-dd HH:mm') : '' }}"
    )
    assert render_compiler_field_expression("threadId") == "={{ $json.threadId }}"

    for expr in (from_expr, subject_expr, date_expr):
        assert is_compiler_field_expression(expr)
        assert not is_field_reference(expr)
        assert find_expressions({"value": expr}) == [expr]
        assert find_expressions({"value": expr}, allow_field_references=True) == [expr]

    # Model response with a compiler expression is still rejected.
    bad_plan = deepcopy(PLAN_RESPONSE)
    bad_plan["steps"][1]["config"][0]["value"] = from_expr
    dependencies = gmail_to_excel_dependencies(plan_response=bad_plan)
    with pytest.raises(PlanModelError, match="expressions are not allowed in model output"):
        run_local_pipeline(
            FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
            mode="manual",
            import_inactive=False,
            review_only=True,
            output_dir=tmp_path,
            dependencies=dependencies,
        )

    # Renaming the Excel column still selects the compiler expression by source field.
    renamed_plan = deepcopy(PLAN_RESPONSE)
    for step in renamed_plan["steps"]:
        if step["stepId"] == "step_map":
            step["config"][0]["value"] = {
                "From": "Sender",
                "Subject": "Email Title",
                "internalDate": "Date Logged",
                "snippet": "Preview",
            }
    renamed_deps = gmail_to_excel_dependencies(plan_response=renamed_plan)
    draft_result = run_local_pipeline(
        FIXTURES / "gmail-to-excel-e2e-interaction-packet.json",
        mode="manual",
        import_inactive=False,
        review_only=True,
        output_dir=tmp_path / "renamed",
        dependencies=renamed_deps,
    )
    draft = WorkflowDraft.model_validate(
        json.loads(draft_result.draft_path.read_text(encoding="utf-8"))
    )
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_renamed",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "local-reviewer",
        "confirmedAt": "2026-09-15T00:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })
    finalized = finalize_workflow(draft, confirmation)
    resolved = resolve_n8n_bindings(
        renamed_deps.catalog,
        renamed_deps.mcp,
        {(step.capability, step.capability_version) for step in finalized.ir.steps},
    )
    compiled = compile_review_workflow(finalized.ir, resolved)
    map_node = next(node for node in compiled.workflow.nodes if node["id"] == "step_map")
    assert map_node["parameters"]["assignments"]["assignments"] == [
        {"name": "Sender", "value": from_expr, "type": "string"},
        {"name": "Email Title", "value": subject_expr, "type": "string"},
        {"name": "Date Logged", "value": date_expr, "type": "string"},
        {
            "name": "Preview",
            "value": render_compiler_field_expression("snippet"),
            "type": "string",
        },
    ]

    # Modified compiler expression is rejected by parameter validation.
    set_props = [{
        "name": "assignments",
        "type": "assignmentCollection",
        "default": {"assignments": []},
    }]
    assert validate_parameters(
        set_props,
        {"assignments": {"assignments": [{"name": "From", "value": from_expr, "type": "string"}]}},
        3.4,
    ) == []
    assert validate_parameters(
        set_props,
        {
            "assignments": {
                "assignments": [
                    {"name": "From", "value": from_expr + " ", "type": "string"}
                ]
            }
        },
        3.4,
    )
    assert validate_parameters(
        [{"name": "other", "type": "string", "default": ""}],
        {"other": from_expr},
        3.4,
    )


def test_every_mappable_email_text_field_is_formula_safe():
    from teachonce_ai.field_references import render_compiler_field_expression

    for field in ("From", "To", "Cc", "Bcc", "Subject", "snippet"):
        expression = render_compiler_field_expression(field)
        assert f"$json.{field} ?? ''" in expression
        assert ".replace(/^[=+\\-@\\t\\r]/" in expression
