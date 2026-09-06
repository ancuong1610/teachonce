from pydantic import Field, field_validator, model_validator

from .common import ContractModel, SchemaVersion, reject_secret_payload


class PacketRef(ContractModel):
    packet_id: str
    schema_version: SchemaVersion


class EvidenceInference(ContractModel):
    statement: str
    confidence: float = Field(ge=0, le=1)
    evidence_action_ids: list[str] = Field(min_length=1)


class SourcePhaseRef(ContractModel):
    phase_id: str
    revision: int = Field(ge=1)


class BusinessPhase(ContractModel):
    business_phase_id: str
    name: str
    sequence: int = Field(ge=1)
    source_phase_refs: list[SourcePhaseRef] = Field(min_length=1)
    evidence_action_ids: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)


class Unknown(ContractModel):
    key: str
    reason: str
    blocking: bool
    evidence_action_ids: list[str]


class ProcessDraft(ContractModel):
    schema_version: SchemaVersion
    draft_id: str
    revision: int = Field(ge=1)
    source_packet: PacketRef
    goal: EvidenceInference
    business_phases: list[BusinessPhase]
    observed_entities: list[dict]
    assumptions: list[dict]
    unknowns: list[Unknown]
    unsupported_actions: list[dict]
    risk_flags: list[dict]

    @field_validator("observed_entities", "assumptions", "unsupported_actions", "risk_flags")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)

    @model_validator(mode="after")
    def validate_phase_order(self):
        sequences = [phase.sequence for phase in self.business_phases]
        if sequences != list(range(1, len(sequences) + 1)):
            raise ValueError("business phases require contiguous logical sequence")
        return self
