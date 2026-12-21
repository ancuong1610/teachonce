import hashlib
import json
from copy import deepcopy

import pytest

from teachonce_ai.adapters.openrouter import OpenRouterAdapterError
from teachonce_ai.contracts.interaction_packet import InteractionPacket
from teachonce_ai.contracts.workflow_draft import (
    DraftReadiness,
    ReadinessIssue,
    StepProvenance,
    WorkflowConfirmation,
    WorkflowDraft,
    WorkflowDraftContent,
    WorkflowEditRequest,
    workflow_draft_hash,
)
from teachonce_ai.contracts.workflow_ir_v2 import confirmed_ir_hash
from teachonce_ai.plan import (
    PlanContextLimitError,
    PlanModelError,
    PlanService,
    finalize_workflow,
)
from teachonce_ai.ports import (
    CapabilityCatalogSnapshot,
    CapabilityDefinition,
    PlanningPolicyRule,
    PlanningPolicySnapshot,
    RetrievedSource,
)

CONTENT = {
    "goal": "Read approved report rows",
    "summary": "Read rows from the report.",
    "businessPhases": [
        {
            "businessPhaseId": "phase_read",
            "sequence": 1,
            "name": "Read rows",
            "stepIds": ["step_read"],
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }
    ],
    "steps": [
        {
            "stepId": "step_read",
            "sequence": 1,
            "name": "Read report rows",
            "description": "Read the approved report rows.",
            "kind": "read",
            "capability": "report.read",
            "capabilityVersion": "1.0.0",
            "outcomes": [],
            "dependsOn": [],
            "connectionRef": "conn_report",
            "config": [],
            "inputMapping": [],
            "provenance": [{"kind": "observed", "evidenceRefIds": ["evt_001"]}],
        }
    ],
    "assumptions": [],
    "alternatives": [],
    "unsupportedOperations": [],
    "risks": [],
    "readiness": {"status": "confirmable", "issues": []},
    "errorPolicy": {"mode": "stop", "notifyOwner": True, "maxAttempts": 0},
}


class RecordingModel:
    model_id = "test-model"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def generate(self, request, *, max_output_tokens):
        self.requests.append({"payload": request, "maxOutputTokens": max_output_tokens})
        index = min(len(self.requests) - 1, len(self.responses) - 1)
        return self.responses[index]


class FakeRetrieval:
    def __init__(self, sources=()):
        self.sources = list(sources)
        self.requests = []

    def search(self, query, *, corpus_version, limit):
        self.requests.append({"query": query, "corpusVersion": corpus_version, "limit": limit})
        return self.sources


@pytest.fixture
def packet_payload():
    return {
        "schemaVersion": "1.0.0",
        "packetId": "pkt_001",
        "session": {
            "sessionId": "session_001",
            "taskName": "Read report rows",
            "locale": "en-US",
            "timezone": "UTC",
            "startedAt": "2026-09-10T10:00:00Z",
            "finishedAt": "2026-09-10T10:01:00Z",
        },
        "recordingPhases": [
            {
                "phaseId": "recording_phase_001",
                "revision": 1,
                "segmentId": "segment_001",
                "replacesRevision": None,
                "sequence": 1,
                "status": "active",
            }
        ],
        "actions": [
            {
                "actionId": "act_001",
                "phaseId": "recording_phase_001",
                "phaseRevision": 1,
                "sequence": 1,
                "observedAt": "2026-09-10T10:00:10Z",
                "kind": "click",
                "application": {
                    "name": "reports",
                    "url": "https://example.test/reports",
                    "pageTitle": "Reports",
                },
                "target": None,
                "input": None,
                "result": {
                    "urlChanged": False,
                    "pageTitleChanged": False,
                    "downloadRef": None,
                },
                "evidenceRefs": ["evt_001"],
                "confidence": 1,
                "warnings": [],
            }
        ],
        "captures": [],
        "userAnnotations": [],
        "privacy": {
            "reviewedByUser": True,
            "credentialsIncluded": False,
            "allowedForAI": True,
        },
        "integrity": {
            "phaseCount": 1,
            "actionCount": 1,
            "allPhasesClosed": True,
            "errors": [],
            "warnings": [],
        },
    }


@pytest.fixture
def packet(packet_payload):
    return InteractionPacket.model_validate(packet_payload)


def test_packet_can_be_sent_to_plan_agent_when_not_reviewed_by_user(packet_payload):
    packet_payload["privacy"]["reviewedByUser"] = False

    packet = InteractionPacket.model_validate(packet_payload)

    assert packet.privacy.reviewed_by_user is False


def test_packet_privacy_rejects_credentials_before_planning(packet_payload):
    packet_payload["privacy"]["credentialsIncluded"] = True

    with pytest.raises(ValueError, match="packet includes credentials"):
        InteractionPacket.model_validate(packet_payload)


@pytest.fixture
def catalog():
    return CapabilityCatalogSnapshot.model_validate({
        "catalogVersion": "catalog-1",
        "capabilities": [
            {
                "capabilityId": "report.read",
                "version": "1.0.0",
                "risk": "read",
            }
        ],
    })


