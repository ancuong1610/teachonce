import re
from collections.abc import Mapping
from typing import Any, Literal, Protocol

from pydantic import Field, JsonValue, field_validator, model_validator

from .contracts.common import ContractModel, reject_secret_payload
from .contracts.n8n_mcp import NodeCatalog, NodeDefinition
from .field_references import find_expressions, is_field_name

_RESOURCE_ID_PATTERN = re.compile(r"^(?!conn_)[A-Za-z0-9_-]{25,}$")


def _reject_dynamic_catalog_value(value: JsonValue) -> None:
    if find_expressions(value):
        raise ValueError("expressions are not allowed")
    if isinstance(value, Mapping):
        for key, nested_value in value.items():
            normalized_key = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if normalized_key.endswith("id") and nested_value not in (None, "", [], {}):
                raise ValueError("runtime resource IDs are not allowed")
            _reject_dynamic_catalog_value(nested_value)
    elif isinstance(value, list):
        for item in value:
            _reject_dynamic_catalog_value(item)
    elif isinstance(value, str) and _RESOURCE_ID_PATTERN.fullmatch(value):
        raise ValueError("runtime resource IDs are not allowed")


class StructuredModelPort(Protocol):
    @property
    def model_id(self) -> str: ...

    def generate(
        self, request: Mapping[str, JsonValue], *, max_output_tokens: int
    ) -> Mapping[str, Any]: ...


class RetrievedSource(ContractModel):
    source_id: str
    source_kind: Literal["documentation", "template"]
    content_hash: str
    corpus_version: str
    runtime_version: str | None = None
    content: str


class RuntimeParameterBinding(ContractModel):
    parameter_path: str = Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$"
    )
    source_kind: Literal[
        "constant", "config", "connection_slot", "runtime_input", "field_reference"
    ]
    source_field: str | None = None
    constant: JsonValue | None = None
    unresolved_allowed: bool = False

    @model_validator(mode="after")
    def validate_source(self):
        has_constant = self.constant is not None
        has_field = self.source_field is not None
        if self.source_kind == "constant" and has_constant and not has_field:
            reject_secret_payload(self.constant)
            _reject_dynamic_catalog_value(self.constant)
            return self
        if self.source_kind == "field_reference" and has_field and not has_constant:
            if not is_field_name(self.source_field):
                raise ValueError("field_reference sourceField must be a valid field name")
            return self
        if self.source_kind != "constant" and has_field and not has_constant:
            _reject_dynamic_catalog_value(self.source_field)
            return self
        raise ValueError("parameter binding requires exactly one source")


class RuntimeInputDefinition(ContractModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")


class RuntimeOutputDefinition(ContractModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")


class CapabilityRuntimeBinding(ContractModel):
    runtime: Literal["n8n"]
    node_type: str
    allowed_versions: list[int | float] = Field(min_length=1)
    parameter_bindings: list[RuntimeParameterBinding] = Field(default_factory=list)
    runtime_inputs: list[RuntimeInputDefinition] = Field(default_factory=list)
    runtime_outputs: list[RuntimeOutputDefinition] = Field(default_factory=list)
    output_fields: list[str] = Field(default_factory=list)
    execute_once: bool = False

    @model_validator(mode="after")
    def validate_binding(self):
        if not self.node_type.strip():
            raise ValueError("runtime binding nodeType must not be blank")
        if len(set(self.allowed_versions)) != len(self.allowed_versions):
            raise ValueError("duplicate allowed version")
        parameter_paths = [binding.parameter_path for binding in self.parameter_bindings]
        if len(set(parameter_paths)) != len(parameter_paths):
            raise ValueError("duplicate parameterPath")
        input_names = [definition.name for definition in self.runtime_inputs]
        if len(set(input_names)) != len(input_names):
            raise ValueError("duplicate runtime input name")
        output_names = [definition.name for definition in self.runtime_outputs]
        if len(set(output_names)) != len(output_names):
            raise ValueError("duplicate runtime output name")
        if any(not is_field_name(field) for field in self.output_fields):
            raise ValueError("invalid outputFields entry")
        if len(set(self.output_fields)) != len(self.output_fields):
            raise ValueError("duplicate outputFields entry")
        return self


class CapabilityDefinition(ContractModel):
    capability_id: str
    version: str
    risk: Literal["read", "transform", "control", "write"]
    credential_type: str | None = None
    applications: list[str] = Field(default_factory=list)
    runtime_bindings: list[CapabilityRuntimeBinding] = Field(default_factory=list)

    @field_validator("applications", mode="before")
    @classmethod
    def normalize_applications(cls, value):
        return [application.strip().lower().rstrip(".") for application in (value or [])]

    @model_validator(mode="after")
    def validate_capability(self):
        if any(not application.strip() for application in self.applications):
            raise ValueError("application must not be blank")
        if len(set(self.applications)) != len(self.applications):
            raise ValueError("duplicate application")
        keys = [(binding.runtime, binding.node_type) for binding in self.runtime_bindings]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate runtime binding")
        return self


class CapabilityCatalogSnapshot(ContractModel):
    catalog_version: str
    capabilities: list[CapabilityDefinition] = Field(max_length=1_000)

    @model_validator(mode="after")
    def validate_catalog(self):
        ids = [capability.capability_id for capability in self.capabilities]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate capabilityId")
        return self


class PlanningPolicyRule(ContractModel):
    policy_id: str
    instruction: str


class PlanningPolicySnapshot(ContractModel):
    policy_version: str
    rules: list[PlanningPolicyRule] = Field(max_length=200)


class RetrievalPort(Protocol):
    def search(
        self, query: str, *, corpus_version: str, limit: int
    ) -> list[RetrievedSource]: ...


MCP_TOOL_CONTRACT_VERSION = "1.0.0"


class NodeValidationResult(ContractModel):
    valid: bool
    errors: list[str]
    warnings: list[str]
    summary: str


class WorkflowValidationResult(ContractModel):
    valid: bool
    errors: list[str]
    warnings: list[str]
    node_count: int
    trigger_count: int
    summary: str


class ExpressionCheckResult(ContractModel):
    valid: bool
    expression_count: int
    issues: list[str]
    expressions: list[str]
    summary: str


class ReadOnlyN8nMcpPort(Protocol):
    @property
    def metadata_version(self) -> str: ...

    @property
    def catalog(self) -> NodeCatalog: ...

    def search_nodes(self, query: str) -> list[NodeDefinition]: ...

    def get_node_definition(self, node_type: str) -> NodeDefinition: ...

    def validate_node(self, node_json: str) -> NodeValidationResult:
        """Eventually send canonical JSON as {"input": "<canonical JSON>"}."""

    def validate_workflow(self, workflow_json: str) -> WorkflowValidationResult:
        """Eventually send canonical JSON as {"input": "<canonical JSON>"}."""

    def check_expressions(self, candidate_json: str) -> ExpressionCheckResult:
        """Eventually send canonical JSON as {"input": "<canonical JSON>"}."""
