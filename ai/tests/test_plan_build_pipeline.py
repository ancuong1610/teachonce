import hashlib
import json
from copy import deepcopy

from teachonce_ai.contracts.build_result import BuildCandidate, BuildContext
from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.contracts.runtime_profile import (
    BASELINE_PROHIBITED_NODE_TYPES,
    TargetRuntimeProfile,
)
from teachonce_ai.contracts.workflow_ir_v2 import ConfirmedWorkflowIR
from teachonce_ai.ports import (
    CapabilityCatalogSnapshot,
    NodeValidationResult,
    WorkflowValidationResult,
)


class RecordingModel:
    model_id = "test-build-model"

    def __init__(self, response):
        self.response = response
        self.requests = []

    def generate(self, request, *, max_output_tokens):
        self.requests.append({"request": request, "max_output_tokens": max_output_tokens})
        return self.response


class SequenceModel(RecordingModel):
    def __init__(self, *responses):
        super().__init__(None)
        self.responses = list(responses)

    def generate(self, request, *, max_output_tokens):
        self.requests.append({"request": request, "max_output_tokens": max_output_tokens})
        return self.responses.pop(0)


class FakeMcpPort:
    metadata_version = "test-mcp"
    catalog = NodeCatalog(runtimeVersion="2.38.7", catalogHash="a" * 64, nodeCount=1)

    def __init__(self, *, workflow_valid=True):
        self.node = NodeDefinition(
            nodeType="n8n-nodes-base.set", versions=[3.5], displayName="Set",
            group=["transform"], properties=[{"name": "assignments"}],
        )
        self.workflow_valid = workflow_valid

    def search_nodes(self, query):
        return [self.node]

    def get_node_definition(self, node_type):
        return self.node

    def validate_node(self, node_json):
        return NodeValidationResult(valid=True, errors=[], warnings=[], summary="valid")

    def validate_workflow(self, workflow_json):
        return WorkflowValidationResult(
            valid=self.workflow_valid, errors=[] if self.workflow_valid else ["invalid"],
            warnings=[], nodeCount=1, triggerCount=0, summary="valid",
        )


PROFILE_PAYLOAD = {
    "schemaVersion": "2.0.0",
    "profileId": "n8n-2-38-7-policy-v1",
    "profileVersion": "1.0.0",
    "runtime": "n8n",
    "runtimeVersion": "2.38.7",
    "knownNodeVersions": {"n8n-nodes-base.set": [3.5]},
    "supportedCredentialTypes": [],
    "requiredWorkflowFields": [
        "name",
        "nodes",
        "active",
        "pinData",
        "settings",
        "nodeGroups",
        "connections",
    ],
    "prohibitedNodeTypes": [
        "n8n-nodes-base.code",
        "n8n-nodes-base.executeCommand",
        "n8n-nodes-base.httpRequest",
        "n8n-nodes-base.googleSheets",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.slack",
        "n8n-nodes-base.dataTable",
        "n8n-nodes-base.executeWorkflow",
        "n8n-nodes-base.webhook",
    ],
    "prohibitedOperations": [],
    "prohibitedPolicyVersion": "1.0.0",
    "metadataVersion": "local-profile",
}