@pytest.fixture
def policy():
    return PlanningPolicySnapshot.model_validate({
        "policyVersion": "policy-1",
        "rules": [{"policyId": "policy_read", "instruction": "Read only."}],
    })


@pytest.fixture
def draft(packet, catalog, policy):
    return WorkflowDraft.model_validate({
        **deepcopy(CONTENT),
        "schemaVersion": "2.0.0",
        "draftId": "draft_001",
        "revision": 1,
        "parentRevision": None,
        "sourcePacketId": packet.packet_id,
        "sourcePacketHash": hashlib.sha256(
            json.dumps(
                packet.model_dump(mode="json", by_alias=True, exclude_none=False),
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
        "catalogVersion": catalog.catalog_version,
        "policyVersion": policy.policy_version,
    })


def edit_for(draft, **updates):
    payload = {
        "schemaVersion": "2.0.0",
        "commandId": "cmd_001",
        "draftId": draft.draft_id,
        "baseRevision": draft.revision,
        "command": "Use the archived report",
        "selectedStepId": "step_read",
        "selectedFieldPath": "config.report",
    }
    payload.update(updates)
    return WorkflowEditRequest.model_validate(payload)


@pytest.fixture
def valid_confirmation_payload(draft):
    return {
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_001",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "user_001",
        "confirmedAt": "2026-09-10T10:02:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
    }


@pytest.fixture
def valid_confirmation(valid_confirmation_payload):
    return WorkflowConfirmation.model_validate(valid_confirmation_payload)


def test_finalizes_exact_confirmed_revision(draft, valid_confirmation):
    result = finalize_workflow(draft, valid_confirmation)
    ir = result.ir

    assert ir.ir_version == "2.0.0"
    assert (ir.workflow_id, ir.revision, ir.status) == ("wf_001", 1, "confirmed")
    assert ir.source.model_dump(mode="json", by_alias=True) == {
        "sourcePacketId": draft.source_packet_id,
        "sourcePacketHash": draft.source_packet_hash,
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": valid_confirmation.draft_content_hash,
        "confirmationId": valid_confirmation.confirmation_id,
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
    }
    assert (ir.goal, ir.summary) == (draft.goal, draft.summary)
    assert [item.model_dump(mode="json", by_alias=True) for item in ir.business_phases] == [
        item.model_dump(mode="json", by_alias=True) for item in draft.business_phases
    ]
    assert [item.model_dump(mode="json", by_alias=True) for item in ir.steps] == [
        item.model_dump(mode="json", by_alias=True) for item in draft.steps
    ]
    assert ir.assumptions == draft.assumptions
    assert ir.alternatives == draft.alternatives
    assert ir.unsupported_operations == draft.unsupported_operations
    assert ir.risks == draft.risks
    assert ir.error_policy == draft.error_policy
    assert result.confirmation_link.model_dump(mode="json", by_alias=True) == {
        "confirmationId": valid_confirmation.confirmation_id,
        "workflowId": ir.workflow_id,
        "workflowRevision": draft.revision,
        "confirmedIrHash": confirmed_ir_hash(ir),
    }


def test_finalizes_needs_review_draft_with_accepted_technical_capability_issue(
    draft, valid_confirmation_payload
):
    draft = draft.model_copy(update={
        "readiness": DraftReadiness(
            status="needs_review",
            issues=[ReadinessIssue(
                issue_id="TECHNICAL_CAPABILITY_REVIEW",
                severity="blocking",
                message="CSV extraction is an inferred technical dependency.",
            )],
        ),
    })
    valid_confirmation_payload.update({
        "draftContentHash": workflow_draft_hash(draft),
        "acceptedIssueCodes": ["TECHNICAL_CAPABILITY_REVIEW"],
    })

    result = finalize_workflow(
        draft, WorkflowConfirmation.model_validate(valid_confirmation_payload)
    )

    assert result.ir.status == "confirmed"


def test_rejects_needs_review_draft_without_issue_acceptance(
    draft, valid_confirmation_payload
):
    draft = draft.model_copy(update={
        "readiness": DraftReadiness(
            status="needs_review",
            issues=[ReadinessIssue(
                issue_id="TECHNICAL_CAPABILITY_REVIEW",
                severity="blocking",
                message="CSV extraction is an inferred technical dependency.",
            )],
        ),
    })
    valid_confirmation_payload["draftContentHash"] = workflow_draft_hash(draft)

    with pytest.raises(ValueError, match="draft is not confirmable"):
        finalize_workflow(
            draft, WorkflowConfirmation.model_validate(valid_confirmation_payload)
        )


def test_rejects_unallowlisted_review_issue_even_when_accepted(
    draft, valid_confirmation_payload
):
    draft = draft.model_copy(update={
        "readiness": DraftReadiness(
            status="needs_review",
            issues=[ReadinessIssue(
                issue_id="SECURITY_REVIEW",
                severity="blocking",
                message="Security review is unresolved.",
            )],
        ),
    })
    valid_confirmation_payload.update({
        "draftContentHash": workflow_draft_hash(draft),
        "acceptedIssueCodes": ["SECURITY_REVIEW"],
    })

    with pytest.raises(ValueError, match="issue acceptance is not allowed"):
        finalize_workflow(
            draft, WorkflowConfirmation.model_validate(valid_confirmation_payload)
        )


def test_finalized_ir_preserves_declared_runtime_binding(
    draft, valid_confirmation, catalog
):
    payload = draft.model_dump(mode="json", by_alias=True)
    payload["steps"] = [
        {
            **payload["steps"][0],
            "stepId": "step_trigger",
            "sequence": 1,
            "capability": "report.trigger",
            "capabilityVersion": "1.0.0",
        },
        {
            **payload["steps"][0],
            "stepId": "step_consume",
            "sequence": 2,
            "capability": "report.consume",
            "capabilityVersion": "1.0.0",
            "inputMapping": [{
                "targetInput": "messageId",
                "sourceStepId": "step_trigger",
                "sourceOutput": "messageId",
                "provenance": [{"kind": "observed", "evidenceRefIds": ["evt_001"]}],
            }],
        },
    ]
    payload["businessPhases"][0]["stepIds"] = ["step_trigger", "step_consume"]
    bound_draft = WorkflowDraft.model_validate(payload)
    confirmation = valid_confirmation.model_copy(update={
        "draft_content_hash": workflow_draft_hash(bound_draft),
    })

    result = finalize_workflow(bound_draft, confirmation)

    assert result.ir.steps[1].input_mapping[0].source_step_id == "step_trigger"
    assert result.ir.steps[1].input_mapping[0].source_output == "messageId"


def test_finalized_ir_preserves_unresolved_runtime_binding(
    draft, valid_confirmation
):
    payload = draft.model_dump(mode="json", by_alias=True)
    payload["steps"][0]["inputMapping"] = [{
        "targetInput": "messageId",
        "unresolved": True,
        "provenance": [{"kind": "observed", "evidenceRefIds": ["evt_001"]}],
    }]
    unresolved_draft = WorkflowDraft.model_validate(payload)
    confirmation = valid_confirmation.model_copy(update={
        "draft_content_hash": workflow_draft_hash(unresolved_draft),
    })

    result = finalize_workflow(unresolved_draft, confirmation)

    assert result.ir.steps[0].input_mapping[0].unresolved is True


@pytest.mark.parametrize(
    "field", ["draftId", "draftRevision", "draftContentHash", "catalogVersion", "policyVersion"]
)
def test_rejects_confirmation_mismatch(draft, valid_confirmation_payload, field):
    valid_confirmation_payload[field] = (
        99 if field == "draftRevision" else "0" * 64 if field.endswith("Hash") else "mismatch"
    )
    confirmation = WorkflowConfirmation.model_validate(valid_confirmation_payload)

    with pytest.raises(ValueError, match="confirmation does not match draft"):
        finalize_workflow(draft, confirmation)


@pytest.mark.parametrize("blocking", [False, True])
def test_rejects_non_confirmable_draft(draft, valid_confirmation, blocking):
    issues = (
        [ReadinessIssue(issue_id="issue_1", severity="blocking", message="Not ready")]
        if blocking
        else []
    )
    draft = draft.model_copy(
        update={"readiness": DraftReadiness(status="draft_valid", issues=issues)}
    )
    valid_confirmation = valid_confirmation.model_copy(
        update={"draft_content_hash": workflow_draft_hash(draft)}
    )

    with pytest.raises(ValueError, match="draft is not confirmable"):
        finalize_workflow(draft, valid_confirmation)


@pytest.mark.parametrize("step_index", [0])
def test_rejects_step_without_authoritative_provenance(
    draft, valid_confirmation, step_index
):
    draft = draft.model_copy(deep=True)
    draft.steps[step_index].provenance = [StepProvenance(kind="inferred")]
    valid_confirmation = valid_confirmation.model_copy(
        update={"draft_content_hash": workflow_draft_hash(draft)}
    )

    with pytest.raises(ValueError, match="authoritative provenance"):
        finalize_workflow(draft, valid_confirmation)


def call_plan(model, retrieval, packet, catalog, policy):
    return PlanService(model=model, retrieval=retrieval).plan(
        packet,
        draft_id="draft_001",
        approved_action_ids=["act_001"],
        approved_evidence_refs=["evt_001"],
        catalog=catalog,
        policy=policy,
        corpus_version="corpus-1",
    )


def test_plan_sends_only_bounded_context_and_injects_authoritative_fields(
    packet, catalog, policy
):
    source = RetrievedSource.model_validate({
        "sourceId": "doc_001",
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-1",
        "content": "Read node documentation",
    })
    model = RecordingModel(deepcopy(CONTENT))
    retrieval = FakeRetrieval([source])

    result = call_plan(model, retrieval, packet, catalog, policy)

    expected_hash = "54af52eaa4863640d40e12cc40da6a7f07fd561ad24e0880c25417444ab03573"
    assert (result.draft_id, result.revision, result.parent_revision) == ("draft_001", 1, None)
    assert (result.source_packet_id, result.source_packet_hash) == (packet.packet_id, expected_hash)
    assert (result.catalog_version, result.policy_version) == ("catalog-1", "policy-1")
    request = model.requests[0]["payload"]
    assert set(request) == {
        "packet",
        "approvedActionIds",
        "approvedEvidenceRefs",
        "catalog",
        "policy",
        "retrievedSources",
        "outputInstructions",
        "outputSchema",
        "allowedActionIds",
        "allowedEvidenceRefs",
        "observedApplications",
    }
    assert "Return only a JSON object matching outputSchema." in request["outputInstructions"]
    assert "observed provenance" in request["outputInstructions"]
    assert "only when the input packet or policy explicitly requires it" in request[
        "outputInstructions"
    ]
    assert request["outputSchema"]["additionalProperties"] is False
    assert model.requests[0]["maxOutputTokens"] == 8_000
    assert retrieval.requests == [
        {"query": "Read report rows", "corpusVersion": "corpus-1", "limit": 20}
    ]


def test_revise_sends_current_state_not_conversation_history(
    draft, packet, catalog, policy
):
    revised = deepcopy(CONTENT)
    revised["summary"] = "Read rows from the archived report."
    revised["steps"][0]["provenance"] = [
        {"kind": "user_edit", "editCommandIds": ["cmd_001"]}
    ]
    model = RecordingModel(revised)
    retrieval = FakeRetrieval()

    result = PlanService(model=model, retrieval=retrieval).revise(
        draft,
        edit_for(draft),
        packet=packet,
        approved_action_ids=["act_001"],
        approved_evidence_refs=["evt_001"],
        catalog=catalog,
        policy=policy,
        corpus_version="corpus-1",
    )

    request = model.requests[0]["payload"]
    assert result.summary == "Read rows from the archived report."
    assert (result.draft_id, result.revision, result.parent_revision) == ("draft_001", 2, 1)
    assert result.source_packet_hash == draft.source_packet_hash
    assert "conversationHistory" not in request
    assert request["currentDraft"]["draftId"] == draft.draft_id
    assert request["currentCommand"] == {
        "commandId": "cmd_001",
        "command": "Use the archived report",
        "selectedStepId": "step_read",
        "selectedFieldPath": "config.report",
    }
    assert "packet" not in request
    assert request["outputSchema"]["title"] == "WorkflowDraftContent"


@pytest.mark.parametrize(
    "updates",
    [{"draftId": "draft_other"}, {"baseRevision": 2}],
)
def test_revise_rejects_mismatched_edit_target_before_calls(
    updates, draft, packet, catalog, policy
):
    model = RecordingModel(deepcopy(CONTENT))
    retrieval = FakeRetrieval()

    with pytest.raises(ValueError, match="draft|revision"):
        PlanService(model=model, retrieval=retrieval).revise(
            draft,
            edit_for(draft, **updates),
            packet=packet,
            approved_action_ids=["act_001"],
            approved_evidence_refs=["evt_001"],
            catalog=catalog,
            policy=policy,
            corpus_version="corpus-1",
        )

    assert not retrieval.requests
    assert not model.requests


@pytest.mark.parametrize("drift", ["catalog", "policy"])
def test_revise_rejects_snapshot_drift_before_calls(
    drift, draft, packet, catalog, policy
):
    if drift == "catalog":
        catalog = catalog.model_copy(update={"catalog_version": "catalog-2"})
    else:
        policy = policy.model_copy(update={"policy_version": "policy-2"})
    model = RecordingModel(deepcopy(CONTENT))
    retrieval = FakeRetrieval()

    with pytest.raises(ValueError, match="drift"):
        PlanService(model=model, retrieval=retrieval).revise(
            draft,
            edit_for(draft),
            packet=packet,
            approved_action_ids=["act_001"],
            approved_evidence_refs=["evt_001"],
            catalog=catalog,
            policy=policy,
            corpus_version="corpus-1",
        )

    assert not retrieval.requests
    assert not model.requests


def test_retries_once_with_validation_diagnostics_then_accepts_repair(
    packet, catalog, policy
):
    invalid = {**deepcopy(CONTENT), "draftId": "forged"}
    model = RecordingModel(invalid, deepcopy(CONTENT))

    result = call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert result.draft_id == "draft_001"
    assert len(model.requests) == 2
    assert "validationDiagnostics" not in model.requests[0]["payload"]
    assert "validationDiagnostics" in model.requests[1]["payload"]


def test_repair_diagnostics_include_safe_semantic_rule(packet, catalog, policy):
    invalid = deepcopy(CONTENT)
    invalid["businessPhases"][0]["stepIds"] = ["missing_step"]
    model = RecordingModel(invalid, deepcopy(CONTENT))

    call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert model.requests[1]["payload"]["validationDiagnostics"] == [{
        "location": [],
        "type": "value_error",
        "message": "business phase references unknown stepId",
    }]


def test_plan_request_includes_explicit_output_schema(packet, catalog, policy):
    model = RecordingModel(deepcopy(CONTENT))

    call_plan(model, FakeRetrieval(), packet, catalog, policy)

    request = model.requests[0]["payload"]
    assert "Return only a JSON object matching outputSchema." in request[
        "outputInstructions"
    ]
    assert "Do not replace application-specific observed actions" in request[
        "outputInstructions"
    ]
    assert request["outputSchema"] == WorkflowDraftContent.model_json_schema()


def test_invalid_repair_raises_after_exactly_two_model_calls(packet, catalog, policy):
    forged = {
        **deepcopy(CONTENT),
        "schemaVersion": "2.0.0",
        "revision": 99,
        "parentRevision": 98,
    }
    model = RecordingModel(forged)

    with pytest.raises(PlanModelError):
        call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert len(model.requests) == 2


def test_preserves_sanitized_openrouter_failure(packet, catalog, policy):
    class FailingModel:
        model_id = "test-model"

        def generate(self, request, *, max_output_tokens):
            raise OpenRouterAdapterError("OpenRouter request failed (HTTP 401)")

    with pytest.raises(PlanModelError, match=r"OpenRouter request failed \(HTTP 401\)"):
        call_plan(FailingModel(), FakeRetrieval(), packet, catalog, policy)


def _set_step_provenance(payload, provenance):
    payload["steps"][0]["provenance"] = [provenance]


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (lambda value: _set_step_provenance(
            value, {"kind": "observed", "evidenceActionIds": ["act_unapproved"]}
        ), "approved action"),
        (lambda value: _set_step_provenance(
            value, {"kind": "observed", "evidenceRefIds": ["evt_unapproved"]}
        ), "approved evidence"),
        (lambda value: _set_step_provenance(
            value, {"kind": "policy", "policyRefs": ["policy_unknown"]}
        ), "policy"),
        (lambda value: _set_step_provenance(
            value, {"kind": "user_edit", "editCommandIds": ["cmd_unknown"]}
        ), "edit command"),
        (lambda value: value["steps"][0].update(capabilityVersion="2.0.0"), "capability"),
    ],
)
def test_plan_rejects_untrusted_model_references(
    mutation, match, packet, catalog, policy
):
    payload = deepcopy(CONTENT)
    mutation(payload)

    with pytest.raises(PlanModelError, match=match):
        call_plan(RecordingModel(payload), FakeRetrieval(), packet, catalog, policy)


