from typing import Literal

from pydantic import Field, JsonValue, model_validator

from .common import ContractModel, SchemaVersionV2, reject_secret_payload
from .n8n_artifact import ConnectionSlot


class N8nWorkflowCandidate(ContractModel):
    name: str
    nodes: list[dict[str, JsonValue]]
    active: Literal[False]
    pin_data: dict[str, JsonValue]
    settings: dict[str, JsonValue]
    node_groups: list[dict[str, JsonValue]]
    connections: dict[str, JsonValue]
    meta: dict[str, JsonValue] | None = None
    tags: list[JsonValue] | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)


class BuildDiagnostic(ContractModel):
    severity: Literal["warning", "error"]
    code: str
    message: str
    path: str | None = None
    ir_step_id: str | None = None


class StepImplementation(ContractModel):
    ir_step_id: str
    status: Literal["implemented", "incomplete", "unsupported"]
    node_ids: list[str] = Field(default_factory=list)
    missing_configuration: list[str] = Field(default_factory=list)
    diagnostics: list[BuildDiagnostic] = Field(default_factory=list)


class ImplementationReport(ContractModel):
    total_ir_steps: int = Field(ge=0)
    implemented_steps: int = Field(ge=0)
    incomplete_steps: int = Field(ge=0)
    unsupported_steps: int = Field(ge=0)
    steps: list[StepImplementation]

    @model_validator(mode="after")
    def validate_steps(self):
        step_ids = [step.ir_step_id for step in self.steps]
        if len(set(step_ids)) != len(step_ids):
            raise ValueError("duplicate irStepId")
        if any(step.status == "implemented" and not step.node_ids for step in self.steps):
            raise ValueError("implemented report step must contain a node ID")
        counts = {
            status: sum(step.status == status for step in self.steps)
            for status in ("implemented", "incomplete", "unsupported")
        }
        if (
            self.total_ir_steps != len(self.steps)
            or self.implemented_steps != counts["implemented"]
            or self.incomplete_steps != counts["incomplete"]
            or self.unsupported_steps != counts["unsupported"]
        ):
            raise ValueError("implementation counts must match report steps")
        return self


class BuildCandidate(ContractModel):
    schema_version: SchemaVersionV2
    workflow: N8nWorkflowCandidate
    connection_slots: list[ConnectionSlot]
    report: ImplementationReport
    diagnostics: list[BuildDiagnostic]

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)


class BuildPresentationNode(ContractModel):
    ir_step_id: str
    name: str = Field(min_length=1)
    position: list[int] = Field(min_length=2, max_length=2)


class BuildPresentation(ContractModel):
    workflow_name: str = Field(min_length=1)
    nodes: list[BuildPresentationNode]


class BuildContext(ContractModel):
    corpus_version: str


class BuildSource(ContractModel):
    workflow_id: str
    workflow_revision: int = Field(ge=1)
    confirmed_ir_hash: str
    confirmation_id: str


class BuildProvenance(ContractModel):
    model_id: str
    build_agent_version: str
    prompt_version: str
    prompt_hash: str
    skill_version: str
    skill_hash: str
    corpus_versions: list[str]
    retrieved_source_ids: list[str]
    retrieved_template_ids: list[str]
    mcp_tool_contract_version: str
    mcp_metadata_version: str
    mcp_catalog_hash: str = ""
    mcp_node_type_ids: list[str] = Field(default_factory=list)
    target_profile_version: str
    checker_version: str
    prohibited_policy_version: str
    prohibited_policy_hash: str


class BuildResult(ContractModel):
    schema_version: SchemaVersionV2
    build_id: str
    source: BuildSource
    status: Literal["IMPORTABLE_DRAFT", "BUILD_FAILED"]
    workflow: N8nWorkflowCandidate | None
    connection_slots: list[ConnectionSlot]
    report: ImplementationReport
    diagnostics: list[BuildDiagnostic]
    provenance: BuildProvenance
    importable: bool
    executable: Literal[False]

    @model_validator(mode="before")
    @classmethod
    def reject_secret_fields(cls, value):
        return reject_secret_payload(value)

    @model_validator(mode="after")
    def validate_result(self):
        if self.status == "IMPORTABLE_DRAFT":
            if self.workflow is None or not self.importable:
                raise ValueError("IMPORTABLE_DRAFT requires a workflow and importable true")
            node_ids = {
                node["id"]
                for node in self.workflow.nodes
                if isinstance(node.get("id"), str)
            }
            if any(
                step.status == "implemented" and set(step.node_ids) - node_ids
                for step in self.report.steps
            ):
                raise ValueError("implemented report node ID is missing from workflow")
        elif (
            self.workflow is not None
            or self.importable
            or not any(diagnostic.severity == "error" for diagnostic in self.diagnostics)
        ):
            raise ValueError(
                "BUILD_FAILED requires no workflow, importable false, and an error diagnostic"
            )
        return self
