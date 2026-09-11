from typing import ClassVar, Literal

from pydantic import Field, model_validator

from .common import ContractModel, SchemaVersionV2, reject_secret_payload
from .workflow_draft import (
    BusinessPhase,
    DraftAlternative,
    DraftErrorPolicy,
    DraftStep,
    Sha256Hash,
    WorkflowDraftContent,
    _model_hash,
)


class ConfirmedIrSource(ContractModel):
    source_packet_id: str
    source_packet_hash: Sha256Hash
    draft_id: str
    draft_revision: int = Field(ge=1)
    draft_content_hash: Sha256Hash
    confirmation_id: str
    catalog_version: str
    policy_version: str


class ConfirmedIrStep(DraftStep):
    pass


class ConfirmedWorkflowIR(ContractModel):
    ir_version: SchemaVersionV2
    workflow_id: str
    revision: int = Field(ge=1)
    status: Literal["confirmed"]
    goal: str
    summary: str
    business_phases: list[BusinessPhase]
    steps: list[ConfirmedIrStep]
    assumptions: list[str]
    alternatives: list[DraftAlternative]
    unsupported_operations: list[str]
    risks: list[str]
    error_policy: DraftErrorPolicy
    source: ConfirmedIrSource

    SEMANTIC_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "goal",
        "summary",
        "business_phases",
        "steps",
        "assumptions",
        "alternatives",
        "unsupported_operations",
        "risks",
        "error_policy",
    })

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)

    @model_validator(mode="after")
    def validate_semantics(self):
        if self.revision != self.source.draft_revision:
            raise ValueError("IR revision does not match source draft revision")
        if self.workflow_id != f"wf_{self.source.draft_id.removeprefix('draft_')}":
            raise ValueError("IR workflow ID does not match draft identity")
        values = self.model_dump(mode="json")
        WorkflowDraftContent.model_validate({
            **{
                field: values[field]
                for field in WorkflowDraftContent.model_fields
                if field != "readiness"
            },
            "readiness": {"status": "confirmable", "issues": []},
        })
        return self


class FinalizedConfirmationLink(ContractModel):
    confirmation_id: str
    workflow_id: str
    workflow_revision: int = Field(ge=1)
    confirmed_ir_hash: Sha256Hash


class FinalizationResult(ContractModel):
    ir: ConfirmedWorkflowIR
    confirmation_link: FinalizedConfirmationLink

    @model_validator(mode="after")
    def validate_confirmation_link(self):
        if (
            self.confirmation_link.confirmation_id != self.ir.source.confirmation_id
            or self.confirmation_link.workflow_id != self.ir.workflow_id
            or self.confirmation_link.workflow_revision != self.ir.revision
            or self.confirmation_link.confirmed_ir_hash != confirmed_ir_hash(self.ir)
        ):
            raise ValueError("confirmation link does not match IR")
        return self


def confirmed_ir_hash(ir: ConfirmedWorkflowIR) -> str:
    return _model_hash(ir)


def confirmed_ir_semantic_fields() -> frozenset[str]:
    return frozenset(ConfirmedWorkflowIR.SEMANTIC_FIELDS)