def test_plan_reports_undeclared_runtime_input(packet, policy):
    payload = deepcopy(CONTENT)
    payload["steps"] = [
        {
            **payload["steps"][0],
            "stepId": "step_trigger",
            "sequence": 1,
            "capability": "report.trigger",
        },
        {
            **payload["steps"][0],
            "stepId": "step_consume",
            "sequence": 2,
            "capability": "report.consume",
            "inputMapping": [{
                "targetInput": "messageId",
                "sourceStepId": "step_trigger",
                "sourceOutput": "messageId",
                "provenance": [{"kind": "observed", "evidenceRefIds": ["evt_001"]}],
            }],
        },
    ]
    payload["businessPhases"][0]["stepIds"] = ["step_trigger", "step_consume"]
    catalog = CapabilityCatalogSnapshot.model_validate({
        "catalogVersion": "catalog-runtime-inputs",
        "capabilities": [
            {
                "capabilityId": "report.trigger",
                "version": "1.0.0",
                "risk": "read",
                "runtimeBindings": [{
                    "runtime": "n8n",
                    "nodeType": "trigger",
                    "allowedVersions": [1],
                    "runtimeOutputs": [{"name": "messageId"}],
                }],
            },
            {
                "capabilityId": "report.consume",
                "version": "1.0.0",
                "risk": "read",
                "runtimeBindings": [{
                    "runtime": "n8n",
                    "nodeType": "consumer",
                    "allowedVersions": [1],
                }],
            },
        ],
    })

    draft = call_plan(RecordingModel(payload), FakeRetrieval(), packet, catalog, policy)

    assert draft.readiness.status == "draft_valid"
    assert any(
        issue.issue_id == "UNSUPPORTED_RUNTIME_INPUT" for issue in draft.readiness.issues
    )


