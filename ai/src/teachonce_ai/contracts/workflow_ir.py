import re
from typing import Any

from pydantic import Field, field_validator, model_validator

from .common import ContractModel, SchemaVersion, reject_secret_payload

WRITE_CAPABILITIES = {"google_sheets.append_rows"}
APPROVAL_CAPABILITY = "approval.request"


def _require_logical_ref(value: str | None) -> str | None:
    if value is not None and re.fullmatch(r"conn_[A-Za-z0-9_-]+", value) is None:
        raise ValueError("connectionRef must be a logical connection reference")
    return value


class Trigger(ContractModel):
    capability: str
    connection_ref: str
    config: dict[str, Any]

    _validate_connection_ref = field_validator("connection_ref")(_require_logical_ref)
    _reject_secret_config = field_validator("config")(reject_secret_payload)


class WorkflowStep(ContractModel):
    step_id: str
    capability: str
    depends_on: list[str]
    connection_ref: str | None = None
    config: dict[str, Any]
    input_mapping: dict[str, str]
    evidence_action_ids: list[str]

    _validate_connection_ref = field_validator("connection_ref")(_require_logical_ref)
    _reject_secret_payloads = field_validator("config", "input_mapping")(reject_secret_payload)


class ErrorPolicy(ContractModel):
    default: str


class WorkflowSource(ContractModel):
    packet_id: str
    draft_id: str
    confirmed_question_ids: list[str]


class WorkflowIR(ContractModel):
    ir_version: SchemaVersion
    workflow_id: str
    revision: int = Field(ge=1)
    status: str
    name: str
    goal: str
    trigger: Trigger
    steps: list[WorkflowStep] = Field(min_length=1)
    error_policy: ErrorPolicy
    source: WorkflowSource

    @model_validator(mode="after")
    def validate_graph_and_safety(self):
        if self.status != "confirmed":
            raise ValueError("Workflow IR must be confirmed before validation")

        step_by_id = {step.step_id: step for step in self.steps}
        if len(step_by_id) != len(self.steps):
            raise ValueError("duplicate stepId")
        for step in self.steps:
            if any(dependency not in step_by_id for dependency in step.depends_on):
                raise ValueError("step references unknown dependency")

        state: dict[str, int] = {}
        for step_id in step_by_id:
            if state.get(step_id) == 2:
                continue
            stack = [(step_id, False)]
            while stack:
                current, exiting = stack.pop()
                if exiting:
                    state[current] = 2
                elif state.get(current) == 1:
                    raise ValueError("workflow graph contains cycle")
                elif state.get(current) != 2:
                    state[current] = 1
                    stack.append((current, True))
                    stack.extend(
                        (dependency, False)
                        for dependency in step_by_id[current].depends_on
                    )

        for step in self.steps:
            if step.capability not in WRITE_CAPABILITIES:
                continue
            pending = list(step.depends_on)
            visited: set[str] = set()
            while pending:
                ancestor = pending.pop()
                if ancestor in visited:
                    continue
                visited.add(ancestor)
                if step_by_id[ancestor].capability == APPROVAL_CAPABILITY:
                    break
                pending.extend(step_by_id[ancestor].depends_on)
            else:
                raise ValueError("write step requires an approval ancestor")
        return self
