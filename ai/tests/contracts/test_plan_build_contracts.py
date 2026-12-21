from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from teachonce_ai import contracts as contracts_package
from teachonce_ai.contracts.build_result import (
    BuildCandidate,
    BuildContext,
    BuildDiagnostic,
    BuildResult,
    ImplementationReport,
    N8nWorkflowCandidate,
)
from teachonce_ai.contracts.interaction_packet import InteractionPacket
from teachonce_ai.contracts.runtime_profile import TargetRuntimeProfile
from teachonce_ai.contracts.workflow_draft import (
    DraftReadinessStatus,
    InputMapping,
    StepProvenance,
    WorkflowConfirmation,
    WorkflowDraft,
    WorkflowEditRequest,
    interaction_packet_hash,
    workflow_draft_hash,
)
from teachonce_ai.contracts.workflow_ir_v2 import (
    ConfirmedIrSource,
    ConfirmedIrStep,
    ConfirmedWorkflowIR,
    FinalizationResult,
    FinalizedConfirmationLink,
    confirmed_ir_hash,
)
from teachonce_ai.ports import (
    CapabilityDefinition,
    ExpressionCheckResult,
    NodeValidationResult,
    ReadOnlyN8nMcpPort,
    WorkflowValidationResult,
)


def test_capability_accepts_n8n_runtime_binding():
    capability = CapabilityDefinition.model_validate({
        "capabilityId": "chat.message_received",
        "version": "1",
        "risk": "read",
        "applications": ["CHAT.EXAMPLE.COM."],
        "runtimeBindings": [{
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.exampleTrigger",
            "allowedVersions": [1, 1.1],
        }],
    })

    assert capability.applications == ["chat.example.com"]
    assert capability.runtime_bindings[0].allowed_versions == [1, 1.1]


def test_runtime_binding_rejects_duplicate_versions():
    with pytest.raises(ValidationError, match="duplicate allowed version"):
        CapabilityDefinition.model_validate({
            "capabilityId": "chat.message_received",
            "version": "1",
            "risk": "read",
            "runtimeBindings": [{
                "runtime": "n8n",
                "nodeType": "n8n-nodes-base.exampleTrigger",
                "allowedVersions": [1, 1],
            }],
        })


def test_capability_catalog_rejects_duplicate_capability_ids():
    from teachonce_ai.ports import CapabilityCatalogSnapshot

    capability = {
        "capabilityId": "chat.message_received",
        "version": "1",
        "risk": "read",
    }
    with pytest.raises(ValidationError, match="duplicate capabilityId"):
        CapabilityCatalogSnapshot.model_validate({
            "catalogVersion": "duplicate",
            "capabilities": [capability, {**capability, "version": "2"}],
        })

VALID_DRAFT_PAYLOAD = {
    "schemaVersion": "2.0.0",
    "draftId": "draft_001",
    "revision": 1,
    "parentRevision": None,
    "sourcePacketId": "pkt_001",
    "sourcePacketHash": "1" * 64,
    "catalogVersion": "catalog-2026-09-10",
    "policyVersion": "policy-2026-09-10",
    "goal": "Append approved report rows",
    "summary": "Request approval, then append rows to the report.",
    "businessPhases": [
        {
            "businessPhaseId": "phase_approval",
            "sequence": 1,
            "name": "Approve rows",
            "stepIds": ["step_approval"],
            "provenance": [{"kind": "policy", "policyRefs": ["policy_write_approval"]}],
        },
        {
            "businessPhaseId": "phase_write",
            "sequence": 2,
            "name": "Append rows",
            "stepIds": ["step_write"],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_002"]}],
        },
    ],
    "steps": [
        {
            "stepId": "step_approval",
            "sequence": 1,
            "name": "Approve report rows",
            "description": "Ask the owner to approve the rows.",
            "kind": "control",
            "capability": "approval.request",
            "capabilityVersion": "1.0.0",
            "outcomes": ["approved", "rejected"],
            "dependsOn": [],
            "connectionRef": None,
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "policy", "policyRefs": ["policy_write_approval"]}],
        },
        {
            "stepId": "step_write",
            "sequence": 2,
            "name": "Append report rows",
            "description": "Append the approved rows to the report sheet.",
            "kind": "write",
            "capability": "google_sheets.append_rows",
            "capabilityVersion": "1.0.0",
            "outcomes": [],
            "dependsOn": [{"stepId": "step_approval", "requiredOutcome": "approved"}],
            "connectionRef": "conn_sheets_test",
            "config": [
                {
                    "fieldPath": "sheetName",
                    "value": "Orders",
                    "required": True,
                    "provenance": [
                        {"kind": "observed", "evidenceActionIds": ["act_002"]}
                    ],
                }
            ],
            "inputMapping": [
                {
                    "targetInput": "rows",
                    "sourceStepId": "step_approval",
                    "sourceOutput": "rows",
                    "provenance": [
                        {"kind": "observed", "evidenceRefIds": ["evt_rows_001"]}
                    ],
                }
            ],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_002"]}],
        },
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "readiness": {"status": "confirmable", "issues": []},
    "errorPolicy": {"mode": "stop", "notifyOwner": True, "maxAttempts": 0},
}