def test_plan_reports_undeclared_runtime_output_with_mapping_location(packet, policy):
    payload = deepcopy(CONTENT)
    payload["steps"] = [
        {
            **payload["steps"][0],
            "stepId": "step_trigger",
            "sequence": 1,
            "capability": "report.trigger",
        },
        {
            **payload["steps"][0],
            "stepId": "step_consume",
            "sequence": 2,
            "capability": "report.consume",
            "inputMapping": [{
                "targetInput": "messageId",
                "sourceStepId": "step_trigger",
                "sourceOutput": "messageId",
                "provenance": [{"kind": "observed", "evidenceRefIds": ["evt_001"]}],
            }],
        },
    ]
    payload["businessPhases"][0]["stepIds"] = ["step_trigger", "step_consume"]
    catalog = CapabilityCatalogSnapshot.model_validate({
        "catalogVersion": "catalog-runtime-outputs",
        "capabilities": [
            {
                "capabilityId": "report.trigger",
                "version": "1.0.0",
                "risk": "read",
                "runtimeBindings": [{
                    "runtime": "n8n",
                    "nodeType": "trigger",
                    "allowedVersions": [1],
                    "runtimeOutputs": [{"name": "other"}],
                }],
            },
            {
                "capabilityId": "report.consume",
                "version": "1.0.0",
                "risk": "read",
                "runtimeBindings": [{
                    "runtime": "n8n",
                    "nodeType": "consumer",
                    "allowedVersions": [1],
                    "runtimeInputs": [{"name": "messageId"}],
                }],
            },
        ],
    })

    draft = call_plan(RecordingModel(payload), FakeRetrieval(), packet, catalog, policy)

    details = [
        (issue.issue_id, issue.severity, issue.message, issue.step_id, issue.field_path)
        for issue in draft.readiness.issues
    ]
    assert details == [
        (
            "UNSUPPORTED_RUNTIME_OUTPUT",
            "blocking",
            "Runtime output is not declared by the source capability.",
            "step_consume",
            "inputMapping.messageId",
        )
    ]


