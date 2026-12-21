"""Real draft provider backed by teachonce_ai.drafting.

`teachonce_ai` is imported lazily so the backend still starts when the AI
package is not installed.
"""

from __future__ import annotations

import threading
from typing import Any

from app.draft_provider import (
    DraftProviderError,
    DraftResult,
    ProviderNotConfiguredError,
    ProviderTrialResult,
    Question,
    Step,
    TrialNotConfiguredError,
)

DEFAULT_TASK = "gmail-to-excel"

PROVIDER_ERROR_CODE = "provider_error"
PROVIDER_ERROR_MESSAGE = "Draft processing failed. Please try again."

_DRAFTING_ERROR_MAP: dict[str, tuple[str, str]] = {
    "UNKNOWN_TASK": ("task_not_supported", "This task is not supported yet."),
    "UNKNOWN_CAPABILITY": ("task_not_supported", "This task is not supported yet."),
    "UNSUPPORTED_OPERATIONS": ("task_not_supported", "This task is not supported yet."),
    "UNMAPPED_BLOCKING_ISSUE": ("task_not_supported", "This task is not supported yet."),
    "UNVERIFIED_STEP": ("task_not_supported", "This task is not supported yet."),
    "TOO_MANY_QUESTIONS": ("task_not_supported", "This task is not supported yet."),
    "PLAN_FAILED": ("ai_unavailable", "The AI could not be reached. Please try again."),
    "PLAN_CONTEXT_LIMIT": (
        "recording_too_long",
        "The recording is too long to draft. Please record a shorter example.",
    ),
    "AI_PERMISSION_DENIED": (
        "ai_forbidden",
        "This recording is not approved for AI use.",
    ),
    "INVALID_PACKET": (
        "record_again",
        "The recording could not be read. Please record again.",
    ),
    "STALE_PACKET": (
        "record_again",
        "The recording does not match this draft. Please record again.",
    ),
    "MISSING_REQUIRED_CONFIG": (
        "record_again",
        "Some details were missing from the recording. Please record again.",
    ),
    "INVALID_ANSWER": (
        "invalid_answer",
        "One of your answers could not be used. Please check your answers and try again.",
    ),
    "UNKNOWN_QUESTION": (
        "invalid_answer",
        "One of your answers did not match the current questions. Please try again.",
    ),
    "DUPLICATE_ANSWER": (
        "invalid_answer",
        "Please provide only one answer per question.",
    ),
    "INVALID_DRAFT": (
        "draft_outdated",
        "This draft is no longer valid. Start a new draft to try again.",
    ),
    "INVALID_DRAFT_ID": (
        "draft_outdated",
        "This draft is no longer valid. Start a new draft to try again.",
    ),
    "REVISION_MISMATCH": (
        "draft_outdated",
        "This draft is no longer valid. Start a new draft to try again.",
    ),
    "VERSION_MISMATCH": (
        "draft_outdated",
        "This draft is no longer valid. Start a new draft to try again.",
    ),
    "DRAFT_NOT_READY": (
        "draft_outdated",
        "This draft is no longer valid. Start a new draft to try again.",
    ),
}

_NOT_CONFIGURED_CODES = frozenset({"MODEL_NOT_CONFIGURED", "DEPENDENCIES_INVALID"})

_deps_lock = threading.Lock()
_cached_deps: dict[str, Any] = {}


def _import_drafting() -> Any:
    try:
        from teachonce_ai import drafting
    except ImportError:
        raise ProviderNotConfiguredError("AI drafting package is not installed.") from None
    return drafting


def _map_drafting_error(exc: Any) -> Exception:
    code = getattr(exc, "code", "")
    if code in _NOT_CONFIGURED_CODES:
        return ProviderNotConfiguredError("AI draft provider is not configured.")
    mapped = _DRAFTING_ERROR_MAP.get(code)
    if mapped is not None:
        return DraftProviderError(mapped[0], mapped[1])
    return DraftProviderError(PROVIDER_ERROR_CODE, PROVIDER_ERROR_MESSAGE)


def _get_dependencies(drafting: Any, task: str) -> Any:
    with _deps_lock:
        deps = _cached_deps.get(task)
        if deps is not None:
            return deps
        try:
            deps = drafting.load_drafting_dependencies(task=task)
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None
        _cached_deps[task] = deps
        return deps


def _to_backend_draft_result(ai_result: Any) -> DraftResult:
    steps = [
        Step(id=step.id, label=step.label, effect=step.effect, app=step.app)
        for step in ai_result.steps
    ]
    questions = [
        Question(
            id=q.id,
            text=q.text,
            reason=q.reason,
            answerType=q.answer_type.value if hasattr(q.answer_type, "value") else q.answer_type,
            options=list(q.options),
            required=q.required,
            suggestedAnswer=q.suggested_answer,
        )
        for q in ai_result.questions
    ]
    # Store the full AI DraftResult as a JSON string so Mongo keys are never an issue.
    return DraftResult(
        goal=ai_result.goal,
        steps=steps,
        questions=questions,
        state={
            "provider": "ai",
            "draft": ai_result.model_dump_json(by_alias=True),
        },
    )


class AiDraftProvider:
    """DraftProvider backed by teachonce_ai.drafting (enabled via TEACHONCE_DRAFT_PROVIDER=ai)."""

    def __init__(
        self,
        *,
        task: str = DEFAULT_TASK,
        dependencies: Any | None = None,
    ) -> None:
        self._task = task
        self._dependencies = dependencies

    def _deps(self, drafting: Any) -> Any:
        if self._dependencies is not None:
            return self._dependencies
        return _get_dependencies(drafting, self._task)

    def create_draft(self, packet: dict[str, Any], *, draft_id: str) -> DraftResult:
        drafting = _import_drafting()
        deps = self._deps(drafting)
        try:
            ai_result = drafting.create_draft(packet, draft_id=draft_id, dependencies=deps)
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None
        return _to_backend_draft_result(ai_result)

    def answer_questions(
        self,
        state: dict[str, Any],
        answers: list[dict[str, Any]],
        *,
        packet: dict[str, Any],
    ) -> DraftResult:
        drafting = _import_drafting()
        deps = self._deps(drafting)
        if not isinstance(state, dict) or state.get("provider") != "ai":
            raise DraftProviderError(
                "draft_outdated",
                "This draft is no longer valid. Start a new draft to try again.",
            )
        raw_draft = state.get("draft")
        if not isinstance(raw_draft, str):
            raise DraftProviderError(
                "draft_outdated",
                "This draft is no longer valid. Start a new draft to try again.",
            )
        try:
            restored = drafting.DraftResult.model_validate_json(raw_draft)
        except Exception:
            raise DraftProviderError(
                "draft_outdated",
                "This draft is no longer valid. Start a new draft to try again.",
            ) from None
        ai_answers = [{"id": item["questionId"], "value": item["value"]} for item in answers]
        try:
            ai_result = drafting.answer_questions(
                restored,
                ai_answers,
                packet=packet,
                dependencies=deps,
            )
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None
        return _to_backend_draft_result(ai_result)

    def run_trial(
        self,
        state: dict[str, Any],
        *,
        confirmation: dict[str, Any],
    ) -> ProviderTrialResult:
        raise TrialNotConfiguredError()
