from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.connection_evidence import ConnectionApp
from app.core.config import settings

Effect = Literal["read", "write", "send"]
AppName = Literal["gmail", "excel", "sheets"]
StepOrigin = Literal["recorded", "added"]
AnswerType = Literal["text", "number", "boolean", "single_select", "multi_select", "connection"]
TrialStatus = Literal["succeeded", "failed"]
TrialStepStatus = Literal["succeeded", "failed", "skipped"]


class ProviderNotConfiguredError(RuntimeError):
    """Raised when no AI draft provider is configured."""


class TrialNotConfiguredError(RuntimeError):
    """Raised when trial runs are not configured yet."""


class PreviewUnavailableError(RuntimeError):
    """Raised when this setup cannot show a preview (only Google Sheets can)."""


class DraftProviderError(RuntimeError):
    """Raised when a draft provider fails with a safe user-facing code and message."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


class ProviderStrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Step(ProviderStrictModel):
    id: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=300)
    effect: Effect
    app: AppName | None = None
    origin: StepOrigin | None = None


class Question(ProviderStrictModel):
    id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)
    answerType: AnswerType
    options: list[Any] = Field(default_factory=list)
    required: bool = True
    suggestedAnswer: Any = None
    currentAnswer: Any = None

    @model_validator(mode="after")
    def _validate_options(self) -> "Question":
        if (
            self.answerType == "single_select"
            or (self.answerType == "multi_select" and self.required)
        ) and not self.options:
            raise ValueError("options must be non-empty for single_select and required multi_select")
        return self


class DraftResult(ProviderStrictModel):
    goal: str = Field(min_length=1, max_length=500)
    steps: list[Step] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list, max_length=5)
    state: dict[str, Any]

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> "DraftResult":
        question_ids = [q.id for q in self.questions]
        if len(question_ids) != len(set(question_ids)):
            raise ValueError("Duplicate question id")
        step_ids = [s.id for s in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("Duplicate step id")
        return self


class TrialStep(ProviderStrictModel):
    id: str = Field(min_length=1, max_length=128)
    status: TrialStepStatus
    summary: str = Field(min_length=1, max_length=300)


class TrialResult(ProviderStrictModel):
    status: TrialStatus
    finishedAt: str = Field(min_length=1, max_length=64)
    steps: list[TrialStep] = Field(default_factory=list)
    rowsWritten: int = Field(ge=0)
    message: str = Field(min_length=1, max_length=500)


class ProviderTrialResult(ProviderStrictModel):
    trialResult: TrialResult
    state: dict[str, Any]
    verifiedConnections: dict[ConnectionApp, str] = Field(default_factory=dict)


class DraftProvider(Protocol):
    def create_draft(self, packet: dict[str, Any], *, draft_id: str) -> DraftResult: ...

    def answer_questions(
        self,
        state: dict[str, Any],
        answers: list[dict[str, Any]],
        *,
        packet: dict[str, Any],
    ) -> DraftResult: ...

    def propose_change(
        self,
        state: dict[str, Any],
        message: str,
        *,
        packet: dict[str, Any],
        draft_id: str,
    ) -> DraftResult: ...

    def run_trial(
        self,
        state: dict[str, Any],
        *,
        confirmation: dict[str, Any],
    ) -> ProviderTrialResult: ...

    def preview_trial(self, state: dict[str, Any]) -> Any:
        """Read one real email and return the row it would add. Writes and stores nothing."""
        ...


class UnavailableDraftProvider:
    def preview_trial(self, state: dict[str, Any]) -> Any:
        raise PreviewUnavailableError()

    def create_draft(self, packet: dict[str, Any], *, draft_id: str) -> DraftResult:
        raise ProviderNotConfiguredError()

    def answer_questions(
        self,
        state: dict[str, Any],
        answers: list[dict[str, Any]],
        *,
        packet: dict[str, Any],
    ) -> DraftResult:
        raise ProviderNotConfiguredError()

    def propose_change(
        self,
        state: dict[str, Any],
        message: str,
        *,
        packet: dict[str, Any],
        draft_id: str,
    ) -> DraftResult:
        raise ProviderNotConfiguredError()

    def run_trial(
        self,
        state: dict[str, Any],
        *,
        confirmation: dict[str, Any],
    ) -> ProviderTrialResult:
        raise ProviderNotConfiguredError()


_SIMULATED_GOAL = "Copy new Gmail invoice emails into an Excel online sheet and notify you."

_SIMULATED_STEPS = [
    Step(id="s1", label="Find new invoice emails in Gmail", effect="read", app="gmail"),
    Step(id="s2", label="Download each invoice spreadsheet attachment", effect="read", app="gmail"),
    Step(id="s3", label="Extract invoice rows from the attachment", effect="read", app="excel"),
    Step(id="s4", label="Skip invoices already listed in the workbook", effect="read", app="excel"),
    Step(id="s5", label="Append new invoice rows to Excel online", effect="write", app="excel"),
    Step(id="s6", label="Send a summary email with the added count", effect="send", app="gmail"),
]


class SimulatedDraftProvider:
    def preview_trial(self, state: dict[str, Any]) -> Any:
        # Preview values must come from a real read, so nothing is made up here.
        raise PreviewUnavailableError()

    """Deterministic local provider enabled only via TEACHONCE_DRAFT_PROVIDER=simulated."""

    def create_draft(self, packet: dict[str, Any], *, draft_id: str) -> DraftResult:
        question = Question(
            id="q_duplicates",
            text="How should duplicate invoice numbers be handled?",
            reason="Avoid adding the same invoice row to the Excel online sheet twice.",
            answerType="single_select",
            options=["Skip duplicates", "Append anyway"],
            required=True,
            suggestedAnswer="Skip duplicates",
        )
        return DraftResult(
            goal=_SIMULATED_GOAL,
            steps=[],
            questions=[question],
            state={
                "provider": "simulated",
                "draftId": draft_id,
                "stage": "needs_answers",
            },
        )

    def answer_questions(
        self,
        state: dict[str, Any],
        answers: list[dict[str, Any]],
        *,
        packet: dict[str, Any],
    ) -> DraftResult:
        return DraftResult(
            goal=_SIMULATED_GOAL,
            steps=list(_SIMULATED_STEPS),
            questions=[],
            state={
                **state,
                "stage": "ready",
                "answers": answers,
            },
        )

    def propose_change(
        self,
        state: dict[str, Any],
        message: str,
        *,
        packet: dict[str, Any],
        draft_id: str,
    ) -> DraftResult:
        question = Question(
            id="q_columns",
            text="Which details should be added as columns?",
            reason="These columns are written for each matching email.",
            answerType="multi_select",
            options=["From", "Subject", "Received date"],
            required=True,
            suggestedAnswer=["From", "Subject"],
            currentAnswer=["From", "Subject", "Received date"],
        )
        return DraftResult(
            goal=_SIMULATED_GOAL,
            steps=list(_SIMULATED_STEPS),
            questions=[question],
            state={
                "provider": "simulated",
                "draftId": draft_id,
                "stage": "needs_answers",
            },
        )

    def run_trial(
        self,
        state: dict[str, Any],
        *,
        confirmation: dict[str, Any],
    ) -> ProviderTrialResult:
        finished_at = datetime.now(UTC).isoformat()
        trial_steps = [
            TrialStep(id=step.id, status="succeeded", summary=f"Simulated: {step.label}")
            for step in _SIMULATED_STEPS
        ]
        result = TrialResult(
            status="succeeded",
            finishedAt=finished_at,
            steps=trial_steps,
            rowsWritten=2,
            message="Simulated trial completed. No emails were sent and no real rows were written.",
        )
        return ProviderTrialResult(
            trialResult=result,
            state={
                **state,
                "stage": "tested",
                "lastConfirmed": bool(confirmation.get("confirmed")),
            },
        )


def get_draft_provider() -> DraftProvider:
    if settings.draft_provider == "simulated":
        return SimulatedDraftProvider()
    if settings.draft_provider == "ai":
        from app.ai_provider import AiDraftProvider

        return AiDraftProvider()
    return UnavailableDraftProvider()
