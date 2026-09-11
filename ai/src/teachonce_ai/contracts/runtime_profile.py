import re
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from .common import ContractModel, SchemaVersionV2

_EXACT_RUNTIME_VERSION = re.compile(
    r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_TARGET_RUNTIME_VERSION = "2.38.7"
_REQUIRED_WORKFLOW_FIELDS = frozenset({
    "name",
    "nodes",
    "active",
    "pinData",
    "settings",
    "nodeGroups",
    "connections",
})
_BASELINE_PROHIBITED_NODE_TYPES = frozenset({
    "n8n-nodes-base.code",
    "n8n-nodes-base.executeCommand",
    "n8n-nodes-base.httpRequest",
    "n8n-nodes-base.googleSheets",
    "n8n-nodes-base.gmail",
    "n8n-nodes-base.slack",
    "n8n-nodes-base.dataTable",
    "n8n-nodes-base.executeWorkflow",
    "n8n-nodes-base.webhook",
})


class ProhibitedOperationRule(ContractModel):
    rule_id: str
    node_type: str
    parameter_path: str
    prohibited_values: list[JsonValue] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_required_values(self):
        if not self.node_type.strip() or not self.parameter_path.strip():
            raise ValueError("prohibited operation nodeType and parameterPath must not be blank")
        return self


class TargetRuntimeProfile(ContractModel):
    schema_version: SchemaVersionV2
    profile_id: str
    profile_version: str
    runtime: Literal["n8n"]
    runtime_version: str
    known_node_versions: dict[str, list[int | float]]
    supported_credential_types: list[str]
    required_workflow_fields: list[str]
    prohibited_node_types: list[str]
    prohibited_operations: list[ProhibitedOperationRule]
    prohibited_policy_version: str
    metadata_version: str

    @model_validator(mode="after")
    def validate_runtime_profile(self):
        if (
            not _EXACT_RUNTIME_VERSION.fullmatch(self.runtime_version)
            or self.runtime_version != _TARGET_RUNTIME_VERSION
        ):
            raise ValueError("runtimeVersion must be an exact runtimeVersion")
        if any(
            len(set(versions)) != len(versions)
            for versions in self.known_node_versions.values()
        ):
            raise ValueError("duplicate known node version")
        if len(set(self.supported_credential_types)) != len(self.supported_credential_types):
            raise ValueError("duplicate supported credential type")
        if set(self.required_workflow_fields) != _REQUIRED_WORKFLOW_FIELDS:
            raise ValueError("requiredWorkflowFields must match the pinned export shape")
        if len(set(self.required_workflow_fields)) != len(self.required_workflow_fields):
            raise ValueError("duplicate requiredWorkflowFields")
        if len(set(self.prohibited_node_types)) != len(self.prohibited_node_types):
            raise ValueError("duplicate prohibited node type")
        if not set(self.prohibited_node_types) >= _BASELINE_PROHIBITED_NODE_TYPES:
            raise ValueError("baseline prohibited node types are required")
        rule_ids = [rule.rule_id for rule in self.prohibited_operations]
        if len(set(rule_ids)) != len(rule_ids):
            raise ValueError("duplicate ruleId")
        return self
