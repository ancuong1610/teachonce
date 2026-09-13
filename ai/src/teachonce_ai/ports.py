from collections.abc import Mapping
from typing import Any, Literal, Protocol

from pydantic import Field, JsonValue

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


class CapabilityDefinition(ContractModel):
    capability_id: str
    version: str
    risk: Literal["read", "transform", "control", "write"]
    credential_type: str | None = None


class CapabilityCatalogSnapshot(ContractModel):
    catalog_version: str
    capabilities: list[CapabilityDefinition] = Field(max_length=1_000)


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