def test_model_secret_output_is_rejected(packet, catalog, policy):
    payload = deepcopy(CONTENT)
    payload["steps"][0]["config"] = [
        {
            "fieldPath": "apiToken",
            "value": "sk-abcdefghijklmnopqrstuvwxyz",
            "required": True,
            "provenance": [{"kind": "observed", "evidenceActionIds": ["act_001"]}],
        }
    ]

    with pytest.raises(PlanModelError):
        call_plan(RecordingModel(payload), FakeRetrieval(), packet, catalog, policy)


def test_repair_diagnostics_are_bounded_and_never_echo_model_input(
    packet, catalog, policy
):
    secret = "sk-abcdefghijklmnopqrstuvwxyz"
    model = RecordingModel({"goal": secret})

    with pytest.raises(PlanModelError) as error:
        call_plan(model, FakeRetrieval(), packet, catalog, policy)

    diagnostics = model.requests[1]["payload"]["validationDiagnostics"]
    assert isinstance(diagnostics, list)
    assert len(diagnostics) <= 20
    assert all(
        set(diagnostic) == {"location", "type", "message"}
        for diagnostic in diagnostics
    )
    assert secret not in json.dumps(diagnostics)
    assert secret not in str(error.value)


def test_repair_diagnostics_expose_allowlisted_semantic_rule_only(packet, catalog, policy):
    invalid = deepcopy(CONTENT)
    invalid["businessPhases"][0]["provenance"] = [{
        "kind": "observed", "policyRefs": ["policy_read"],
    }]
    model = RecordingModel(invalid)

    with pytest.raises(PlanModelError):
        call_plan(model, FakeRetrieval(), packet, catalog, policy)

    diagnostic = model.requests[1]["payload"]["validationDiagnostics"][0]
    assert diagnostic["message"] == "observed provenance has invalid reference family"
    assert set(diagnostic) == {"location", "type", "message"}


