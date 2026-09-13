import hashlib
from copy import deepcopy

from teachonce_ai.contracts.build_result import BuildCandidate, BuildContext
from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.contracts.runtime_profile import TargetRuntimeProfile
from teachonce_ai.contracts.workflow_ir_v2 import ConfirmedWorkflowIR, confirmed_ir_hash
from teachonce_ai.ports import NodeValidationResult, WorkflowValidationResult


class RecordingModel:
    model_id = "test-build-model"

    def __init__(self, response):
        self.response = response
        self.requests = []

    def generate(self, request, *, max_output_tokens):
        self.requests.append({"request": request, "max_output_tokens": max_output_tokens})
        return self.response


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
    assert request["confirmedIrHash"] == confirmed_ir_hash(ir)
    assert request["ir"] == ir.model_dump(mode="json", by_alias=True, exclude_none=False)
    assert request["outputSchema"] == BuildCandidate.model_json_schema()
    assert result.status == "IMPORTABLE_DRAFT"
    assert result.importable is True
    assert result.workflow.name == "Safe draft"
    assert {step.ir_step_id for step in result.report.steps} == {"step_prepare", "step_format"}
    assert result.provenance.model_id == "test-build-model"
    assert result.provenance.skill_hash == hashlib.sha256(
        b"Use only credential-free nodes."
    ).hexdigest()
    assert request["nodeDefinitions"][0]["nodeType"] == "n8n-nodes-base.set"
    assert result.provenance.mcp_catalog_hash == "a" * 64


def test_returns_failed_build_when_mcp_rejects_workflow():
    result, _ = build(candidate(), FakeMcpPort(workflow_valid=False))

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert {diagnostic.code for diagnostic in result.diagnostics} == {
        "MCP_WORKFLOW_VALIDATION_FAILED"
    }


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


def test_returns_safe_failed_result_for_malformed_candidate():
    result, model = build({"workflow": "not a candidate"})

    assert len(model.requests) == 1
    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert result.importable is False
    assert {step.ir_step_id for step in result.report.steps} == {"step_prepare", "step_format"}
    assert {diagnostic.code for diagnostic in result.diagnostics} == {"BUILD_CANDIDATE_INVALID"}
    assert {diagnostic.path for diagnostic in result.diagnostics} >= {"/workflow"}
    assert "not a candidate" not in str(result.diagnostics)


def test_reports_generic_build_failure_exception_type_without_message():
    class FailingModel:
        model_id = "failing-model"

        def generate(self, request, *, max_output_tokens):
            raise RuntimeError("vendor@example.test resource details")

    from teachonce_ai.build import BuildService

    result = BuildService(FailingModel(), "safe", FakeMcpPort()).build(
        ConfirmedWorkflowIR.model_validate(IR_PAYLOAD),
        TargetRuntimeProfile.model_validate(PROFILE_PAYLOAD),
        BuildContext(corpusVersion="local-1"),
        build_id="build_001",
    )

    assert [(diagnostic.code, diagnostic.message) for diagnostic in result.diagnostics] == [
        ("BUILD_CANDIDATE_INVALID", "Candidate failed contract validation: RuntimeError")
    ]
    assert "vendor@example.test" not in str(result.diagnostics)


def test_reports_safe_openrouter_adapter_message():
    from teachonce_ai.adapters.openrouter import OpenRouterAdapterError

    class FailingModel:
        model_id = "failing-model"

        def generate(self, request, *, max_output_tokens):
            raise OpenRouterAdapterError("OpenRouter request failed (HTTP 400)")

    from teachonce_ai.build import BuildService

    result = BuildService(FailingModel(), "safe", FakeMcpPort()).build(
        ConfirmedWorkflowIR.model_validate(IR_PAYLOAD),
        TargetRuntimeProfile.model_validate(PROFILE_PAYLOAD),
        BuildContext(corpusVersion="local-1"),
        build_id="build_001",
    )

    assert result.diagnostics[0].message == "OpenRouter request failed (HTTP 400)"


def test_rejects_candidate_that_omits_a_confirmed_ir_step_from_its_report():
    incomplete = candidate()
    incomplete["report"] = {
        "totalIrSteps": 1,
        "implementedSteps": 1,
        "incompleteSteps": 0,
        "unsupportedSteps": 0,
        "steps": [{"irStepId": "step_prepare", "status": "implemented"}],
    }
    result, _ = build(incomplete)

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert {step.ir_step_id for step in result.report.steps} == {"step_prepare", "step_format"}


def test_rejects_implemented_report_node_id_missing_from_workflow():
    invalid = candidate()
    invalid["report"]["steps"][0]["nodeIds"] = ["missing_node"]
    result, _ = build(invalid)

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert [(diagnostic.code, diagnostic.path) for diagnostic in result.diagnostics] == [
        ("BUILD_CANDIDATE_REPORT_INVALID", "/report/steps/nodeIds")
    ]


def test_rejects_implemented_report_step_without_a_workflow_node_id():
    invalid = candidate()
    invalid["report"]["steps"][0]["nodeIds"] = []
    result, _ = build(invalid)

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None


def test_rejects_unsupported_report_step_that_claims_a_node_implementation():
    invalid = candidate()
    invalid["report"].update({"implementedSteps": 1, "unsupportedSteps": 1})
    invalid["report"]["steps"][1].update({
        "status": "unsupported",
        "nodeIds": ["set_1"],
    })
    result, _ = build(invalid)

    assert result.status == "BUILD_FAILED"
    assert result.workflow is None


def test_rejects_unsafe_candidate_without_returning_its_workflow():
    unsafe = deepcopy(SAFE_WORKFLOW)
    unsafe["nodes"][0]["type"] = "n8n-nodes-base.code"
    result, model = build(candidate(unsafe))

    assert len(model.requests) == 1
    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
    assert result.importable is False
    assert {diagnostic.code for diagnostic in result.diagnostics} == {"NODE_TYPE_PROHIBITED"}
