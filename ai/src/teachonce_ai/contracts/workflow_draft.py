import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, JsonValue, StringConstraints, model_validator

from .common import ConnectionRef, ContractModel, SchemaVersionV2, reject_secret_payload
from .interaction_packet import InteractionPacket

Sha256Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ProvenanceKind(StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    USER_EDIT = "user_edit"
    POLICY = "policy"


class StepProvenance(ContractModel):
    kind: ProvenanceKind
    evidence_action_ids: list[str] = Field(default_factory=list)
    evidence_ref_ids: list[str] = Field(default_factory=list)
    edit_command_ids: list[str] = Field(default_factory=list)
    policy_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_reference_family(self):
        has_evidence = bool(self.evidence_action_ids or self.evidence_ref_ids)
        references_are_nonempty = all(
            reference.strip()
            for references in (
                self.evidence_action_ids,
                self.evidence_ref_ids,
                self.edit_command_ids,
                self.policy_refs,
            )
            for reference in references
        )
        if self.kind is ProvenanceKind.OBSERVED:
            valid = (
                has_evidence
                and references_are_nonempty
                and not self.edit_command_ids
                and not self.policy_refs
            )
        elif self.kind is ProvenanceKind.USER_EDIT:
            valid = (
                bool(self.edit_command_ids)
                and references_are_nonempty
                and not has_evidence
                and not self.policy_refs
            )
        elif self.kind is ProvenanceKind.POLICY:
            valid = (
                bool(self.policy_refs)
                and references_are_nonempty
                and not has_evidence
                and not self.edit_command_ids
            )
        else:
            valid = not has_evidence and not self.edit_command_ids and not self.policy_refs
        if not valid:
            raise ValueError(f"{self.kind.value} provenance has invalid reference family")
        return self


class DraftDependency(ContractModel):
    step_id: str
    required_outcome: str | None = None


class ConfiguredField(ContractModel):
    field_path: str
    value: JsonValue | None = None
    required: bool
    provenance: list[StepProvenance] = Field(min_length=1)


class InputMapping(ContractModel):
    target_input: str
    source_step_id: str | None = None
    source_output: str | None = None
    unresolved: bool = False
    provenance: list[StepProvenance] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_source(self):
        has_source = self.source_step_id is not None or self.source_output is not None
        if self.unresolved != has_source and (
            self.unresolved or (self.source_step_id is not None and self.source_output is not None)
        ):
            return self
        raise ValueError("input mapping requires a source pair or unresolved")


class DraftStep(ContractModel):
    step_id: str
    sequence: int = Field(ge=1)
    name: str
    description: str
    kind: Literal["trigger", "read", "transform", "control", "write", "outcome"]
    capability: str
    capability_version: str
    outcomes: list[str] = Field(default_factory=list)
    depends_on: list[DraftDependency] = Field(default_factory=list)
    connection_ref: ConnectionRef | None = None
    config: list[ConfiguredField]
    input_mapping: list[InputMapping]
    provenance: list[StepProvenance] = Field(min_length=1)


class BusinessPhase(ContractModel):
    business_phase_id: str
    sequence: int = Field(ge=1)
    name: str
    step_ids: list[str] = Field(min_length=1)
    provenance: list[StepProvenance] = Field(min_length=1)


class DraftAlternative(ContractModel):
    alternative_id: str
    description: str
    affected_step_ids: list[str]


class DraftErrorPolicy(ContractModel):
    mode: Literal["stop", "continue", "retry", "manual"]
    notify_owner: bool
    max_attempts: int = Field(default=0, ge=0)


class ReadinessIssue(ContractModel):
    issue_id: str
    severity: Literal["warning", "blocking"]
    message: str
    step_id: str | None = None
    field_path: str | None = None

    @model_validator(mode="after")
    def require_configuration_location(self):
        if self.field_path is not None and self.step_id is None:
            raise ValueError("configuration issue requires both stepId and fieldPath")
        return self


class DraftReadinessStatus(StrEnum):
    DRAFT_VALID = "draft_valid"
    NEEDS_REVIEW = "needs_review"
    CONFIRMABLE = "confirmable"


class DraftReadiness(ContractModel):
    status: DraftReadinessStatus
    issues: list[ReadinessIssue] = Field(default_factory=list)


class WorkflowDraftContent(ContractModel):
    goal: str
    summary: str
    business_phases: list[BusinessPhase] = Field(min_length=1)
    steps: list[DraftStep] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    alternatives: list[DraftAlternative] = Field(default_factory=list)
    unsupported_operations: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    readiness: DraftReadiness
    error_policy: DraftErrorPolicy

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)

    @model_validator(mode="after")
    def validate_semantics(self):
        phase_sequences = sorted(phase.sequence for phase in self.business_phases)
        if phase_sequences != list(range(1, len(phase_sequences) + 1)):
            raise ValueError("business phases require contiguous sequence")
        step_sequences = sorted(step.sequence for step in self.steps)
        if step_sequences != list(range(1, len(step_sequences) + 1)):
            raise ValueError("steps require contiguous sequence")

        phase_ids = {phase.business_phase_id for phase in self.business_phases}
        if len(phase_ids) != len(self.business_phases):
            raise ValueError("duplicate businessPhaseId")
        step_by_id = {step.step_id: step for step in self.steps}
        if len(step_by_id) != len(self.steps):
            raise ValueError("duplicate stepId")
        if any(
            step_id not in step_by_id
            for phase in self.business_phases
            for step_id in phase.step_ids
        ):
            raise ValueError("business phase references unknown stepId")

        for step in self.steps:
            if step.kind == "control" and not step.outcomes:
                raise ValueError("control step requires outcomes")
            field_paths = {field.field_path for field in step.config}
            if len(field_paths) != len(step.config):
                raise ValueError("duplicate configured fieldPath")
            for dependency in step.depends_on:
                upstream = step_by_id.get(dependency.step_id)
                if upstream is None:
                    raise ValueError("step references unknown dependency")
                if (
                    dependency.required_outcome is not None
                    and dependency.required_outcome not in upstream.outcomes
                ):
                    raise ValueError("requiredOutcome is not an upstream outcome")
            for mapping in step.input_mapping:
                if mapping.unresolved:
                    continue
                upstream = step_by_id.get(mapping.source_step_id)
                if upstream is None:
                    raise ValueError("input mapping references unknown source step")
                if upstream.sequence >= step.sequence:
                    raise ValueError("input source must precede consumer")

        state: dict[str, int] = {}
        for step_id in step_by_id:
            if state.get(step_id) == 2:
                continue
            stack = [(step_id, False)]
            while stack:
                current, exiting = stack.pop()
                if exiting:
                    state[current] = 2
                elif state.get(current) == 1:
                    raise ValueError("workflow graph contains cycle")
                elif state.get(current) != 2:
                    state[current] = 1
                    stack.append((current, True))
                    stack.extend(
                        (dependency.step_id, False)
                        for dependency in step_by_id[current].depends_on
                    )

        unresolved_fields = {
            (step.step_id, field.field_path)
            for step in self.steps
            for field in step.config
            if field.required and field.value is None
        }
        if self.readiness.status in {
            DraftReadinessStatus.DRAFT_VALID,
            DraftReadinessStatus.NEEDS_REVIEW,
        }:
            blocking_locations = {
                (issue.step_id, issue.field_path)
                for issue in self.readiness.issues
                if issue.severity == "blocking"
            }
            if not unresolved_fields <= blocking_locations:
                raise ValueError(
                    "unresolved required field needs a matching blocking readiness issue"
                )
        else:
            if any(issue.severity == "blocking" for issue in self.readiness.issues):
                raise ValueError("confirmable draft cannot have a blocking issue")
            if unresolved_fields:
                raise ValueError("confirmable draft has an unresolved required field")
            authoritative = {
                ProvenanceKind.OBSERVED,
                ProvenanceKind.USER_EDIT,
                ProvenanceKind.POLICY,
            }
            if any(
                not any(item.kind in authoritative for item in step.provenance)
                for step in self.steps
            ):
                raise ValueError("confirmable step requires authoritative provenance")
        return self