def test_blocking_readiness_downgrades_confirmable_draft_to_draft_valid(packet, catalog, policy):
    blocked = deepcopy(CONTENT)
    blocked["readiness"] = {
        "status": "confirmable",
        "issues": [{
            "issueId": "issue_filter", "severity": "blocking", "message": "Filter unresolved",
        }],
    }

    result = call_plan(RecordingModel(blocked), FakeRetrieval(), packet, catalog, policy)

    assert result.readiness.status == "draft_valid"
    assert result.readiness.issues[0].severity == "blocking"


def test_confirmable_draft_without_blocking_issues_is_unchanged(packet, catalog, policy):
    result = call_plan(RecordingModel(deepcopy(CONTENT)), FakeRetrieval(), packet, catalog, policy)

    assert result.readiness.status == "confirmable"


def test_unblocked_draft_valid_is_promoted_to_confirmable(packet, catalog, policy):
    unblocked = deepcopy(CONTENT)
    unblocked["readiness"] = {"status": "draft_valid", "issues": []}

    result = call_plan(RecordingModel(unblocked), FakeRetrieval(), packet, catalog, policy)

    assert result.readiness.status == "confirmable"


def test_unsupported_operation_prevents_readiness_promotion(packet, catalog, policy):
    unsupported = deepcopy(CONTENT)
    unsupported["readiness"] = {"status": "draft_valid", "issues": []}
    unsupported["unsupportedOperations"] = ["Unsupported application action"]

    result = call_plan(RecordingModel(unsupported), FakeRetrieval(), packet, catalog, policy)

    assert result.readiness.status == "draft_valid"


def test_policy_secret_is_rejected_before_retrieval_or_model(packet, catalog, policy):
    policy.rules[0].instruction = "Bearer abcdefghijklmnop"
    model = RecordingModel(deepcopy(CONTENT))
    retrieval = FakeRetrieval()

    with pytest.raises(ValueError, match="secret-shaped"):
        call_plan(model, retrieval, packet, catalog, policy)

    assert not retrieval.requests
    assert not model.requests


