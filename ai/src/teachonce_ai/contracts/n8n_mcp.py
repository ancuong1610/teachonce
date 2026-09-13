from typing import Literal

from pydantic import Field, JsonValue, model_validator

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
    runtime_version: Literal["2.38.7"]
    catalog_hash: str
    node_count: int = Field(ge=0)


class McpValidationResult(ContractModel):
    valid: bool
    errors: list[str]
    warnings: list[str]
    summary: str
