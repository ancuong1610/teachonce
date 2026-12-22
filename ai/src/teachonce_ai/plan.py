import json
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import ValidationError

from .adapters.openrouter import OpenRouterAdapterError
from .contracts.common import reject_secret_payload
from .contracts.interaction_packet import InteractionPacket
from .contracts.workflow_draft import (
    DraftReadinessStatus,
    ProvenanceKind,
    ReadinessIssue,
    StepProvenance,
    WorkflowConfirmation,
    WorkflowDraft,
    WorkflowDraftContent,
    WorkflowEditRequest,
    interaction_packet_hash,
    workflow_draft_hash,
)
from .contracts.workflow_ir_v2 import (
    ConfirmedWorkflowIR,
    FinalizationResult,
    FinalizedConfirmationLink,
    confirmed_ir_hash,
    confirmed_ir_semantic_fields,
)
from .field_references import find_expressions
from .ports import (
    CapabilityCatalogSnapshot,
    PlanningPolicySnapshot,
    RetrievalPort,
    RetrievedSource,
    StructuredModelPort,
)

MAX_DRAFT_STEPS = 50
MAX_CATALOG_ENTRIES = 1_000
MAX_POLICY_RULES = 200
MAX_RAG_QUERIES = 5
MAX_RETRIEVED_SOURCES = 20
MAX_RETRIEVED_CHARACTERS = 40_000
MAX_REQUEST_CHARACTERS = 120_000
MAX_OUTPUT_TOKENS = 8_000
MAX_MODEL_CALLS = 2
MAX_VALIDATION_DIAGNOSTICS = 20
ACCEPTABLE_REVIEW_ISSUE_CODES = frozenset({"TECHNICAL_CAPABILITY_REVIEW"})
_OUTPUT_INSTRUCTIONS = "\n".join([
    "Return only a JSON object matching outputSchema.",
    "Observed provenance may use only IDs supplied in allowedActionIds and allowedEvidenceRefs.",
    "Use only capability/version pairs from catalog. Do not return draft metadata.",
    "Preserve observed input.structuredValue values and their JSON types in matching "
    "config fields.",
    "Use only declared runtime inputs and outputs from the selected catalog capabilities.",
    "Every inputMapping must include sourceStepId and sourceOutput, or set unresolved to true.",
    "For an unresolved connection-backed resource, set its config value to null and required "
    "to false; "
    "the inactive Build artifact represents it as a connection slot.",
    "Do not add implementation-detail capabilities solely to obtain a runtime value.",
    "Do not replace application-specific observed actions with generic capabilities.",
    "Each observed provenance requires non-empty evidenceActionIds or evidenceRefIds,",
    "and no policyRefs or editCommandIds.",
    "Each policy provenance requires only non-empty policyRefs.",
    "Each user_edit provenance requires only non-empty editCommandIds.",
    "An inferred provenance has no reference IDs.",
    "Every control step must have a non-empty outcomes array.",
    "Use an approval control step only when the input packet or policy explicitly requires it.",
    "A confirmable draft has no unresolved required config or blocking readiness issues.",
])
_SAFE_SEMANTIC_ERRORS = {
    "observed provenance has invalid reference family",
    "user_edit provenance has invalid reference family",
    "policy provenance has invalid reference family",
    "inferred provenance has invalid reference family",
    "business phases require contiguous sequence",
    "steps require contiguous sequence",
    "duplicate businessPhaseId",
    "duplicate stepId",
    "business phase references unknown stepId",
    "control step requires outcomes",
    "duplicate configured fieldPath",
    "step references unknown dependency",
    "requiredOutcome is not an upstream outcome",
    "input mapping requires a source pair or unresolved",
    "input mapping references unknown source step",
    "input source must precede consumer",
    "workflow graph contains cycle",
    "unresolved required field needs a matching blocking readiness issue",
    "confirmable draft cannot have a blocking issue",
    "confirmable draft has an unresolved required field",
    "confirmable step requires authoritative provenance",
    "capability does not match observed application",
}