def test_retrieved_secret_is_rejected_before_model(packet, catalog, policy):
    source = RetrievedSource.model_validate({
        "sourceId": "doc_secret",
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-1",
        "content": "sk-abcdefghijklmnopqrstuvwxyz",
    })
    model = RecordingModel(deepcopy(CONTENT))

    with pytest.raises(ValueError, match="secret-shaped"):
        call_plan(model, FakeRetrieval([source]), packet, catalog, policy)

    assert not model.requests


def test_complete_request_boundary_rejects_secret_in_source_metadata(
    packet, catalog, policy
):
    source = RetrievedSource.model_validate({
        "sourceId": "sk-abcdefghijklmnopqrstuvwxyz",
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-1",
        "content": "Safe technical context",
    })
    model = RecordingModel(deepcopy(CONTENT))

    with pytest.raises(ValueError, match="secret-shaped"):
        call_plan(model, FakeRetrieval([source]), packet, catalog, policy)

    assert not model.requests


def test_credential_type_metadata_remains_allowed(packet, catalog, policy):
    catalog.capabilities[0].credential_type = "oauth2_token"
    model = RecordingModel(deepcopy(CONTENT))

    result = call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert result.draft_id == "draft_001"
    assert model.requests[0]["payload"]["catalog"]["capabilities"][0][
        "credentialType"
    ] == "oauth2_token"


def test_retrieval_source_cannot_become_behavior_provenance(packet, catalog, policy):
    source = RetrievedSource.model_validate({
        "sourceId": "evt_technical",
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-1",
        "content": "Technical context",
    })
    payload = deepcopy(CONTENT)
    _set_step_provenance(
        payload, {"kind": "observed", "evidenceRefIds": ["evt_technical"]}
    )

    with pytest.raises(PlanModelError, match="retrieval source"):
        PlanService(model=RecordingModel(payload), retrieval=FakeRetrieval([source])).plan(
            packet,
            draft_id="draft_001",
            approved_action_ids=["act_001"],
            approved_evidence_refs=["evt_001", "evt_technical"],
            catalog=catalog,
            policy=policy,
            corpus_version="corpus-1",
        )


def test_revise_allows_prior_and_current_edit_command_refs(
    draft, packet, catalog, policy
):
    prior = draft.model_copy(deep=True)
    prior.steps[0].provenance = [
        prior.steps[0].provenance[0].__class__.model_validate({
            "kind": "user_edit",
            "editCommandIds": ["cmd_000"],
        })
    ]
    prior = WorkflowDraft.model_validate(prior.model_dump(by_alias=True))
    revised = deepcopy(CONTENT)
    _set_step_provenance(
        revised,
        {"kind": "user_edit", "editCommandIds": ["cmd_000", "cmd_001"]},
    )

    result = PlanService(
        model=RecordingModel(revised), retrieval=FakeRetrieval()
    ).revise(
        prior,
        edit_for(prior),
        packet=packet,
        approved_action_ids=["act_001"],
        approved_evidence_refs=["evt_001"],
        catalog=catalog,
        policy=policy,
        corpus_version="corpus-1",
    )

    assert result.steps[0].provenance[0].edit_command_ids == ["cmd_000", "cmd_001"]


def test_revise_uses_source_packet_for_application_matching(
    draft, packet, catalog, policy
):
    catalog.capabilities[0].applications = ["example.test", "other.test"]
    catalog.capabilities.append(CapabilityDefinition.model_validate({
        "capabilityId": "generic.noop",
        "version": "1",
        "risk": "transform",
        "applications": ["other.test"],
    }))
    revised = deepcopy(CONTENT)
    revised["steps"][0].update({
        "capability": "generic.noop",
        "capabilityVersion": "1",
    })
    model = RecordingModel(revised)

    with pytest.raises(PlanModelError):
        PlanService(model=model, retrieval=FakeRetrieval()).revise(
            draft,
            edit_for(draft),
            packet=packet,
            approved_action_ids=["act_001"],
            approved_evidence_refs=["evt_001"],
            catalog=catalog,
            policy=policy,
            corpus_version="corpus-1",
        )

    assert model.requests[1]["payload"]["validationDiagnostics"][0]["message"] == (
        "capability does not match observed application"
    )


def test_retrieval_over_return_is_sliced_to_twenty(packet, catalog, policy):
    sources = [
        RetrievedSource.model_validate({
            "sourceId": f"doc_{index}",
            "sourceKind": "documentation",
            "contentHash": f"{index:064x}",
            "corpusVersion": "corpus-1",
            "content": "x",
        })
        for index in range(21)
    ]
    model = RecordingModel(deepcopy(CONTENT))

    call_plan(model, FakeRetrieval(sources), packet, catalog, policy)

    assert len(model.requests[0]["payload"]["retrievedSources"]) == 20


def test_retrieval_character_overflow_does_not_call_model(packet, catalog, policy):
    source = RetrievedSource.model_validate({
        "sourceId": "doc_large",
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-1",
        "content": "x" * 40_001,
    })
    model = RecordingModel(deepcopy(CONTENT))

    with pytest.raises(PlanContextLimitError, match="retrieved-source characters"):
        call_plan(model, FakeRetrieval([source]), packet, catalog, policy)

    assert not model.requests


