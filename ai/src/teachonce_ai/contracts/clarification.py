from enum import StrEnum

from pydantic import Field, JsonValue, model_validator

from .common import ContractModel, SchemaVersion


class AnswerType(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    BOOLEAN = "boolean"
    SINGLE_SELECT = "single_select"
    MULTI_SELECT = "multi_select"
    CONNECTION = "connection"


class ClarificationQuestion(ContractModel):
    schema_version: SchemaVersion
    question_id: str
    key: str
    prompt: str
    reason: str
    affects: list[str] = Field(min_length=1)
    answer_type: AnswerType
    required: bool
    suggested_answer: JsonValue | None = None
    options: list[JsonValue] = Field(default_factory=list)
    evidence_action_ids: list[str]

    @model_validator(mode="after")
    def require_select_options(self):
        if (
            self.answer_type in {AnswerType.SINGLE_SELECT, AnswerType.MULTI_SELECT}
            and not self.options
        ):
            raise ValueError("select question requires options")
        return self


class ClarificationAnswer(ContractModel):
    question_id: str
    value: JsonValue
    answered_by: str
    answered_at: str