EXPECTED_DRAFT_HASH = "eb835da4e49ec16eadacb96dba971c82d765159ee15f518d885401329b35a3b9"
EXPECTED_PACKET_HASH = "604bbd578eb2febec20778103f1499c7a558821dacbb19bb03e20acdaf38cd73"


@pytest.fixture
def valid_draft_payload():
    return deepcopy(VALID_DRAFT_PAYLOAD)


@pytest.fixture
def valid_ir_payload(valid_draft_payload):
    semantic_fields = (
        "goal",
        "summary",
        "businessPhases",
        "steps",
        "assumptions",
        "alternatives",
        "unsupportedOperations",
        "risks",
        "errorPolicy",
    )
    return {
        "irVersion": "2.0.0",
        "workflowId": "wf_001",
        "revision": 1,
        "status": "confirmed",
        **{field: valid_draft_payload[field] for field in semantic_fields},
        "source": {
            "sourcePacketId": valid_draft_payload["sourcePacketId"],
            "sourcePacketHash": valid_draft_payload["sourcePacketHash"],
            "draftId": valid_draft_payload["draftId"],
            "draftRevision": valid_draft_payload["revision"],
            "draftContentHash": EXPECTED_DRAFT_HASH,
            "confirmationId": "confirm_001",
            "catalogVersion": valid_draft_payload["catalogVersion"],
            "policyVersion": valid_draft_payload["policyVersion"],
        },
    }


def test_confirmable_draft_has_versioned_semantic_graph(valid_draft_payload):
    draft = WorkflowDraft.model_validate(valid_draft_payload)
    assert draft.schema_version == "2.0.0"
    assert draft.readiness.status == DraftReadinessStatus.CONFIRMABLE
    assert [step.sequence for step in draft.steps] == [1, 2]


def test_sequence_not_array_position_is_ordering_authority(valid_draft_payload):
    valid_draft_payload["businessPhases"].reverse()
    valid_draft_payload["steps"].reverse()
    draft = WorkflowDraft.model_validate(valid_draft_payload)
    assert [step.step_id for step in sorted(draft.steps, key=lambda step: step.sequence)] == [
        "step_approval",
        "step_write",
    ]


@pytest.mark.parametrize("collection", ["businessPhases", "steps"])
def test_rejects_non_contiguous_sequence(valid_draft_payload, collection):
    valid_draft_payload[collection][-1]["sequence"] = 3
    with pytest.raises(ValidationError, match="contiguous"):
        WorkflowDraft.model_validate(valid_draft_payload)