def test_retrieval_character_budget_counts_all_serialized_strings(
    packet, catalog, policy
):
    source = RetrievedSource.model_validate({
        "sourceId": "d" * 39_950,
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-1",
        "runtimeVersion": "1.0.0",
        "content": "x",
    })
    model = RecordingModel(deepcopy(CONTENT))

    with pytest.raises(PlanContextLimitError, match="retrieved-source characters"):
        call_plan(model, FakeRetrieval([source]), packet, catalog, policy)

    assert not model.requests


def test_retrieval_corpus_drift_does_not_call_model(packet, catalog, policy):
    source = RetrievedSource.model_validate({
        "sourceId": "doc_old",
        "sourceKind": "documentation",
        "contentHash": "a" * 64,
        "corpusVersion": "corpus-old",
        "content": "Old context",
    })
    model = RecordingModel(deepcopy(CONTENT))

    with pytest.raises(ValueError, match="corpus.*drift"):
        call_plan(model, FakeRetrieval([source]), packet, catalog, policy)

    assert not model.requests


def test_serialized_request_overflow_does_not_call_model(packet, catalog, policy):
    packet = packet.model_copy(deep=True)
    packet.session.task_name = "x" * 120_001
    model = RecordingModel(deepcopy(CONTENT))

    with pytest.raises(PlanContextLimitError, match="serialized model request"):
        call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert not model.requests


@pytest.mark.parametrize("kind", ["catalog", "policy"])
def test_snapshot_count_overflow_does_not_make_calls(kind, packet, catalog, policy):
    if kind == "catalog":
        item = CapabilityDefinition.model_validate({
            "capabilityId": "report.read", "version": "1.0.0", "risk": "read"
        })
        catalog = CapabilityCatalogSnapshot.model_construct(
            catalog_version="catalog-1", capabilities=[item] * 1_001
        )
    else:
        item = PlanningPolicyRule.model_validate({
            "policyId": "policy_read", "instruction": "Read only."
        })
        policy = PlanningPolicySnapshot.model_construct(
            policy_version="policy-1", rules=[item] * 201
        )
    model = RecordingModel(deepcopy(CONTENT))
    retrieval = FakeRetrieval()

    with pytest.raises(PlanContextLimitError, match=kind):
        call_plan(model, retrieval, packet, catalog, policy)

    assert not retrieval.requests
    assert not model.requests


def test_current_draft_step_overflow_does_not_make_calls(
    draft, packet, catalog, policy
):
    payload = draft.model_dump(mode="json", by_alias=True)
    payload["steps"] = []
    payload["businessPhases"][0]["stepIds"] = []
    for index in range(51):
        step = deepcopy(CONTENT["steps"][0])
        step["stepId"] = f"step_{index}"
        step["sequence"] = index + 1
        payload["steps"].append(step)
        payload["businessPhases"][0]["stepIds"].append(step["stepId"])
    oversized = WorkflowDraft.model_validate(payload)
    model = RecordingModel(deepcopy(CONTENT))
    retrieval = FakeRetrieval()

    with pytest.raises(PlanContextLimitError, match="draft steps"):
        PlanService(model=model, retrieval=retrieval).revise(
            oversized,
            edit_for(oversized),
            packet=packet,
            approved_action_ids=["act_001"],
            approved_evidence_refs=["evt_001"],
            catalog=catalog,
            policy=policy,
            corpus_version="corpus-1",
        )

    assert not retrieval.requests
    assert not model.requests


def oversized_content():
    payload = deepcopy(CONTENT)
    payload["steps"] = []
    payload["businessPhases"][0]["stepIds"] = []
    for index in range(51):
        step = deepcopy(CONTENT["steps"][0])
        step["stepId"] = f"step_{index}"
        step["sequence"] = index + 1
        payload["steps"].append(step)
        payload["businessPhases"][0]["stepIds"].append(step["stepId"])
    return payload


def test_model_output_step_overflow_retries_then_raises(packet, catalog, policy):
    model = RecordingModel(oversized_content())

    with pytest.raises(PlanModelError, match="50 draft steps"):
        call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert len(model.requests) == 2


def test_model_output_step_overflow_can_be_repaired(packet, catalog, policy):
    model = RecordingModel(oversized_content(), deepcopy(CONTENT))

    result = call_plan(model, FakeRetrieval(), packet, catalog, policy)

    assert result.draft_id == "draft_001"
    assert len(model.requests) == 2


def test_service_stays_within_rag_and_model_call_limits(packet, catalog, policy):
    model = RecordingModel({}, {})
    retrieval = FakeRetrieval()

    with pytest.raises(PlanModelError):
        call_plan(model, retrieval, packet, catalog, policy)

    assert 0 < len(retrieval.requests) <= 5
    assert len(model.requests) == 2
    assert {request["maxOutputTokens"] for request in model.requests} == {8_000}