class WorkflowDraft(WorkflowDraftContent):
    schema_version: SchemaVersionV2
    draft_id: str
    revision: int = Field(ge=1)
    parent_revision: int | None = Field(default=None, ge=1)
    source_packet_id: str
    source_packet_hash: Sha256Hash
    catalog_version: str
    policy_version: str

    @model_validator(mode="after")
    def validate_revision_lineage(self):
        expected_parent = self.revision - 1 if self.revision > 1 else None
        if self.parent_revision != expected_parent:
            raise ValueError("parentRevision must equal previous revision")
        return self


class WorkflowEditRequest(ContractModel):
    schema_version: SchemaVersionV2
    command_id: str
    draft_id: str
    base_revision: int = Field(ge=1)
    command: str
    selected_step_id: str | None = None
    selected_field_path: str | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)


class WorkflowConfirmation(ContractModel):
    schema_version: SchemaVersionV2
    confirmation_id: str
    draft_id: str
    draft_revision: int = Field(ge=1)
    draft_content_hash: Sha256Hash
    actor_id: str
    confirmed_at: datetime
    catalog_version: str
    policy_version: str
    accepted_issue_codes: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)


def _model_hash(model: BaseModel) -> str:
    canonical = json.dumps(
        model.model_dump(mode="json", by_alias=True, exclude_none=False),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def workflow_draft_hash(draft: WorkflowDraft) -> str:
    return _model_hash(draft)


def interaction_packet_hash(packet: InteractionPacket) -> str:
    return _model_hash(packet)