IR_PAYLOAD = {
    "irVersion": "2.0.0",
    "workflowId": "wf_001",
    "revision": 1,
    "status": "confirmed",
    "goal": "Prepare report rows",
    "summary": "Prepare and format report rows.",
    "businessPhases": [
        {
            "businessPhaseId": "phase_prepare",
            "sequence": 1,
            "name": "Prepare rows",
            "stepIds": ["step_prepare", "step_format"],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }
    ],
    "steps": [
        {
            "stepId": "step_prepare",
            "sequence": 1,
            "name": "Prepare rows",
            "description": "Prepare report rows.",
            "kind": "transform",
            "capability": "report.prepare",
            "capabilityVersion": "1.0.0",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        },
        {
            "stepId": "step_format",
            "sequence": 2,
            "name": "Format rows",
            "description": "Format report rows.",
            "kind": "transform",
            "capability": "report.format",
            "capabilityVersion": "1.0.0",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_prepare"}],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        },
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "errorPolicy": {"mode": "stop", "notifyOwner": True, "maxAttempts": 0},
    "source": {
        "sourcePacketId": "pkt_001",
        "sourcePacketHash": "a" * 64,
        "draftId": "draft_001",
        "draftRevision": 1,
        "draftContentHash": "b" * 64,
        "confirmationId": "confirm_001",
        "catalogVersion": "catalog-1",
        "policyVersion": "policy-1",
    },
}

SAFE_WORKFLOW = {
    "name": "Safe draft",
    "nodes": [
        {
            "id": "set_1",
            "name": "Set values",
            "type": "n8n-nodes-base.set",
            "typeVersion": 3.5,
            "position": [0, 0],
            "parameters": {"assignments": {"assignments": []}},
        }
    ],
    "active": False,
    "pinData": {},
    "settings": {"executionOrder": "v1"},
    "nodeGroups": [],
    "connections": {"Set values": {"main": []}},
}


def candidate(workflow=SAFE_WORKFLOW):
    return {
        "schemaVersion": "2.0.0",
        "workflow": deepcopy(workflow),
        "connectionSlots": [],
        "report": {
            "totalIrSteps": 2,
            "implementedSteps": 2,
            "incompleteSteps": 0,
            "unsupportedSteps": 0,
            "steps": [
                {"irStepId": "step_prepare", "status": "implemented", "nodeIds": ["set_1"]},
                {"irStepId": "step_format", "status": "implemented", "nodeIds": ["set_1"]},
            ],
        },
        "diagnostics": [],
    }


def build(response, mcp=None):
    from teachonce_ai.build import BuildService

    model = RecordingModel(response)
    result = BuildService(model, "Use only credential-free nodes.", mcp or FakeMcpPort()).build(
        ConfirmedWorkflowIR.model_validate(IR_PAYLOAD),
        TargetRuntimeProfile.model_validate(PROFILE_PAYLOAD),
        BuildContext(corpusVersion="local-1"),
        build_id="build_001",
    )
    return result, model


def test_builds_importable_draft_from_exact_ir_with_full_report_coverage():
    result, model = build(candidate())

    ir = ConfirmedWorkflowIR.model_validate(IR_PAYLOAD)
    request = model.requests[0]["request"]
    assert len(model.requests) == 1
    assert request["confirmedWorkflowIr"]["goal"] == ir.goal
    assert request["outputSchema"] == BuildCandidate.model_json_schema()
    assert "Never round, truncate, or replace a typeVersion" in request["prompt"]
    assert result.status == "IMPORTABLE_DRAFT"
    assert result.importable is True
    assert result.workflow.name == "Safe draft"
    assert {step.ir_step_id for step in result.report.steps} == {"step_prepare", "step_format"}
    assert result.provenance.model_id == "test-build-model"
    assert result.provenance.skill_hash == hashlib.sha256(
        b"Use only credential-free nodes."
    ).hexdigest()
    assert result.provenance.mcp_catalog_hash == "a" * 64


def test_repairs_candidate_once_after_static_validation_failure():
    from teachonce_ai.build import BuildService

    invalid = candidate()
    invalid["workflow"]["nodes"][0]["typeVersion"] = 3
    model = SequenceModel(invalid, candidate())

    result = BuildService(model, "safe", FakeMcpPort()).build(
        ConfirmedWorkflowIR.model_validate(IR_PAYLOAD),
        TargetRuntimeProfile.model_validate(PROFILE_PAYLOAD),
        BuildContext(corpusVersion="local-1"),
        build_id="build_repaired",
    )

    assert result.importable
    assert len(model.requests) == 2
    assert model.requests[1]["request"]["validationDiagnostics"] == [{
        "severity": "error",
        "code": "NODE_VERSION_INCOMPATIBLE",
        "message": "Node type version is incompatible with the runtime profile",
        "path": "/nodes/0/typeVersion",
        "irStepId": None,
    }]


def test_stops_after_one_failed_candidate_repair():
    from teachonce_ai.build import BuildService

    invalid = candidate()
    invalid["workflow"]["nodes"][0]["typeVersion"] = 3
    model = SequenceModel(invalid, invalid)

    result = BuildService(model, "safe", FakeMcpPort()).build(
        ConfirmedWorkflowIR.model_validate(IR_PAYLOAD),
        TargetRuntimeProfile.model_validate(PROFILE_PAYLOAD),
        BuildContext(corpusVersion="local-1"),
        build_id="build_unrepaired",
    )

    assert not result.importable
    assert len(model.requests) == 2
    assert result.diagnostics[0].code == "NODE_VERSION_INCOMPATIBLE"


def test_returns_failed_build_when_mcp_rejects_workflow():
    result, _ = build(candidate(), FakeMcpPort(workflow_valid=False))

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert {diagnostic.code for diagnostic in result.diagnostics} == {
        "MCP_WORKFLOW_VALIDATION_FAILED"
    }


def test_mcp_schema_errors_are_available_to_the_repair_attempt():
    from teachonce_ai.build import _mcp_message

    assert _mcp_message([
        "Unknown parameter: sheetId",
        "Invalid value: parameters.pollTimes (fixedCollection)",
        "authorization: secret-value",
    ], "MCP rejected a workflow node") == (
        "Unknown parameter: sheetId; "
        "Invalid value: parameters.pollTimes (fixedCollection)"
    )


def test_returns_failed_build_when_mcp_validation_raises():
    class FailingValidationMcp(FakeMcpPort):
        def validate_node(self, node_json):
            raise RuntimeError("transport failed")

    result, _ = build(candidate(), FailingValidationMcp())

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert {diagnostic.code for diagnostic in result.diagnostics} == {"MCP_NODE_VALIDATION_FAILED"}


def test_catalog_failure_stops_before_model_generation():
    class BrokenCatalog(FakeMcpPort):
        @property
        def catalog(self):
            raise RuntimeError("upstream private diagnostic")

    result, model = build(candidate(), BrokenCatalog())
    assert not model.requests
    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "MCP_DISCOVERY_FAILED"
    assert "private" not in str(result.diagnostics)


def test_discovery_failure_or_missing_capability_never_calls_model():
    class EmptyCatalog(FakeMcpPort):
        def search_nodes(self, query):
            return []

    result, model = build(candidate(), EmptyCatalog())
    assert result.diagnostics[0].code == "MCP_NODE_UNRESOLVED"
    assert not model.requests


def test_mcp_errors_prevent_import_even_when_valid_flag_is_inconsistent():
    class InconsistentMcp(FakeMcpPort):
        def validate_workflow(self, workflow_json):
            return super().validate_workflow(workflow_json).model_copy(update={
                "valid": True, "errors": ["invalid graph"],
            })

    result, _ = build(candidate(), InconsistentMcp())
    assert result.status == "BUILD_FAILED" and result.workflow is None
    assert result.diagnostics[0].message == "MCP rejected the workflow"


class ReviewMcpPort(FakeMcpPort):
    catalog = NodeCatalog(runtimeVersion="2.38.7", catalogHash="b" * 64, nodeCount=1)

    def __init__(self):
        super().__init__()
        self.node = NodeDefinition(
            nodeType="n8n-nodes-base.googleSheets",
            versions=[4.7],
            displayName="Sheets",
            group=["transform"],
            properties=[
                {"name": "resource", "type": "options", "options": [{"value": "sheet"}]},
                {"name": "operation", "type": "options", "options": [{"value": "append"}]},
                {"name": "sheetName", "type": "resourceLocator"},
                {"name": "documentId", "type": "resourceLocator"},
                {"name": "runtimeValue", "type": "string"},
            ],
        )


def review_catalog(
    path="documentId.value",
    *,
    runtime_input=False,
    runtime_input_unresolved_allowed=False,
    resource="sheet",
    source_resource=None,
):
    catalog = {
        "catalogVersion": "review-catalog-1",
        "capabilities": [{
            "capabilityId": "sheets.append",
            "version": "1",
            "risk": "write",
            "runtimeBindings": [{
                "runtime": "n8n",
                "nodeType": "n8n-nodes-base.googleSheets",
                "allowedVersions": [4.7],
                "parameterBindings": [
                    {"parameterPath": "resource", "sourceKind": "constant", "constant": resource},
                    {"parameterPath": "operation", "sourceKind": "constant", "constant": "append"},
                    {
                        "parameterPath": "sheetName.value",
                        "sourceKind": "config",
                        "sourceField": "tabName",
                    },
                    {
                        "parameterPath": path,
                        "sourceKind": "connection_slot",
                        "sourceField": "resourceRef",
                        "unresolvedAllowed": True,
                    },
                ],
                "runtimeInputs": [{"name": "rows"}] if runtime_input else [],
            }],
        }],
    }
    if runtime_input:
        catalog["capabilities"][0]["runtimeBindings"][0]["parameterBindings"].append({
            "parameterPath": "runtimeValue",
            "sourceKind": "runtime_input",
            "sourceField": "rows",
            "unresolvedAllowed": runtime_input_unresolved_allowed,
        })
        catalog["capabilities"].append({
            "capabilityId": "rows.source",
            "version": "1",
            "risk": "transform",
            "runtimeBindings": [{
                "runtime": "n8n",
                "nodeType": "n8n-nodes-base.googleSheets",
                "allowedVersions": [4.7],
                "parameterBindings": ([{
                    "parameterPath": "resource",
                    "sourceKind": "constant",
                    "constant": source_resource,
                }] if source_resource is not None else []),
                "runtimeOutputs": [{"name": "rows"}],
            }],
        })
    return CapabilityCatalogSnapshot.model_validate(catalog)


def review_ir(*, unresolved_runtime_input=False, resolved_runtime_input=False, tab_name="Imports"):
    payload = deepcopy(IR_PAYLOAD)
    payload["businessPhases"][0]["stepIds"] = ["step_append"]
    append = {
        "stepId": "step_append",
        "sequence": 1,
        "name": "Append rows",
        "description": "Append rows.",
        "kind": "write",
        "capability": "sheets.append",
        "capabilityVersion": "1",
        "outcomes": [],
        "dependsOn": [],
        "connectionRef": "conn_google_sheets_review",
        "config": [{
            "fieldPath": "tabName",
            "value": tab_name,
            "required": True,
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }, {
            "fieldPath": "resourceRef",
            "value": "sheets:imports",
            "required": True,
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }],
        "inputMapping": [{
            "targetInput": "rows",
            "unresolved": True,
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }] if unresolved_runtime_input else [],
        "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
    }
    if resolved_runtime_input:
        payload["businessPhases"][0]["stepIds"] = ["step_source", "step_append"]
        append["sequence"] = 2
        append["inputMapping"] = [{
            "targetInput": "rows",
            "sourceStepId": "step_source",
            "sourceOutput": "rows",
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }]
        payload["steps"] = [{
            "stepId": "step_source",
            "sequence": 1,
            "name": "Source rows",
            "description": "Source rows.",
            "kind": "transform",
            "capability": "rows.source",
            "capabilityVersion": "1",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }, append]
    else:
        payload["steps"] = [append]
    payload["source"]["catalogVersion"] = "review-catalog-1"
    return ConfirmedWorkflowIR.model_validate(payload)


def build_review(catalog, ir=None, response=None):
    from teachonce_ai.build import BuildService

    mcp = ReviewMcpPort()
    model = RecordingModel({} if response is None else response)
    result = BuildService(model, "safe", mcp).build(
        ir or review_ir(),
        TargetRuntimeProfile.model_validate({
            **PROFILE_PAYLOAD,
            "profileId": "review",
            "artifactMode": "review",
            "knownNodeVersions": {"n8n-nodes-base.googleSheets": [4.7]},
            "prohibitedNodeTypes": sorted(
                BASELINE_PROHIBITED_NODE_TYPES - {"n8n-nodes-base.googleSheets"}
            ),
            "reviewNodeBindings": [
                {
                    "capabilityId": capability.capability_id,
                    "nodeType": "n8n-nodes-base.googleSheets",
                }
                for capability in catalog.capabilities
            ],
        }),
        BuildContext(corpusVersion="test"),
        build_id="build_review",
        capability_catalog=catalog,
    )
    return result, model


def test_build_compiles_catalog_static_and_connection_slot_bindings():
    result, _ = build_review(review_catalog())

    assert result.importable
    sheets = result.workflow.nodes[0]
    assert sheets["parameters"]["resource"] == "sheet"
    assert sheets["parameters"]["operation"] == "append"
    assert sheets["parameters"]["sheetName"]["value"] == "Imports"
    assert sheets["parameters"]["documentId"]["value"] == ""
    assert [(slot.slot, slot.connection_ref) for slot in result.connection_slots] == [
        ("conn_google_sheets_review", "conn_google_sheets_review")
    ]


def test_build_marks_step_incomplete_when_required_runtime_input_has_no_review_representation():
    result, _ = build_review(review_catalog(runtime_input=True), review_ir(
        unresolved_runtime_input=True
    ))

    assert not result.importable
    assert any(item.code == "RUNTIME_INPUT_UNRESOLVED" for item in result.diagnostics)


def test_build_rejects_catalog_parameter_path_absent_from_mcp_definition():
    result, _ = build_review(review_catalog("sheetId"))

    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "MCP_PARAMETER_UNRESOLVED"


def test_build_compiles_resolved_runtime_input_as_a_dependency_edge():
    result, _ = build_review(
        review_catalog(runtime_input=True), review_ir(resolved_runtime_input=True)
    )

    assert result.importable
    assert result.workflow.connections == {
        "1. Source rows": {"main": [[{
            "node": "2. Append rows", "type": "main", "index": 0,
        }]]}
    }
    assert "runtimeValue" not in result.workflow.nodes[1]["parameters"]


def test_build_allows_unresolved_runtime_input_only_when_catalog_permits_inactive_slot():
    result, _ = build_review(
        review_catalog(runtime_input=True, runtime_input_unresolved_allowed=True),
        review_ir(unresolved_runtime_input=True),
    )

    assert result.importable
    serialized_workflow = json.dumps(result.workflow.model_dump(mode="json"), sort_keys=True)
    assert "conn_google_sheets_review" not in serialized_workflow
    assert "sheets:imports" not in serialized_workflow
    assert "=" not in serialized_workflow
    assert "runtimeValue" not in result.workflow.nodes[0]["parameters"]


def test_build_rejects_catalog_values_incompatible_with_live_mcp_schema():
    result, _ = build_review(review_catalog(resource="not_sheet"))

    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "MCP_PARAMETER_UNRESOLVED"


def test_build_rejects_config_value_incompatible_with_live_mcp_schema():
    result, _ = build_review(review_catalog(), review_ir(tab_name=1))

    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "MCP_PARAMETER_UNRESOLVED"


def test_build_marks_runtime_consumer_incomplete_when_producer_cannot_compile():
    result, _ = build_review(
        review_catalog(runtime_input=True, source_resource="not_sheet"),
        review_ir(resolved_runtime_input=True),
    )

    assert not result.importable
    assert any(
        item.code == "RUNTIME_INPUT_UNRESOLVED" and item.ir_step_id == "step_append"
        for item in result.diagnostics
    )
    assert next(
        step for step in result.report.steps if step.ir_step_id == "step_append"
    ).status == "incomplete"


def test_build_uses_deterministic_presentation_when_model_returns_extra_fields():
    result, _ = build_review(review_catalog(), response={
        "workflowName": "Model title",
        "nodes": [{"irStepId": "step_append", "name": "Model node", "position": [1, 1]}],
        "parameters": {},
    })

    assert result.workflow.name == "Prepare report rows"
    assert result.workflow.nodes[0]["name"] == "1. Append rows"


def test_build_rejects_duplicate_presentation_entries_and_uses_deterministic_fallback():
    result, _ = build_review(review_catalog(), response={
        "workflowName": "Model title",
        "nodes": [
            {"irStepId": "step_append", "name": "Model node", "position": [1, 1]},
            {"irStepId": "step_append", "name": "Another node", "position": [2, 2]},
        ],
    })

    assert result.workflow.name == "Prepare report rows"
    assert result.workflow.nodes[0]["name"] == "1. Append rows"
