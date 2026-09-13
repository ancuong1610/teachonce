from collections.abc import Mapping
from typing import Any, Literal, Protocol

from pydantic import Field, JsonValue, field_validator, model_validator

from .contracts.common import ContractModel
from .contracts.n8n_mcp import NodeCatalog, NodeDefinition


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


class CapabilityRuntimeBinding(ContractModel):
    runtime: Literal["n8n"]
    node_type: str
    allowed_versions: list[int | float] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_binding(self):
        if not self.node_type.strip():
            raise ValueError("runtime binding nodeType must not be blank")
        if len(set(self.allowed_versions)) != len(self.allowed_versions):
            raise ValueError("duplicate allowed version")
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
