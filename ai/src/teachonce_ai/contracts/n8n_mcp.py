from pydantic import Field, JsonValue, field_validator, model_validator

from ..n8n_versions import SUPPORTED_N8N_VERSIONS, is_supported_n8n_version
from .common import ContractModel, reject_secret_payload


class NodeDefinition(ContractModel):
    node_type: str
    versions: list[int | float]
    display_name: str
    group: list[str]
    properties: list[dict[str, JsonValue]]
    version_properties: dict[str, list[dict[str, JsonValue]]] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)

class NodeCatalog(ContractModel):
    runtime_version: str
    catalog_hash: str
    node_count: int = Field(ge=0)

    @field_validator("runtime_version")
    @classmethod
    def validate_runtime_version(cls, value: str) -> str:
        if not is_supported_n8n_version(value):
            raise ValueError(f"runtimeVersion must be one of {', '.join(SUPPORTED_N8N_VERSIONS)}")
        return value


class McpValidationResult(ContractModel):
    valid: bool
    errors: list[str]
    warnings: list[str]
    summary: str