class PlanContextLimitError(ValueError):
    pass


class PlanModelError(ValueError):
    pass


class _ModelOutputError(ValueError):
    pass


class PlanService:
    def __init__(self, *, model: StructuredModelPort, retrieval: RetrievalPort):
        self.model = model
        self.retrieval = retrieval

    def plan(
        self,
        packet: InteractionPacket,
        *,
        draft_id: str,
        approved_action_ids: list[str],
        approved_evidence_refs: list[str],
        catalog: CapabilityCatalogSnapshot,
        policy: PlanningPolicySnapshot,
        corpus_version: str,
    ) -> WorkflowDraft:
        self._check_packet_consent(packet)
        self._check_snapshots(catalog, policy)
        sources = self._retrieve([packet.session.task_name], corpus_version)
        request = {
            "outputInstructions": _OUTPUT_INSTRUCTIONS,
            "outputSchema": WorkflowDraftContent.model_json_schema(),
            "packet": packet.model_dump(mode="json", by_alias=True, exclude_none=False),
            "approvedActionIds": approved_action_ids,
            "approvedEvidenceRefs": approved_evidence_refs,
            "catalog": catalog.model_dump(mode="json", by_alias=True, exclude_none=False),
            "policy": policy.model_dump(mode="json", by_alias=True, exclude_none=False),
            "retrievedSources": [
                source.model_dump(mode="json", by_alias=True, exclude_none=False)
                for source in sources
            ],
        }
        content = self._generate_content(
            request,
            catalog=catalog,
            policy=policy,
            approved_action_ids=approved_action_ids,
            approved_evidence_refs=approved_evidence_refs,
            allowed_edit_command_ids=set(),
            retrieved_source_ids={source.source_id for source in sources},
            observed_applications=_packet_observed_applications(packet),
        )
        return WorkflowDraft.model_validate({
            **content.model_dump(mode="json", by_alias=True, exclude_none=False),
            "schemaVersion": "2.0.0",
            "draftId": draft_id,
            "revision": 1,
            "parentRevision": None,
            "sourcePacketId": packet.packet_id,
            "sourcePacketHash": interaction_packet_hash(packet),
            "catalogVersion": catalog.catalog_version,
            "policyVersion": policy.policy_version,
        })

    def revise(
        self,
        draft: WorkflowDraft,
        edit: WorkflowEditRequest,
        *,
        packet: InteractionPacket,
        approved_action_ids: list[str],
        approved_evidence_refs: list[str],
        catalog: CapabilityCatalogSnapshot,
        policy: PlanningPolicySnapshot,
        corpus_version: str,
    ) -> WorkflowDraft:
        self._check_packet_consent(packet)
        self._check_snapshots(catalog, policy)
        if len(draft.steps) > MAX_DRAFT_STEPS:
            raise PlanContextLimitError("draft steps exceed 50")
        if edit.draft_id != draft.draft_id:
            raise ValueError("edit draft does not match current draft")
        if edit.base_revision != draft.revision:
            raise ValueError("edit base revision does not match current revision")
        if draft.catalog_version != catalog.catalog_version:
            raise ValueError("catalog version drift")
        if draft.policy_version != policy.policy_version:
            raise ValueError("policy version drift")
        if (
            draft.source_packet_id != packet.packet_id
            or draft.source_packet_hash != interaction_packet_hash(packet)
        ):
            raise ValueError("source packet drift")

        sources = self._retrieve([edit.command], corpus_version)
        request = {
            "outputInstructions": _OUTPUT_INSTRUCTIONS,
            "outputSchema": WorkflowDraftContent.model_json_schema(),
            "currentDraft": draft.model_dump(mode="json", by_alias=True, exclude_none=False),
            "currentCommand": {
                "commandId": edit.command_id,
                "command": edit.command,
                "selectedStepId": edit.selected_step_id,
                "selectedFieldPath": edit.selected_field_path,
            },
            "approvedActionIds": approved_action_ids,
            "approvedEvidenceRefs": approved_evidence_refs,
            "catalog": catalog.model_dump(mode="json", by_alias=True, exclude_none=False),
            "policy": policy.model_dump(mode="json", by_alias=True, exclude_none=False),
            "retrievedSources": [
                source.model_dump(mode="json", by_alias=True, exclude_none=False)
                for source in sources
            ],
        }
        prior_command_ids = {
            command_id
            for provenance in _provenance(draft)
            for command_id in provenance.edit_command_ids
        }
        content = self._generate_content(
            request,
            catalog=catalog,
            policy=policy,
            approved_action_ids=approved_action_ids,
            approved_evidence_refs=approved_evidence_refs,
            allowed_edit_command_ids=prior_command_ids | {edit.command_id},
            retrieved_source_ids={source.source_id for source in sources},
            observed_applications=_packet_observed_applications(packet),
        )
        return WorkflowDraft.model_validate({
            **content.model_dump(mode="json", by_alias=True, exclude_none=False),
            "schemaVersion": "2.0.0",
            "draftId": draft.draft_id,
            "revision": edit.base_revision + 1,
            "parentRevision": edit.base_revision,
            "sourcePacketId": draft.source_packet_id,
            "sourcePacketHash": draft.source_packet_hash,
            "catalogVersion": catalog.catalog_version,
            "policyVersion": policy.policy_version,
        })

    @staticmethod
    def _check_packet_consent(packet: InteractionPacket) -> None:
        if not packet.privacy.allowed_for_ai:
            raise ValueError("packet is not allowed for AI")

    def _check_snapshots(
        self, catalog: CapabilityCatalogSnapshot, policy: PlanningPolicySnapshot
    ) -> None:
        if len(catalog.capabilities) > MAX_CATALOG_ENTRIES:
            raise PlanContextLimitError("catalog entries exceed 1000")
        if len(policy.rules) > MAX_POLICY_RULES:
            raise PlanContextLimitError("policy rules exceed 200")
        for rule in policy.rules:
            reject_secret_payload(rule.instruction)

    def _retrieve(
        self, queries: list[str], corpus_version: str
    ) -> list[RetrievedSource]:
        if len(queries) > MAX_RAG_QUERIES:
            raise PlanContextLimitError("RAG queries exceed 5")
        sources = [
            source
            for query in queries
            for source in self.retrieval.search(
                query, corpus_version=corpus_version, limit=MAX_RETRIEVED_SOURCES
            )
        ][:MAX_RETRIEVED_SOURCES]
        for source in sources:
            reject_secret_payload(source.content)
        if any(source.corpus_version != corpus_version for source in sources):
            raise ValueError("retrieval corpus version drift")
        source_characters = sum(
            len(value)
            for source in sources
            for value in source.model_dump(mode="json").values()
            if isinstance(value, str)
        )
        if source_characters > MAX_RETRIEVED_CHARACTERS:
            raise PlanContextLimitError("retrieved-source characters exceed 40000")
        return sources

    def _generate_content(
        self,
        request: dict[str, Any],
        *,
        catalog: CapabilityCatalogSnapshot,
        policy: PlanningPolicySnapshot,
        approved_action_ids: list[str],
        approved_evidence_refs: list[str],
        allowed_edit_command_ids: set[str],
        retrieved_source_ids: set[str],
        observed_applications: Mapping[str, set[str]],
    ) -> WorkflowDraftContent:
        request = {
            **request,
            "outputInstructions": _OUTPUT_INSTRUCTIONS,
            "outputSchema": WorkflowDraftContent.model_json_schema(),
            "allowedActionIds": approved_action_ids,
            "allowedEvidenceRefs": approved_evidence_refs,
            "observedApplications": {
                evidence_id: sorted(hosts)
                for evidence_id, hosts in observed_applications.items()
            },
        }
        current_request = request
        for call_index in range(MAX_MODEL_CALLS):
            self._check_request_size(current_request)
            try:
                response = self.model.generate(
                    current_request, max_output_tokens=MAX_OUTPUT_TOKENS
                )
            except OpenRouterAdapterError as error:
                raise PlanModelError(str(error)) from error
            except Exception as error:
                message = (
                    str(error)
                    if isinstance(error, OpenRouterAdapterError)
                    else "model generation failed"
                )
                raise PlanModelError(message) from error
            try:
                content = WorkflowDraftContent.model_validate(_normalize_readiness(response))
                if find_expressions(response):
                    raise _ModelOutputError("expressions are not allowed in model output")
                content = self._validate_content(
                    content,
                    catalog=catalog,
                    policy=policy,
                    approved_action_ids=set(approved_action_ids),
                    approved_evidence_refs=set(approved_evidence_refs),
                    allowed_edit_command_ids=allowed_edit_command_ids,
                    retrieved_source_ids=retrieved_source_ids,
                    observed_applications=observed_applications,
                )
                return content
            except PlanContextLimitError:
                raise
            except (ValidationError, _ModelOutputError) as error:
                diagnostics = _safe_diagnostics(error)
                if call_index == MAX_MODEL_CALLS - 1:
                    raise PlanModelError(
                        json.dumps(diagnostics, separators=(",", ":"))
                    ) from error
                current_request = {**request, "validationDiagnostics": diagnostics}
        raise AssertionError("unreachable")

    @staticmethod
    def _check_request_size(request: Mapping[str, Any]) -> None:
        reject_secret_payload(request)
        canonical = json.dumps(
            request, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        if len(canonical) > MAX_REQUEST_CHARACTERS:
            raise PlanContextLimitError("serialized model request exceeds 120000 characters")

    @staticmethod
    def _validate_content(
        content: WorkflowDraftContent,
        *,
        catalog: CapabilityCatalogSnapshot,
        policy: PlanningPolicySnapshot,
        approved_action_ids: set[str],
        approved_evidence_refs: set[str],
        allowed_edit_command_ids: set[str],
        retrieved_source_ids: set[str],
        observed_applications: Mapping[str, set[str]],
    ) -> WorkflowDraftContent:
        if len(content.steps) > MAX_DRAFT_STEPS:
            raise _ModelOutputError("model output exceeds 50 draft steps")
        capability_pairs = {
            (capability.capability_id, capability.version)
            for capability in catalog.capabilities
        }
        if any(
            (step.capability, step.capability_version) not in capability_pairs
            for step in content.steps
        ):
            raise _ModelOutputError("model used an untrusted capability/version pair")
        capabilities = {
            (capability.capability_id, capability.version): capability
            for capability in catalog.capabilities
        }
        for step in content.steps:
            applications = set(
                capabilities[(step.capability, step.capability_version)].applications
            )
            evidence_ids = {
                evidence_id
                for provenance in step.provenance
                if provenance.kind is ProvenanceKind.OBSERVED
                for evidence_id in (
                    *provenance.evidence_action_ids,
                    *provenance.evidence_ref_ids,
                )
            }
            referenced_hosts = [
                observed_applications[evidence_id]
                for evidence_id in evidence_ids
                if evidence_id in observed_applications
            ]
            if applications and any(
                not applications & hosts for hosts in referenced_hosts
            ):
                raise _ModelOutputError("capability does not match observed application")

        policy_ids = {rule.policy_id for rule in policy.rules}
        if "policy_start_is_user_choice" in policy_ids:
            for step in content.steps:
                if (
                    step.kind == "trigger"
                    and step.capability != "workflow.manual_start"
                ):
                    raise _ModelOutputError(
                        "only workflow.manual_start trigger is allowed in this profile"
                    )
        for provenance in _provenance(content):
            if set(provenance.evidence_action_ids) - approved_action_ids:
                raise _ModelOutputError("model used an unapproved action reference")
            if set(provenance.evidence_ref_ids) - approved_evidence_refs:
                raise _ModelOutputError("model used an unapproved evidence reference")
            if set(provenance.policy_refs) - policy_ids:
                raise _ModelOutputError("model used an unknown policy reference")
            if set(provenance.edit_command_ids) - allowed_edit_command_ids:
                raise _ModelOutputError("model used an unapproved edit command reference")
            references = {
                *provenance.evidence_action_ids,
                *provenance.evidence_ref_ids,
                *provenance.edit_command_ids,
                *provenance.policy_refs,
            }
            if references & retrieved_source_ids:
                raise _ModelOutputError("retrieval source cannot be behavior provenance")
        issues = _runtime_binding_issues(content, capabilities)
        if not issues:
            return content
        return content.model_copy(update={
            "readiness": content.readiness.model_copy(update={
                "status": DraftReadinessStatus.DRAFT_VALID,
                "issues": [*content.readiness.issues, *issues],
            }),
        })


def _provenance(content: WorkflowDraftContent) -> Iterable[StepProvenance]:
    for phase in content.business_phases:
        yield from phase.provenance
    for step in content.steps:
        yield from step.provenance
        for field in step.config:
            yield from field.provenance
        for mapping in step.input_mapping:
            yield from mapping.provenance


def _runtime_binding_issues(
    content: WorkflowDraftContent, capabilities: Mapping[tuple[str, str], Any]
) -> list[ReadinessIssue]:
    issues = []
    for step in content.steps:
        capability = capabilities[(step.capability, step.capability_version)]
        inputs = {
            definition.name
            for binding in capability.runtime_bindings
            for definition in binding.runtime_inputs
        }
        for mapping in step.input_mapping:
            if mapping.target_input not in inputs:
                issues.append(ReadinessIssue(
                    issue_id="UNSUPPORTED_RUNTIME_INPUT",
                    severity="blocking",
                    message="Runtime input is not declared by the selected capability.",
                    step_id=step.step_id,
                ))
                continue
            if mapping.unresolved:
                continue
            source = next(
                source for source in content.steps if source.step_id == mapping.source_step_id
            )
            outputs = {
                definition.name
                for binding in capabilities[
                    (source.capability, source.capability_version)
                ].runtime_bindings
                for definition in binding.runtime_outputs
            }
            if mapping.source_output not in outputs:
                issues.append(ReadinessIssue(
                    issue_id="UNSUPPORTED_RUNTIME_OUTPUT",
                    severity="blocking",
                    message="Runtime output is not declared by the source capability.",
                    step_id=step.step_id,
                    field_path=f"inputMapping.{mapping.target_input}",
                ))
    return issues


def _packet_observed_applications(packet: InteractionPacket) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for action in packet.actions:
        if not action.application.url.host:
            continue
        host = action.application.url.host.lower()
        for evidence_id in (action.action_id, *action.evidence_refs):
            result.setdefault(evidence_id, set()).add(host)
    return result


def _safe_diagnostics(error: ValidationError | _ModelOutputError) -> list[dict[str, Any]]:
    if isinstance(error, _ModelOutputError):
        return [{
            "location": [],
            "type": "model_output_error",
            "message": str(error),
        }]
    return [
        {
            "location": [
                part if isinstance(part, int) else "<field>"
                for part in item["loc"][:8]
            ],
            "type": str(item["type"])[:64],
            "message": _safe_validation_message(item),
        }
        for item in error.errors(
            include_url=False, include_context=True, include_input=False
        )[:MAX_VALIDATION_DIAGNOSTICS]
    ]


def _safe_validation_message(item: dict[str, Any]) -> str:
    context = _safe_validation_context(item)
    return context or "Model output failed contract validation"


def _safe_validation_context(item: dict[str, Any]) -> str | None:
    error = item.get("ctx", {}).get("error")
    message = str(error) if isinstance(error, ValueError) else None
    return message if message in _SAFE_SEMANTIC_ERRORS else None


def _normalize_readiness(response: Mapping[str, Any]) -> Mapping[str, Any]:
    readiness = response.get("readiness")
    if not isinstance(readiness, dict):
        return response
    issues = readiness.get("issues")
    if readiness.get("status") == "needs_review":
        return response
    has_blocker = isinstance(issues, list) and any(
        isinstance(issue, dict) and issue.get("severity") == "blocking" for issue in issues
    )
    if has_blocker or response.get("unsupportedOperations"):
        return {**response, "readiness": {**readiness, "status": "draft_valid"}}
    if readiness.get("status") != "draft_valid":
        return response
    return {**response, "readiness": {**readiness, "status": "confirmable"}}


def finalize_workflow(
    draft: WorkflowDraft, confirmation: WorkflowConfirmation
) -> FinalizationResult:
    if (
        confirmation.draft_id != draft.draft_id
        or confirmation.draft_revision != draft.revision
        or confirmation.draft_content_hash != workflow_draft_hash(draft)
        or confirmation.catalog_version != draft.catalog_version
        or confirmation.policy_version != draft.policy_version
    ):
        raise ValueError("confirmation does not match draft")
    accepted_issue_codes = set(confirmation.accepted_issue_codes)
    if not accepted_issue_codes <= ACCEPTABLE_REVIEW_ISSUE_CODES:
        raise ValueError("issue acceptance is not allowed")
    issue_codes = {issue.issue_id for issue in draft.readiness.issues}
    review_is_accepted = (
        draft.readiness.status is DraftReadinessStatus.NEEDS_REVIEW
        and bool(issue_codes)
        and issue_codes <= ACCEPTABLE_REVIEW_ISSUE_CODES
        and issue_codes <= accepted_issue_codes
    )
    normally_confirmable = (
        draft.readiness.status is DraftReadinessStatus.CONFIRMABLE
        and not any(issue.severity == "blocking" for issue in draft.readiness.issues)
    )
    if not (normally_confirmable or review_is_accepted):
        raise ValueError("draft is not confirmable")
    if any(
        not any(item.kind is not ProvenanceKind.INFERRED for item in step.provenance)
        for step in draft.steps
    ):
        raise ValueError("confirmed step requires authoritative provenance")
    draft_semantic_fields = set(WorkflowDraftContent.model_fields) - {"readiness"}
    if confirmed_ir_semantic_fields() != draft_semantic_fields:
        raise ValueError(
            "confirmed IR semantic fields do not match WorkflowDraftContent"
        )

    ir = ConfirmedWorkflowIR.model_validate({
        "irVersion": "2.0.0",
        "workflowId": f"wf_{draft.draft_id.removeprefix('draft_')}",
        "revision": draft.revision,
        "status": "confirmed",
        "goal": draft.goal,
        "summary": draft.summary,
        "businessPhases": [
            item.model_dump(mode="json", by_alias=True) for item in draft.business_phases
        ],
        "steps": [item.model_dump(mode="json", by_alias=True) for item in draft.steps],
        "assumptions": draft.assumptions,
        "alternatives": [
            item.model_dump(mode="json", by_alias=True) for item in draft.alternatives
        ],
        "unsupportedOperations": draft.unsupported_operations,
        "risks": draft.risks,
        "errorPolicy": draft.error_policy.model_dump(mode="json", by_alias=True),
        "source": {
            "sourcePacketId": draft.source_packet_id,
            "sourcePacketHash": draft.source_packet_hash,
            "draftId": draft.draft_id,
            "draftRevision": draft.revision,
            "draftContentHash": confirmation.draft_content_hash,
            "confirmationId": confirmation.confirmation_id,
            "catalogVersion": draft.catalog_version,
            "policyVersion": draft.policy_version,
        },
    })
    return FinalizationResult(
        ir=ir,
        confirmation_link=FinalizedConfirmationLink(
            confirmation_id=confirmation.confirmation_id,
            workflow_id=ir.workflow_id,
            workflow_revision=ir.revision,
            confirmed_ir_hash=confirmed_ir_hash(ir),
        ),
    )
