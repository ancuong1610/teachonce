from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from .common import (
    ConnectionRef,
    ContractModel,
    SchemaVersion,
    reject_secret_payload,
)


class WorkflowIrRef(ContractModel):
    workflow_id: str
    revision: int = Field(ge=1)


class ArtifactTarget(ContractModel):
    runtime: Literal["n8n"]
    compatibility_profile: Literal["mvp-gmail-sheets-v1"]


class N8nWorkflow(ContractModel):
    name: str
    nodes: list[dict[str, Any]]
    connections: dict[str, Any]
    settings: dict[str, Any]


class ConnectionSlot(ContractModel):
    slot: str
    connection_ref: ConnectionRef
    required_credential_type: str | None = None


class ArtifactValidation(ContractModel):
    schema_valid: bool
    graph_valid: bool
    capabilities_valid: bool
    bindings_required: list[str]
    warnings: list[str]


class CompilationMetadata(ContractModel):
    compiler_version: str
    catalog_version: str
    compiled_at: datetime


class N8nArtifact(ContractModel):
    artifact_version: SchemaVersion
    workflow_ir_ref: WorkflowIrRef
    target: ArtifactTarget
    workflow: N8nWorkflow
    connection_slots: list[ConnectionSlot]
    validation: ArtifactValidation
    compilation: CompilationMetadata

    @model_validator(mode="before")
    @classmethod
    def reject_secret_payloads(cls, value):
        return reject_secret_payload(value)

    @model_validator(mode="after")
    def require_gated_profile_validation(self):
        validation = self.validation
        if (
            validation.schema_valid
            or validation.graph_valid
            or validation.capabilities_valid
            or "COMPATIBILITY_PROFILE_NOT_BOUND" not in validation.warnings
        ):
            raise ValueError("gated compatibility profile must remain unvalidated")
        slots = [slot.slot for slot in self.connection_slots]
        if len(set(slots)) != len(slots):
            raise ValueError("duplicate connection slot")
        if set(validation.bindings_required) != set(slots):
            raise ValueError("bindingsRequired must match connection slots")
        return self
