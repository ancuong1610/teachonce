import re
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from ..n8n_versions import is_supported_n8n_version
from .common import ContractModel, SchemaVersionV2

_EXACT_RUNTIME_VERSION = re.compile(
    r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_REQUIRED_WORKFLOW_FIELDS = frozenset({
    "name",
    "nodes",
    "active",
    "pinData",
    "settings",
    "nodeGroups",
    "connections",
})
BASELINE_PROHIBITED_NODE_TYPES = frozenset({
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
_IMMUTABLE_PROHIBITED_NODE_TYPES = frozenset({
    "n8n-nodes-base.code",
    "n8n-nodes-base.executeCommand",
    "n8n-nodes-base.httpRequest",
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


class ReviewNodeBinding(ContractModel):
    capability_id: str
    node_type: str

    @model_validator(mode="after")
    def validate_binding(self):
        if not self.capability_id.strip():
            raise ValueError("review capabilityId must not be blank")
        if not self.node_type.strip():
            raise ValueError("review nodeType must not be blank")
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
    artifact_mode: Literal["safe", "review"] = "safe"
    review_node_bindings: list[ReviewNodeBinding] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_runtime_profile(self):
        if (
            not _EXACT_RUNTIME_VERSION.fullmatch(self.runtime_version)
            or not is_supported_n8n_version(self.runtime_version)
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
        if self.artifact_mode == "safe":
            if not set(self.prohibited_node_types) >= BASELINE_PROHIBITED_NODE_TYPES:
                raise ValueError("baseline prohibited node types are required")
            if self.review_node_bindings:
                raise ValueError("safe profile must not contain review node bindings")
        else:
            if self.supported_credential_types:
                raise ValueError("review profile must not support credentials")
            binding_types = {binding.node_type for binding in self.review_node_bindings}
            if binding_types - set(self.known_node_versions):
                raise ValueError("review nodeType must have known versions")
            required_prohibitions = BASELINE_PROHIBITED_NODE_TYPES - binding_types
            if not set(self.prohibited_node_types) >= required_prohibitions:
                raise ValueError("review baseline prohibited node types are required")
            if not set(self.prohibited_node_types) >= _IMMUTABLE_PROHIBITED_NODE_TYPES:
                raise ValueError("immutable prohibited node types are required")
            if set(self.prohibited_node_types) & binding_types:
                raise ValueError("review node types must not be prohibited")
            capability_ids = [binding.capability_id for binding in self.review_node_bindings]
            if len(set(capability_ids)) != len(capability_ids):
                raise ValueError("duplicate review capabilityId")
        rule_ids = [rule.rule_id for rule in self.prohibited_operations]
        if len(set(rule_ids)) != len(rule_ids):
            raise ValueError("duplicate ruleId")
        return self
