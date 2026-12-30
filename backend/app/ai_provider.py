"""Real draft provider backed by teachonce_ai.drafting.

`teachonce_ai` is imported lazily so the backend still starts when the AI
package is not installed.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import Any

from pymongo.errors import PyMongoError

from app.connection_bindings import credential_id, mark_reconnect
from app.connection_evidence import ConnectionApp, connection_evidence
from app.core.config import settings
from app.draft_provider import (
    DraftProviderError,
    DraftResult,
    ProviderNotConfiguredError,
    ProviderTrialResult,
    Question,
    Step,
    TrialNotConfiguredError,
    TrialResult,
    TrialStep,
)
from app.trial_runner import (
    CommandRunner,
    PreviewResult,
    TrialExecutionResult,
    TrialSafetyError,
    prepare_trial_workflow,
    run_preview_workflow,
    run_trial_workflow,
    trial_workflow_id,
    validate_container_name,
)

DEFAULT_TASK = "gmail-to-excel"
SHEETS_TASK = "gmail-invoices-to-sheets"
logger = logging.getLogger(__name__)


def default_task() -> str:
    return SHEETS_TASK if settings.spreadsheet == "sheets" else DEFAULT_TASK


_GENERIC_UNSUPPORTED = "This task is not supported yet."


def _unsupported_message() -> str:
    """Say what can be built, so a refused recording shows what is missing."""
    sheet = "Google Sheet" if settings.spreadsheet == "sheets" else "Excel workbook"
    return (
        "TeachOnce can't build this yet. So far it builds one task: adding invoice "
        f"emails from Gmail to {'a' if sheet[0] == 'G' else 'an'} {sheet}. To try it, "
        f"record yourself opening such an email in Gmail and then your {sheet}."
    )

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
    "INVALID_CHANGE": (
        "invalid_change",
        "The change message could not be used. Please rephrase and try again.",
    ),
    "CHANGE_NOT_SUPPORTED": (
        "change_not_supported",
        "TeachOnce cannot make that change yet.",
    ),
}

_NOT_CONFIGURED_CODES = frozenset({"MODEL_NOT_CONFIGURED", "DEPENDENCIES_INVALID"})

_deps_lock = threading.Lock()
_cached_deps: dict[tuple[Any, ...], Any] = {}


def _import_drafting() -> Any:
    try:
        from teachonce_ai import drafting
    except ImportError:
        raise ProviderNotConfiguredError("AI drafting package is not installed.") from None
    return drafting


def _model_cache_key(task: str) -> tuple[Any, ...]:
    provider = settings.model_provider
    if provider == "codex_cli":
        return (
            task,
            provider,
            settings.codex_model,
            settings.codex_executable,
            settings.codex_timeout_seconds,
        )
    return (task, provider)


def _map_drafting_error(exc: Any) -> Exception:
    code = getattr(exc, "code", "")
    if code in _NOT_CONFIGURED_CODES:
        return ProviderNotConfiguredError("AI draft provider is not configured.")
    mapped = _DRAFTING_ERROR_MAP.get(code)
    if code == "UNSUPPORTED_OPERATIONS":
        # These messages are fixed texts written for the user.
        mapped = (mapped[0], getattr(exc, "message", "") or mapped[1])
    if mapped is not None:
        if mapped[1] == _GENERIC_UNSUPPORTED:
            mapped = (mapped[0], _unsupported_message())
        return DraftProviderError(mapped[0], mapped[1])
    return DraftProviderError(PROVIDER_ERROR_CODE, PROVIDER_ERROR_MESSAGE)


class _CodexAiModelAdapter:
    """Expose AI port error types without making app.codex_model depend on teachonce_ai."""

    def __init__(
        self,
        model: Any,
        *,
        error_cls: type[Exception],
        adapter_error_cls: type[Exception],
        malformed_error_cls: type[Exception],
    ) -> None:
        self._model = model
        self._error_cls = error_cls
        self._adapter_error_cls = adapter_error_cls
        self._malformed_error_cls = malformed_error_cls

    @property
    def model_id(self) -> str:
        return self._model.model_id

    def generate(
        self,
        request: dict[str, Any] | Any,
        *,
        max_output_tokens: int,
    ) -> Any:
        try:
            return self._model.generate(request, max_output_tokens=max_output_tokens)
        except self._error_cls as exc:
            if getattr(exc, "code", "") == "codex_malformed_output":
                raise self._malformed_error_cls(str(exc)) from None
            raise self._adapter_error_cls(str(exc)) from None


def _get_dependencies(drafting: Any, task: str) -> Any:
    cache_key = _model_cache_key(task)
    with _deps_lock:
        deps = _cached_deps.get(cache_key)
        if deps is not None:
            return deps
        model: Any | None = None
        if settings.model_provider == "codex_cli":
            from app.codex_model import CodexCliStructuredModel, CodexModelError
            from teachonce_ai.adapters.openrouter import (
                OpenRouterAdapterError,
                OpenRouterMalformedOutput,
            )
            from teachonce_ai.contracts.common import reject_secret_payload

            try:
                raw_model = CodexCliStructuredModel(
                    model_id=settings.codex_model,
                    executable=settings.codex_executable,
                    timeout_seconds=settings.codex_timeout_seconds,
                    secret_checker=reject_secret_payload,
                )
            except CodexModelError:
                raise ProviderNotConfiguredError(
                    "Local Codex CLI provider is not configured."
                ) from None
            model = _CodexAiModelAdapter(
                raw_model,
                error_cls=CodexModelError,
                adapter_error_cls=OpenRouterAdapterError,
                malformed_error_cls=OpenRouterMalformedOutput,
            )
        try:
            if model is not None:
                deps = drafting.load_drafting_dependencies(task=task, model=model)
            else:
                deps = drafting.load_drafting_dependencies(task=task)
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None
        _cached_deps[cache_key] = deps
        return deps


def _to_backend_draft_result(ai_result: Any) -> DraftResult:
    steps = [
        Step(
            id=step.id,
            label=step.label,
            effect=step.effect,
            app=step.app,
            origin=getattr(step, "origin", None),
        )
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
            currentAnswer=q.current_answer,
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


_DISABLED_TRIAL_CAPABILITIES = frozenset({"gmail.mark_processed", "gmail.send_message"})
_DISABLED_STEP_SUMMARY = "Happens after you approve."

_TRIAL_NO_EMAILS_MESSAGE = "No matching emails were found. Nothing was written."
_TRIAL_SUCCESS_MESSAGE = "Trial finished. Check the test workbook to confirm the added rows."
_TRIAL_SUCCESS_MESSAGE_SHEETS = (
    "Trial finished. Check the test Google Sheet to confirm the added rows."
)
_TRIAL_AUTH_EXPIRED_MESSAGE = "Sign-in expired. Reconnect your account and try again."
_TRIAL_ALREADY_THERE_MESSAGE = (
    "Every matching row is already in the test sheet. Nothing new was added."
)
_TRIAL_NOT_FOUND_MESSAGE = "The test workbook or worksheet could not be found."
_TRIAL_NOT_FOUND_MESSAGE_SHEETS = "The test Google Sheet or tab could not be found."
_TRIAL_TIMEOUT_MESSAGE = "Some rows may have been written. Check the test file."
_TRIAL_UNCONFIRMED_MESSAGE = "We could not confirm the trial. Check the test file."
_TRIAL_FAILED_MESSAGE = "The trial could not finish. Check the test file before trying again."


def _read_trial_settings() -> dict[str, str]:
    try:
        gmail_credential = credential_id("gmail", "trial")
        sheet_credential = credential_id(settings.spreadsheet, "trial")
    except PyMongoError:
        raise TrialNotConfiguredError("Trial settings are unavailable.") from None
    if settings.spreadsheet == "sheets":
        values = {
            "container": settings.trial_container_name.strip(),
            "gmailCredentialId": gmail_credential,
            "sheetsCredentialId": sheet_credential,
            "spreadsheetId": settings.trial_spreadsheet_id.strip(),
            "sheetName": settings.trial_sheet_name.strip(),
            "labelId": settings.trial_label_id.strip(),
        }
    else:
        values = {
            "container": settings.trial_container_name.strip(),
            "gmailCredentialId": gmail_credential,
            "excelCredentialId": sheet_credential,
            "workbookId": settings.trial_workbook_id.strip(),
            "worksheetId": settings.trial_worksheet_id.strip(),
            "labelId": settings.trial_label_id.strip(),
        }
    if any(not value for value in values.values()):
        raise TrialNotConfiguredError("Trial settings are incomplete.")
    return values


def _record_trial_auth_expiry(app: ConnectionApp, trial_cfg: dict[str, str]) -> None:
    reference = trial_cfg.get(f"{app}CredentialId")
    if not reference:
        return
    try:
        mark_reconnect(app, credential_id=reference, container=trial_cfg["container"])
    except PyMongoError as exc:
        logger.warning("Connection expiry could not be recorded: app=%s error_type=%s", app, type(exc).__name__)


def _step_capabilities(ai_result: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    wf_draft = getattr(ai_result, "workflow_draft", None)
    wf_steps = getattr(wf_draft, "steps", None) or []
    for step in wf_steps:
        seq = getattr(step, "sequence", None)
        cap = getattr(step, "capability", None)
        if seq is not None and isinstance(cap, str):
            mapping[f"step_{seq}"] = cap
    return mapping


def _map_execution_to_trial_result(
    ai_result: Any,
    execution: TrialExecutionResult,
    *,
    spreadsheet: str = "excel",
) -> TrialResult:
    is_sheets = spreadsheet == "sheets"
    finished_at = datetime.now(UTC).isoformat()
    capabilities = _step_capabilities(ai_result)
    steps: list[TrialStep] = []

    if execution.status == "succeeded":
        if execution.gmail_count == 0:
            for step in ai_result.steps:
                cap = capabilities.get(step.id, "")
                if cap in _DISABLED_TRIAL_CAPABILITIES:
                    steps.append(TrialStep(id=step.id, status="skipped", summary=_DISABLED_STEP_SUMMARY))
                elif cap in ("workflow.manual_start", "gmail.search_messages"):
                    summary = "No matching emails found." if cap == "gmail.search_messages" else "Done."
                    steps.append(TrialStep(id=step.id, status="succeeded", summary=summary))
                else:
                    steps.append(TrialStep(id=step.id, status="skipped", summary="No emails to add."))
            return TrialResult(
                status="succeeded",
                finishedAt=finished_at,
                steps=steps,
                rowsWritten=0,
                message=_TRIAL_NO_EMAILS_MESSAGE,
            )

        for step in ai_result.steps:
            cap = capabilities.get(step.id, "")
            if cap in _DISABLED_TRIAL_CAPABILITIES:
                steps.append(TrialStep(id=step.id, status="skipped", summary=_DISABLED_STEP_SUMMARY))
            elif cap == "gmail.search_messages":
                steps.append(TrialStep(id=step.id, status="succeeded", summary="Found matching emails."))
            elif cap == "microsoft_excel.append_rows":
                steps.append(
                    TrialStep(
                        id=step.id,
                        status="succeeded",
                        summary="Added rows to the test workbook.",
                    )
                )
            elif cap == "google_sheets.append_rows":
                steps.append(
                    TrialStep(
                        id=step.id,
                        status="succeeded",
                        summary="No new rows to add."
                        if execution.all_already_there
                        else "Added rows to the test Google Sheet.",
                    )
                )
            else:
                steps.append(TrialStep(id=step.id, status="succeeded", summary="Done."))
        return TrialResult(
            status="succeeded",
            finishedAt=finished_at,
            steps=steps,
            rowsWritten=max(0, execution.rows_written),
            message=_TRIAL_ALREADY_THERE_MESSAGE
            if execution.all_already_there
            else _TRIAL_SUCCESS_MESSAGE_SHEETS
            if is_sheets
            else _TRIAL_SUCCESS_MESSAGE,
        )

    if execution.status == "timeout":
        for step in ai_result.steps:
            cap = capabilities.get(step.id, "")
            if cap in _DISABLED_TRIAL_CAPABILITIES:
                steps.append(TrialStep(id=step.id, status="skipped", summary=_DISABLED_STEP_SUMMARY))
            elif cap == "workflow.manual_start":
                steps.append(TrialStep(id=step.id, status="succeeded", summary="Done."))
            else:
                steps.append(TrialStep(id=step.id, status="failed", summary="Did not finish in time."))
        return TrialResult(
            status="failed",
            finishedAt=finished_at,
            steps=steps,
            rowsWritten=max(0, execution.rows_written),
            message=_TRIAL_TIMEOUT_MESSAGE,
        )

    if execution.error_category == "auth_expired":
        message = _TRIAL_AUTH_EXPIRED_MESSAGE
    elif execution.error_category == "not_found":
        message = _TRIAL_NOT_FOUND_MESSAGE_SHEETS if is_sheets else _TRIAL_NOT_FOUND_MESSAGE
    elif execution.unconfirmed:
        message = _TRIAL_UNCONFIRMED_MESSAGE
    else:
        message = _TRIAL_FAILED_MESSAGE

    target_cap = (
        "gmail.search_messages"
        if execution.failed_node_type == "gmail"
        else "microsoft_excel.append_rows"
        if execution.failed_node_type == "excel"
        else "google_sheets.append_rows"
        if execution.failed_node_type == "sheets"
        else None
    )
    seen_failure = False
    for step in ai_result.steps:
        cap = capabilities.get(step.id, "")
        if cap in _DISABLED_TRIAL_CAPABILITIES:
            steps.append(TrialStep(id=step.id, status="skipped", summary=_DISABLED_STEP_SUMMARY))
        elif seen_failure:
            steps.append(TrialStep(id=step.id, status="skipped", summary="Skipped after failure."))
        elif (target_cap is not None and cap == target_cap) or (
            target_cap is None and cap != "workflow.manual_start"
        ):
            seen_failure = True
            steps.append(TrialStep(id=step.id, status="failed", summary="Step failed."))
        else:
            steps.append(TrialStep(id=step.id, status="succeeded", summary="Done."))

    return TrialResult(
        status="failed",
        finishedAt=finished_at,
        steps=steps,
        rowsWritten=max(0, execution.rows_written),
        message=message,
    )


def restore_ai_draft(drafting: Any, state: dict[str, Any]) -> Any:
    """Restore a persisted AI DraftResult from opaque provider state."""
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
        return drafting.DraftResult.model_validate_json(raw_draft)
    except Exception:
        raise DraftProviderError(
            "draft_outdated",
            "This draft is no longer valid. Start a new draft to try again.",
        ) from None


def extract_confirmed_send_to(ai_result: Any) -> str | None:
    """Return the confirmed Gmail summary recipient from an AI DraftResult, if present."""
    workflow_draft = getattr(ai_result, "workflow_draft", None)
    steps = getattr(workflow_draft, "steps", None) or []
    for step in steps:
        if getattr(step, "capability", None) != "gmail.send_message":
            continue
        for field in getattr(step, "config", None) or []:
            if getattr(field, "field_path", None) == "sendTo":
                value = getattr(field, "value", None)
                if isinstance(value, str) and value.strip() and not value.startswith("="):
                    return value.strip()
    return None


class AiDraftProvider:
    """DraftProvider backed by teachonce_ai.drafting (enabled via TEACHONCE_DRAFT_PROVIDER=ai)."""

    def __init__(
        self,
        *,
        task: str | None = None,
        dependencies: Any | None = None,
        trial_runner: CommandRunner | None = None,
    ) -> None:
        self._task = task
        self._dependencies = dependencies
        self._trial_runner = trial_runner

    def _deps(self, drafting: Any) -> Any:
        if self._dependencies is not None:
            return self._dependencies
        return _get_dependencies(drafting, self._task or default_task())

    def outdated_reason(self, state: dict[str, Any]) -> str | None:
        """Never guesses: anything that cannot be checked counts as usable."""
        try:
            drafting = _import_drafting()
            return drafting.outdated_reason(
                restore_ai_draft(drafting, state), self._deps(drafting)
            )
        except Exception:
            return None

    def create_draft(self, packet: dict[str, Any], *, draft_id: str) -> DraftResult:
        drafting = _import_drafting()
        deps = self._deps(drafting)
        try:
            ai_result = drafting.create_draft(packet, draft_id=draft_id, dependencies=deps)
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None
        return _to_backend_draft_result(ai_result)

    def _restore_ai_draft(self, drafting: Any, state: dict[str, Any]) -> Any:
        return restore_ai_draft(drafting, state)

    def answer_questions(
        self,
        state: dict[str, Any],
        answers: list[dict[str, Any]],
        *,
        packet: dict[str, Any],
    ) -> DraftResult:
        drafting = _import_drafting()
        deps = self._deps(drafting)
        restored = self._restore_ai_draft(drafting, state)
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

    def propose_change(
        self,
        state: dict[str, Any],
        message: str,
        *,
        packet: dict[str, Any],
        draft_id: str,
    ) -> DraftResult:
        drafting = _import_drafting()
        deps = self._deps(drafting)
        restored = self._restore_ai_draft(drafting, state)
        try:
            ai_result = drafting.propose_change(
                restored,
                message,
                packet=packet,
                draft_id=draft_id,
                dependencies=deps,
            )
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None
        return _to_backend_draft_result(ai_result)

    def preview_trial(self, state: dict[str, Any]) -> PreviewResult:
        if settings.spreadsheet != "sheets":
            raise PreviewUnavailableError()
        trial_cfg = _read_trial_settings()
        drafting = _import_drafting()
        deps = self._deps(drafting)
        restored = self._restore_ai_draft(drafting, state)
        draft_id = str(restored.workflow_draft.draft_id)
        try:
            validate_container_name(trial_cfg["container"])
            compiled = drafting.build_trial_workflow(
                restored,
                confirmation={
                    "confirmed": True,
                    "actorId": "teachonce-user",
                    "confirmedAt": datetime.now(UTC).isoformat(),
                },
                dependencies=deps,
                container=trial_cfg["container"],
            )
            setup_ids = {
                key: trial_cfg[key]
                for key in (
                    "gmailCredentialId", "sheetsCredentialId",
                    "spreadsheetId", "sheetName", "labelId",
                )
            }
            prepared = prepare_trial_workflow(
                drafting.apply_trial_setup(compiled, setup_ids),
                workflow_id=trial_workflow_id(draft_id),
                timezone=settings.trial_timezone,
                preview=True,
            )
            result = run_preview_workflow(
                prepared,
                container=trial_cfg["container"],
                draft_id=draft_id,
                expected_gmail_credential_id=trial_cfg["gmailCredentialId"],
                expected_sheets_credential_id=trial_cfg["sheetsCredentialId"],
                timeout_seconds=settings.trial_timeout_seconds,
                runner=self._trial_runner,
            )
            if result.status == "failed" and result.error_category == "auth_expired":
                _record_trial_auth_expiry("gmail", trial_cfg)
            return result
        except TrialSafetyError:
            return PreviewResult(status="failed", error_category="other")
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None

    def run_trial(
        self,
        state: dict[str, Any],
        *,
        confirmation: dict[str, Any],
    ) -> ProviderTrialResult:
        trial_cfg = _read_trial_settings()
        drafting = _import_drafting()
        deps = self._deps(drafting)
        restored = self._restore_ai_draft(drafting, state)

        mode = settings.spreadsheet
        is_sheets = mode == "sheets"
        draft_id = str(restored.workflow_draft.draft_id)
        confirm_payload = {
            "confirmed": bool(confirmation.get("confirmed")),
            "actorId": confirmation.get("actorId") or "teachonce-user",
            "confirmedAt": confirmation.get("confirmedAt") or datetime.now(UTC).isoformat(),
        }
        if is_sheets:
            setup_ids = {
                "gmailCredentialId": trial_cfg["gmailCredentialId"],
                "sheetsCredentialId": trial_cfg["sheetsCredentialId"],
                "spreadsheetId": trial_cfg["spreadsheetId"],
                "sheetName": trial_cfg["sheetName"],
                "labelId": trial_cfg["labelId"],
            }
        else:
            setup_ids = {
                "gmailCredentialId": trial_cfg["gmailCredentialId"],
                "excelCredentialId": trial_cfg["excelCredentialId"],
                "workbookId": trial_cfg["workbookId"],
                "worksheetId": trial_cfg["worksheetId"],
                "labelId": trial_cfg["labelId"],
            }
        try:
            validate_container_name(trial_cfg["container"])
            compiled = drafting.build_trial_workflow(
                restored,
                confirmation=confirm_payload,
                dependencies=deps,
                container=trial_cfg["container"],
            )
            setup_wf = drafting.apply_trial_setup(compiled, setup_ids)
            prepared = prepare_trial_workflow(
                setup_wf,
                workflow_id=trial_workflow_id(draft_id),
                timezone=settings.trial_timezone,
            )
            if is_sheets:
                execution = run_trial_workflow(
                    prepared,
                    container=trial_cfg["container"],
                    draft_id=draft_id,
                    spreadsheet="sheets",
                    expected_spreadsheet_id=trial_cfg["spreadsheetId"],
                    expected_sheet_name=trial_cfg["sheetName"],
                    expected_gmail_credential_id=trial_cfg["gmailCredentialId"],
                    expected_sheets_credential_id=trial_cfg["sheetsCredentialId"],
                    timeout_seconds=settings.trial_timeout_seconds,
                    runner=self._trial_runner,
                )
            else:
                execution = run_trial_workflow(
                    prepared,
                    container=trial_cfg["container"],
                    draft_id=draft_id,
                    expected_workbook_id=trial_cfg["workbookId"],
                    expected_worksheet_id=trial_cfg["worksheetId"],
                    expected_gmail_credential_id=trial_cfg["gmailCredentialId"],
                    expected_excel_credential_id=trial_cfg["excelCredentialId"],
                    timeout_seconds=settings.trial_timeout_seconds,
                    runner=self._trial_runner,
                )
        except TrialSafetyError:
            execution = TrialExecutionResult(status="failed", error_category="other")
        except drafting.DraftingError as exc:
            raise _map_drafting_error(exc) from None

        if execution.status == "failed" and execution.error_category == "auth_expired":
            if execution.failed_node_type in ("gmail", "sheets"):
                _record_trial_auth_expiry(execution.failed_node_type, trial_cfg)

        trial_result = _map_execution_to_trial_result(restored, execution, spreadsheet=mode)
        verified = {}
        if execution.status == "succeeded" and not execution.unconfirmed:
            if execution.gmail_count is not None:
                verified["gmail"] = connection_evidence(
                    "gmail", trial_cfg["container"], trial_cfg["gmailCredentialId"],
                )
            if execution.rows_written > 0:
                if is_sheets:
                    verified["sheets"] = connection_evidence(
                        "sheets", trial_cfg["container"], trial_cfg["sheetsCredentialId"],
                    )
                else:
                    verified["excel"] = connection_evidence(
                        "excel", trial_cfg["container"], trial_cfg["excelCredentialId"],
                    )
        return ProviderTrialResult(
            trialResult=trial_result, state=dict(state), verifiedConnections=verified,
        )