@pytest.mark.parametrize(
    ("collection", "id_field"),
    [("businessPhases", "businessPhaseId"), ("steps", "stepId")],
)
def test_rejects_duplicate_graph_ids(valid_draft_payload, collection, id_field):
    valid_draft_payload[collection][-1][id_field] = valid_draft_payload[collection][0][id_field]
    with pytest.raises(ValidationError, match="duplicate"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_rejects_phase_reference_to_unknown_step(valid_draft_payload):
    valid_draft_payload["businessPhases"][0]["stepIds"] = ["step_missing"]
    with pytest.raises(ValidationError, match="unknown stepId"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_rejects_unknown_dependency(valid_draft_payload):
    valid_draft_payload["steps"][1]["dependsOn"][0]["stepId"] = "step_missing"
    with pytest.raises(ValidationError, match="unknown dependency"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_rejects_dependency_outcome_not_defined_upstream(valid_draft_payload):
    valid_draft_payload["steps"][1]["dependsOn"][0]["requiredOutcome"] = "timed_out"
    with pytest.raises(ValidationError, match="upstream outcome"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_allows_write_without_an_approval_control(valid_draft_payload):
    valid_draft_payload["steps"][1]["dependsOn"] = []

    draft = WorkflowDraft.model_validate(valid_draft_payload)

    assert draft.steps[1].kind == "write"


def test_rejects_dependency_cycle(valid_draft_payload):
    valid_draft_payload["steps"][0]["dependsOn"] = [{"stepId": "step_write"}]
    with pytest.raises(ValidationError, match="cycle"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_control_step_requires_outcomes(valid_draft_payload):
    valid_draft_payload["steps"][0]["outcomes"] = []
    with pytest.raises(ValidationError, match="control step requires outcomes"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_rejects_duplicate_configured_field_path(valid_draft_payload):
    config = valid_draft_payload["steps"][1]["config"]
    config.append(deepcopy(config[0]))
    with pytest.raises(ValidationError, match="duplicate configured fieldPath"):
        WorkflowDraft.model_validate(valid_draft_payload)


@pytest.mark.parametrize(
    "mapping",
    [
        {"sourceStepId": "step_approval"},
        {"sourceOutput": "rows"},
        {"unresolved": True, "sourceStepId": "step_approval", "sourceOutput": "rows"},
    ],
)
def test_input_mapping_requires_a_source_pair_or_unresolved(mapping):
    with pytest.raises(ValidationError, match="source pair or unresolved"):
        InputMapping.model_validate({
            "targetInput": "rows",
            **mapping,
            "provenance": [{"kind": "inferred"}],
        })


def test_input_mapping_accepts_unresolved_source():
    mapping = InputMapping.model_validate({
        "targetInput": "rows",
        "unresolved": True,
        "provenance": [{"kind": "inferred"}],
    })

    assert mapping.unresolved is True


def test_rejects_runtime_input_source_that_does_not_precede_consumer(valid_draft_payload):
    valid_draft_payload["steps"][1]["inputMapping"][0]["sourceStepId"] = "step_write"

    with pytest.raises(ValidationError, match="input source must precede consumer"):
        WorkflowDraft.model_validate(valid_draft_payload)


@pytest.mark.parametrize(
    "provenance",
    [
        {"kind": "observed", "evidenceActionIds": ["act_001"]},
        {"kind": "observed", "evidenceRefIds": ["evt_001"]},
        {"kind": "user_edit", "editCommandIds": ["cmd_001"]},
        {"kind": "policy", "policyRefs": ["policy_001"]},
        {"kind": "inferred"},
    ],
)
def test_accepts_kind_specific_provenance(provenance):
    assert StepProvenance.model_validate(provenance).kind.value == provenance["kind"]


@pytest.mark.parametrize(
    "provenance",
    [
        {"kind": "observed"},
        {"kind": "observed", "evidenceActionIds": [""]},
        {"kind": "observed", "evidenceActionIds": ["act_001"], "policyRefs": ["p_1"]},
        {"kind": "user_edit"},
        {"kind": "user_edit", "editCommandIds": [""]},
        {"kind": "user_edit", "editCommandIds": ["cmd_1"], "evidenceRefIds": ["evt_1"]},
        {"kind": "policy"},
        {"kind": "policy", "policyRefs": [""]},
        {"kind": "policy", "policyRefs": ["p_1"], "editCommandIds": ["cmd_1"]},
        {"kind": "inferred", "evidenceActionIds": ["act_001"]},
        {"kind": "inferred", "editCommandIds": ["cmd_001"]},
        {"kind": "inferred", "policyRefs": ["policy_001"]},
    ],
)
def test_rejects_wrong_reference_family_for_provenance_kind(provenance):
    with pytest.raises(ValidationError, match="provenance"):
        StepProvenance.model_validate(provenance)


def test_rejects_confirmable_draft_with_blocker(valid_draft_payload):
    valid_draft_payload["readiness"] = {
        "status": "confirmable",
        "issues": [{"issueId": "issue_1", "severity": "blocking", "message": "Missing target"}],
    }
    with pytest.raises(ValidationError, match="blocking issue"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_rejects_confirmable_draft_with_unresolved_required_field(valid_draft_payload):
    valid_draft_payload["steps"][1]["config"][0]["value"] = None
    with pytest.raises(ValidationError, match="unresolved required field"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_draft_valid_explicitly_represents_unresolved_configuration(valid_draft_payload):
    valid_draft_payload["steps"][1]["config"][0]["value"] = None
    valid_draft_payload["readiness"] = {
        "status": "draft_valid",
        "issues": [
            {
                "issueId": "issue_sheet",
                "severity": "blocking",
                "message": "Choose a target sheet.",
                "stepId": "step_write",
                "fieldPath": "sheetName",
            }
        ],
    }
    assert WorkflowDraft.model_validate(valid_draft_payload).readiness.status == "draft_valid"


def test_draft_valid_rejects_unresolved_required_field_without_matching_blocker(
    valid_draft_payload,
):
    valid_draft_payload["steps"][1]["config"][0]["value"] = None
    valid_draft_payload["readiness"] = {"status": "draft_valid", "issues": []}
    with pytest.raises(ValidationError, match="matching blocking readiness issue"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_configuration_issue_requires_step_and_field_path(valid_draft_payload):
    valid_draft_payload["readiness"] = {
        "status": "draft_valid",
        "issues": [
            {
                "issueId": "issue_sheet",
                "severity": "blocking",
                "message": "Choose a target sheet.",
                "fieldPath": "sheetName",
            }
        ],
    }
    with pytest.raises(ValidationError, match="configuration issue"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_confirmable_step_requires_authoritative_provenance(valid_draft_payload):
    valid_draft_payload["steps"][1]["provenance"] = [{"kind": "inferred"}]
    with pytest.raises(ValidationError, match="authoritative provenance"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_draft_rejects_secret_shaped_nested_content(valid_draft_payload):
    valid_draft_payload["steps"][1]["config"][0]["value"] = {
        "accessToken": "oauth-token-value"
    }
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        WorkflowDraft.model_validate(valid_draft_payload)


@pytest.mark.parametrize(
    ("revision", "parent_revision"),
    [(1, 1), (2, None), (3, 1)],
)
def test_rejects_invalid_draft_revision_lineage(valid_draft_payload, revision, parent_revision):
    valid_draft_payload["revision"] = revision
    valid_draft_payload["parentRevision"] = parent_revision
    with pytest.raises(ValidationError, match="parentRevision"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_edit_request_targets_exact_base_revision():
    edit = WorkflowEditRequest.model_validate({
        "schemaVersion": "2.0.0",
        "commandId": "cmd_001",
        "draftId": "draft_001",
        "baseRevision": 2,
        "command": "Change the target sheet to Archive",
        "selectedStepId": "step_write",
        "selectedFieldPath": "sheetName",
    })
    assert edit.base_revision == 2
    with pytest.raises(ValidationError):
        WorkflowEditRequest.model_validate({
            "schemaVersion": "2.0.0",
            "commandId": "cmd_002",
            "draftId": "draft_001",
            "baseRevision": 0,
            "command": "Change the target sheet",
        })


def test_edit_request_rejects_secret_in_command():
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        WorkflowEditRequest.model_validate({
            "schemaVersion": "2.0.0",
            "commandId": "cmd_001",
            "draftId": "draft_001",
            "baseRevision": 1,
            "command": "Bearer abcdefghijklmnop",
        })


def test_confirmation_hashes_exact_revision(valid_draft_payload):
    draft = WorkflowDraft.model_validate(valid_draft_payload)
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_001",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "user_001",
        "confirmedAt": "2026-09-10T10:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
    })
    assert confirmation.draft_revision == draft.revision
    assert len(confirmation.draft_content_hash) == 64


def test_confirmation_rejects_malformed_draft_hash():
    with pytest.raises(ValidationError):
        WorkflowConfirmation.model_validate({
            "schemaVersion": "2.0.0",
            "confirmationId": "confirm_001",
            "draftId": "draft_001",
            "draftRevision": 1,
            "draftContentHash": "not-a-sha256",
            "actorId": "user_001",
            "confirmedAt": "2026-09-10T10:00:00Z",
            "catalogVersion": "catalog-2026-09-10",
            "policyVersion": "policy-2026-09-10",
        })


def test_workflow_draft_hash_uses_exact_canonical_model_json(valid_draft_payload):
    assert workflow_draft_hash(WorkflowDraft.model_validate(valid_draft_payload)) == (
        EXPECTED_DRAFT_HASH
    )


def test_interaction_packet_hash_uses_exact_canonical_model_json():
    fixture = Path(__file__).parents[2] / "fixtures/gmail-to-sheets/interaction-packet.json"
    packet = InteractionPacket.model_validate_json(fixture.read_text())
    assert interaction_packet_hash(packet) == EXPECTED_PACKET_HASH


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (lambda value: value["businessPhases"][1].update(sequence=3), "contiguous"),
        (lambda value: value["steps"][1].update(sequence=3), "contiguous"),
        (
            lambda value: value["businessPhases"][1].update(
                businessPhaseId="phase_approval"
            ),
            "duplicate businessPhaseId",
        ),
        (lambda value: value["steps"][1].update(stepId="step_approval"), "duplicate stepId"),
        (
            lambda value: value["businessPhases"][0].update(stepIds=["step_missing"]),
            "unknown stepId",
        ),
        (
            lambda value: value["steps"][1].update(
                dependsOn=[{"stepId": "step_missing"}]
            ),
            "unknown dependency",
        ),
        (
            lambda value: value["steps"][1]["dependsOn"][0].update(
                requiredOutcome="timed_out"
            ),
            "upstream outcome",
        ),
        (
            lambda value: value["steps"][0].update(
                dependsOn=[{"stepId": "step_write"}]
            ),
            "cycle",
        ),
        (lambda value: value["steps"][1]["config"][0].update(value=None), "unresolved"),
        (
            lambda value: value["steps"][1].update(provenance=[{"kind": "inferred"}]),
            "authoritative provenance",
        ),
        (lambda value: value["steps"][0].update(outcomes=[]), "control step"),
        (
            lambda value: value["steps"][1]["config"].append(
                deepcopy(value["steps"][1]["config"][0])
            ),
            "duplicate configured fieldPath",
        ),
    ],
)
def test_confirmed_ir_direct_parse_rejects_invalid_graph(valid_ir_payload, mutation, match):
    mutation(valid_ir_payload)

    with pytest.raises(ValidationError, match=match):
        ConfirmedWorkflowIR.model_validate(valid_ir_payload)


def test_confirmed_ir_direct_parse_rejects_secret(valid_ir_payload):
    valid_ir_payload["steps"][1]["config"][0]["value"] = {
        "accessToken": "oauth-token-value"
    }

    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ConfirmedWorkflowIR.model_validate(valid_ir_payload)


@pytest.mark.parametrize("field", ["revision", "draftRevision"])
def test_confirmed_ir_direct_parse_rejects_nonpositive_revision(valid_ir_payload, field):
    if field == "revision":
        valid_ir_payload[field] = 0
    else:
        valid_ir_payload["source"][field] = 0

    with pytest.raises(ValidationError):
        ConfirmedWorkflowIR.model_validate(valid_ir_payload)


def test_confirmation_link_direct_parse_rejects_nonpositive_revision():
    with pytest.raises(ValidationError):
        FinalizedConfirmationLink.model_validate({
            "confirmationId": "confirm_001",
            "workflowId": "wf_001",
            "workflowRevision": 0,
            "confirmedIrHash": "0" * 64,
        })


def test_confirmed_ir_direct_parse_rejects_revision_lineage_mismatch(valid_ir_payload):
    valid_ir_payload["revision"] = 2

    with pytest.raises(ValidationError, match="revision does not match source"):
        ConfirmedWorkflowIR.model_validate(valid_ir_payload)


def test_confirmed_ir_direct_parse_rejects_workflow_identity_mismatch(valid_ir_payload):
    valid_ir_payload["workflowId"] = "wf_forged"

    with pytest.raises(ValidationError, match="workflow ID does not match draft"):
        ConfirmedWorkflowIR.model_validate(valid_ir_payload)


@pytest.mark.parametrize(
    ("field", "forged_value"),
    [
        ("confirmationId", "confirm_forged"),
        ("workflowId", "wf_forged"),
        ("workflowRevision", 2),
        ("confirmedIrHash", "0" * 64),
    ],
)
def test_finalization_result_direct_parse_rejects_forged_link(
    valid_ir_payload, field, forged_value
):
    ir = ConfirmedWorkflowIR.model_validate(valid_ir_payload)
    link = {
        "confirmationId": ir.source.confirmation_id,
        "workflowId": ir.workflow_id,
        "workflowRevision": ir.revision,
        "confirmedIrHash": confirmed_ir_hash(ir),
    }
    link[field] = forged_value

    with pytest.raises(ValidationError, match="confirmation link does not match IR"):
        FinalizationResult.model_validate({"ir": valid_ir_payload, "confirmationLink": link})


def test_workflow_draft_contracts_are_publicly_exported():
    assert contracts_package.WorkflowDraft is WorkflowDraft
    assert contracts_package.WorkflowEditRequest is WorkflowEditRequest
    assert contracts_package.WorkflowConfirmation is WorkflowConfirmation


def test_confirmed_workflow_contracts_are_publicly_exported():
    assert contracts_package.ConfirmedIrSource is ConfirmedIrSource
    assert contracts_package.ConfirmedIrStep is ConfirmedIrStep
    assert contracts_package.ConfirmedWorkflowIR is ConfirmedWorkflowIR
    assert contracts_package.FinalizedConfirmationLink is FinalizedConfirmationLink
    assert contracts_package.FinalizationResult is FinalizationResult
    assert contracts_package.confirmed_ir_hash is confirmed_ir_hash


BASELINE_PROHIBITED_NODE_TYPES = [
    "n8n-nodes-base.code",
    "n8n-nodes-base.executeCommand",
    "n8n-nodes-base.httpRequest",
    "n8n-nodes-base.googleSheets",
    "n8n-nodes-base.gmail",
    "n8n-nodes-base.slack",
    "n8n-nodes-base.dataTable",
    "n8n-nodes-base.executeWorkflow",
    "n8n-nodes-base.webhook",
]

VALID_PROFILE_PAYLOAD = {
    "schemaVersion": "2.0.0",
    "profileId": "n8n-2-38-7-policy-v1",
    "profileVersion": "1.0.0",
    "runtime": "n8n",
    "runtimeVersion": "2.38.7",
    "knownNodeVersions": {"n8n-nodes-base.set": [3.5]},
    "supportedCredentialTypes": ["gmailOAuth2"],
    "requiredWorkflowFields": [
        "name",
        "nodes",
        "active",
        "pinData",
        "settings",
        "nodeGroups",
        "connections",
    ],
    "prohibitedNodeTypes": BASELINE_PROHIBITED_NODE_TYPES,
    "prohibitedOperations": [],
    "prohibitedPolicyVersion": "1.0.0",
    "metadataVersion": "n8n-2.38.7-mcp-server-0.1.0",
}

SAFE_WORKFLOW_PAYLOAD = {
    "name": "Credential-free draft",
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
    "connections": {"Set values": {"main": [], "ai_languageModel": []}},
}

VALID_PROVENANCE_PAYLOAD = {
    "modelId": "test-model",
    "buildAgentVersion": "1.0.0",
    "promptVersion": "1.0.0",
    "promptHash": "a" * 64,
    "skillVersion": "1.0.0",
    "skillHash": "b" * 64,
    "corpusVersions": ["corpus-2026-09-11"],
    "retrievedSourceIds": ["source_1"],
    "retrievedTemplateIds": [],
    "mcpToolContractVersion": "1.0.0",
    "mcpMetadataVersion": "n8n-2.38.7-mcp-server-0.1.0",
    "targetProfileVersion": "1.0.0",
    "checkerVersion": "1.0.0",
    "prohibitedPolicyVersion": "1.0.0",
    "prohibitedPolicyHash": "c" * 64,
}


@pytest.fixture
def valid_profile_payload():
    return deepcopy(VALID_PROFILE_PAYLOAD)


@pytest.fixture
def valid_build_result_payload():
    return {
        "schemaVersion": "2.0.0",
        "buildId": "build_001",
        "source": {
            "workflowId": "wf_001",
            "workflowRevision": 1,
            "confirmedIrHash": "d" * 64,
            "confirmationId": "confirm_001",
        },
        "status": "IMPORTABLE_DRAFT",
        "workflow": deepcopy(SAFE_WORKFLOW_PAYLOAD),
        "connectionSlots": [],
        "report": {
            "totalIrSteps": 1,
            "implementedSteps": 1,
            "incompleteSteps": 0,
            "unsupportedSteps": 0,
            "steps": [{"irStepId": "step_001", "status": "implemented", "nodeIds": ["set_1"]}],
        },
        "diagnostics": [],
        "provenance": deepcopy(VALID_PROVENANCE_PAYLOAD),
        "importable": True,
        "executable": False,
    }


@pytest.fixture
def valid_failed_result_payload(valid_build_result_payload):
    valid_build_result_payload.update({
        "status": "BUILD_FAILED",
        "workflow": None,
        "report": {
            "totalIrSteps": 1,
            "implementedSteps": 0,
            "incompleteSteps": 1,
            "unsupportedSteps": 0,
            "steps": [{"irStepId": "step_001", "status": "incomplete"}],
        },
        "diagnostics": [
            {"severity": "error", "code": "BUILD_INVALID", "message": "Invalid build"}
        ],
        "importable": False,
    })
    return valid_build_result_payload


def test_runtime_profile_pins_current_export_shape_and_runtime():
    profile = TargetRuntimeProfile.model_validate(VALID_PROFILE_PAYLOAD)

    assert profile.runtime_version == "2.38.7"


@pytest.mark.parametrize("version", ["latest", "^2.38.7", "2.*", "2.38"])
def test_runtime_profile_rejects_non_pinned_runtime_versions(valid_profile_payload, version):
    valid_profile_payload["runtimeVersion"] = version

    with pytest.raises(ValidationError, match="exact runtimeVersion"):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


@pytest.mark.parametrize("version", ["2.38.6", "2.38.8", "3.0.0"])
def test_runtime_profile_rejects_other_exact_runtime_versions(
    valid_profile_payload, version
):
    valid_profile_payload["runtimeVersion"] = version

    with pytest.raises(ValidationError, match="exact runtimeVersion"):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


@pytest.mark.parametrize(
    "prohibited_node_types",
    [[], BASELINE_PROHIBITED_NODE_TYPES[:-1]],
)
def test_runtime_profile_requires_baseline_prohibited_node_types(
    valid_profile_payload, prohibited_node_types
):
    valid_profile_payload["prohibitedNodeTypes"] = prohibited_node_types

    with pytest.raises(ValidationError, match="baseline prohibited node types"):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


def test_runtime_profile_allows_additional_prohibited_node_types(valid_profile_payload):
    valid_profile_payload["prohibitedNodeTypes"].append(
        "n8n-nodes-base.manualTrigger"
    )

    profile = TargetRuntimeProfile.model_validate(valid_profile_payload)

    assert "n8n-nodes-base.manualTrigger" in profile.prohibited_node_types


def test_review_runtime_profile_only_allows_the_gmail_and_sheets_bindings(
    valid_profile_payload,
):
    valid_profile_payload.update({
        "artifactMode": "review",
        "supportedCredentialTypes": [],
        "knownNodeVersions": {
            "n8n-nodes-base.gmailTrigger": [1.4],
            "n8n-nodes-base.gmail": [2.2],
            "n8n-nodes-base.googleSheets": [4.7],
        },
        "prohibitedNodeTypes": [
            node_type
            for node_type in BASELINE_PROHIBITED_NODE_TYPES
            if node_type not in {"n8n-nodes-base.gmail", "n8n-nodes-base.googleSheets"}
        ],
        "reviewNodeBindings": [
            {"capabilityId": "gmail.email_received", "nodeType": "n8n-nodes-base.gmailTrigger"},
            {"capabilityId": "gmail.get_attachment", "nodeType": "n8n-nodes-base.gmail"},
            {
                "capabilityId": "google_sheets.append_rows",
                "nodeType": "n8n-nodes-base.googleSheets",
            },
        ],
    })

    profile = TargetRuntimeProfile.model_validate(valid_profile_payload)

    assert profile.artifact_mode == "review"
    assert {binding.node_type for binding in profile.review_node_bindings} == {
        "n8n-nodes-base.gmailTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.googleSheets",
    }


def test_review_runtime_profile_rejects_credentials(valid_profile_payload):
    valid_profile_payload.update({
        "artifactMode": "review",
        "prohibitedNodeTypes": [
            node_type
            for node_type in BASELINE_PROHIBITED_NODE_TYPES
            if node_type not in {"n8n-nodes-base.gmail", "n8n-nodes-base.googleSheets"}
        ],
        "reviewNodeBindings": [
            {"capabilityId": "gmail.email_received", "nodeType": "n8n-nodes-base.gmailTrigger"},
        ],
    })

    with pytest.raises(ValidationError, match="review profile must not support credentials"):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("knownNodeVersions", {"n8n-nodes-base.set": [3.5, 3.5]}, "duplicate"),
        ("supportedCredentialTypes", ["gmailOAuth2", "gmailOAuth2"], "duplicate"),
        ("requiredWorkflowFields", ["name", "name"], "requiredWorkflowFields"),
        ("prohibitedNodeTypes", ["n8n-nodes-base.code"] * 2, "duplicate"),
        (
            "prohibitedOperations",
            [
                {
                    "ruleId": "rule_1",
                    "nodeType": "n8n-nodes-base.set",
                    "parameterPath": "parameters.keepOnly",
                    "prohibitedValues": [True],
                },
                {
                    "ruleId": "rule_1",
                    "nodeType": "n8n-nodes-base.set",
                    "parameterPath": "parameters.assignments",
                    "prohibitedValues": [False],
                },
            ],
            "duplicate ruleId",
        ),
    ],
)
def test_runtime_profile_rejects_duplicate_metadata(
    valid_profile_payload, field, value, match
):
    valid_profile_payload[field] = value

    with pytest.raises(ValidationError, match=match):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


@pytest.mark.parametrize("field", ["nodeType", "parameterPath"])
def test_runtime_profile_rejects_blank_prohibited_operation_values(
    valid_profile_payload, field
):
    valid_profile_payload["prohibitedOperations"] = [{
        "ruleId": "rule_1",
        "nodeType": "n8n-nodes-base.set",
        "parameterPath": "parameters.keepOnly",
        "prohibitedValues": [True],
    }]
    valid_profile_payload["prohibitedOperations"][0][field] = " "

    with pytest.raises(ValidationError, match="must not be blank"):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


def test_importable_result_requires_inactive_credential_free_workflow(
    valid_build_result_payload,
):
    result = BuildResult.model_validate(valid_build_result_payload)

    assert result.status == "IMPORTABLE_DRAFT"
    assert result.workflow.active is False
    assert result.executable is False


def test_workflow_accepts_main_and_ai_language_model_connection_keys(
    valid_build_result_payload,
):
    result = BuildResult.model_validate(valid_build_result_payload)

    assert set(result.workflow.connections["Set values"]) == {"main", "ai_languageModel"}


def test_importable_result_rejects_implemented_node_id_missing_from_workflow(
    valid_build_result_payload,
):
    valid_build_result_payload["report"]["steps"][0]["nodeIds"] = ["missing_node"]

    with pytest.raises(
        ValidationError, match="implemented report node ID is missing from workflow"
    ):
        BuildResult.model_validate(valid_build_result_payload)


def test_candidate_rejects_active_workflow():
    candidate = {
        "schemaVersion": "2.0.0",
        "workflow": deepcopy(SAFE_WORKFLOW_PAYLOAD),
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
    candidate["workflow"]["active"] = True

    with pytest.raises(ValidationError):
        BuildCandidate.model_validate(candidate)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("credentials", {}),
        ("credentialId", "credential_001"),
        ("n8nCredentialId", "credential_001"),
        ("authorization", "Basic dGVhY2hvbmx5OnRlc3Q="),
    ],
)
def test_candidate_rejects_credential_shaped_workflow_payload(field, value):
    candidate = {
        "schemaVersion": "2.0.0",
        "workflow": deepcopy(SAFE_WORKFLOW_PAYLOAD),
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
    candidate["workflow"]["nodes"][0][field] = value

    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        BuildCandidate.model_validate(candidate)


def test_candidate_rejects_prevalidated_workflow_with_credentials():
    workflow = N8nWorkflowCandidate.model_validate(deepcopy(SAFE_WORKFLOW_PAYLOAD))
    workflow.nodes[0]["credentials"] = {}

    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        BuildCandidate.model_validate({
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
        })


@pytest.mark.parametrize(
    ("field", "value"),
    [("meta", {"token": "not-allowed"}), ("tags", ["Bearer abcdefghijklmnop"])],
)
def test_direct_candidate_construction_rejects_secret_content(field, value):
    payload = deepcopy(SAFE_WORKFLOW_PAYLOAD)
    payload[field] = value

    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        N8nWorkflowCandidate(**payload)


def test_result_rejects_prevalidated_diagnostic_with_secret(valid_build_result_payload):
    valid_build_result_payload["diagnostics"] = [BuildDiagnostic(
        severity="warning",
        code="MODEL_WARNING",
        message="Bearer abcdefghijklmnop",
    )]

    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        BuildResult.model_validate(valid_build_result_payload)


def test_candidate_allows_ordinary_authentication_configuration():
    candidate = {
        "schemaVersion": "2.0.0",
        "workflow": deepcopy(SAFE_WORKFLOW_PAYLOAD),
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
    candidate["workflow"]["nodes"][0]["parameters"]["authentication"] = "none"

    assert BuildCandidate.model_validate(candidate).workflow.name == "Credential-free draft"


def test_implementation_report_rejects_implemented_step_without_node_ids():
    with pytest.raises(ValidationError, match="implemented report step must contain a node ID"):
        ImplementationReport.model_validate({
            "totalIrSteps": 1,
            "implementedSteps": 1,
            "incompleteSteps": 0,
            "unsupportedSteps": 0,
            "steps": [{"irStepId": "step_001", "status": "implemented"}],
        })


@pytest.mark.parametrize("status", ["incomplete", "unsupported"])
def test_implementation_report_allows_empty_node_ids_for_nonimplemented_steps(status):
    report = ImplementationReport.model_validate({
        "totalIrSteps": 1,
        "implementedSteps": 0,
        "incompleteSteps": int(status == "incomplete"),
        "unsupportedSteps": int(status == "unsupported"),
        "steps": [{"irStepId": "step_001", "status": status}],
    })

    assert report.steps[0].node_ids == []


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (
            lambda value: value["report"].update(
                steps=[
                    {"irStepId": "step_001", "status": "implemented"},
                    {"irStepId": "step_001", "status": "incomplete"},
                ],
                totalIrSteps=2,
                implementedSteps=1,
                incompleteSteps=1,
            ),
            "duplicate irStepId",
        ),
        (lambda value: value["report"].update(implementedSteps=99), "implementation counts"),
        (lambda value: value.update(workflow=None), "IMPORTABLE_DRAFT"),
    ],
)
def test_importable_result_rejects_invalid_report_or_workflow(
    valid_build_result_payload, mutation, match
):
    mutation(valid_build_result_payload)

    with pytest.raises(ValidationError, match=match):
        BuildResult.model_validate(valid_build_result_payload)


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (lambda value: value.update(workflow=deepcopy(SAFE_WORKFLOW_PAYLOAD)), "BUILD_FAILED"),
        (lambda value: value.update(diagnostics=[]), "error diagnostic"),
    ],
)
def test_failed_result_rejects_workflow_or_missing_error_diagnostic(
    valid_failed_result_payload, mutation, match
):
    mutation(valid_failed_result_payload)

    with pytest.raises(ValidationError, match=match):
        BuildResult.model_validate(valid_failed_result_payload)


def test_build_context_requires_backend_corpus_version():
    with pytest.raises(ValidationError):
        BuildContext.model_validate({})


def test_build_contracts_are_publicly_exported():
    assert contracts_package.BuildCandidate is BuildCandidate
    assert contracts_package.BuildDiagnostic is BuildDiagnostic
    assert contracts_package.BuildResult is BuildResult
    assert contracts_package.ImplementationReport is ImplementationReport
    assert contracts_package.TargetRuntimeProfile is TargetRuntimeProfile


class FakeReadOnlyN8nMcpPort:
    metadata_version = "n8n-2.38.7-mcp-server-0.1.0"

    def __init__(self):
        self.requests: list[str] = []
        self.nodes = [
            contracts_package.NodeDefinition(
                nodeType="n8n-nodes-base.noOp",
                versions=[1],
                displayName="No Operation",
                group=["transform"],
                properties=[],
            )
        ]
        self.catalog = contracts_package.NodeCatalog(
            runtimeVersion="2.38.7", catalogHash="a" * 64, nodeCount=len(self.nodes)
        )

    def search_nodes(self, query: str):
        query = query.casefold()
        return [
            node
            for node in self.nodes
            if query in node.node_type.casefold()
            or query in node.display_name.casefold()
            or any(query in group.casefold() for group in node.group)
        ]

    def get_node_definition(self, node_type: str):
        return next(node for node in self.nodes if node.node_type == node_type)

    def validate_node(self, node_json: str) -> NodeValidationResult:
        self.requests.append(node_json)
        return NodeValidationResult(
            valid=True, errors=[], warnings=[], summary="Node is valid"
        )

    def validate_workflow(self, workflow_json: str) -> WorkflowValidationResult:
        self.requests.append(workflow_json)
        return WorkflowValidationResult(
            valid=True,
            errors=[],
            warnings=[],
            nodeCount=1,
            triggerCount=0,
            summary="Workflow is valid",
        )

    def check_expressions(self, candidate_json: str) -> ExpressionCheckResult:
        self.requests.append(candidate_json)
        return ExpressionCheckResult(
            valid=True,
            expressionCount=0,
            issues=[],
            expressions=[],
            summary="Expressions are valid",
        )


def test_read_only_mcp_port_accepts_advertised_results_and_strings():
    port: ReadOnlyN8nMcpPort = FakeReadOnlyN8nMcpPort()

    assert port.validate_node('{"name":"Set values"}').valid
    assert port.validate_workflow('{"active":false}').node_count == 1
    assert port.check_expressions('{"workflow":{}}').expression_count == 0
    assert port.requests == [
        '{"name":"Set values"}',
        '{"active":false}',
        '{"workflow":{}}',
    ]


def test_fake_read_only_mcp_port_provides_discovery_metadata_and_node_definitions():
    port: ReadOnlyN8nMcpPort = FakeReadOnlyN8nMcpPort()

    assert port.catalog.node_count == 1
    assert [node.node_type for node in port.search_nodes("no operation")] == [
        "n8n-nodes-base.noOp"
    ]
    assert port.get_node_definition("n8n-nodes-base.noOp").display_name == "No Operation"


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (NodeValidationResult, {"valid": True, "errors": [], "warnings": []}),
        (
            WorkflowValidationResult,
            {"valid": True, "errors": [], "warnings": [], "nodeCount": 1},
        ),
        (
            ExpressionCheckResult,
            {"valid": True, "expressionCount": 0, "issues": [], "expressions": []},
        ),
    ],
)
def test_mcp_result_models_reject_incomplete_advertised_shapes(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_read_only_mcp_port_has_no_generic_or_mutating_methods():
    assert {
        name for name in ReadOnlyN8nMcpPort.__dict__ if not name.startswith("_")
    } == {
        "metadata_version",
        "catalog",
        "search_nodes",
        "get_node_definition",
        "validate_node",
        "validate_workflow",
        "check_expressions",
    }
