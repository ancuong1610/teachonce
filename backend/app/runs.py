"""Approved, explicitly triggered workflow executions."""

import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache, partial, wraps
from threading import Thread
from typing import Annotated, Any, Callable, Literal, Protocol
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import Field
from pymongo import DESCENDING, ReturnDocument, WriteConcern
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.activation import ACTIVATION_DRIFT, ensure_activation, ledger_account
from app.ai_provider import (
    _get_dependencies,
    _import_drafting,
    default_task,
    extract_confirmed_send_to,
    restore_ai_draft,
)
from app.connection_bindings import connection_snapshot, credential_id, mark_reconnect
from app.connection_evidence import ConnectionApp, connection_evidence
from app.core.config import settings
from app.draft_provider import DraftProviderError, ProviderNotConfiguredError, ProviderStrictModel
from app.drafts import (
    OUTDATED_CODE,
    STALE_REVISION_DETAIL,
    StrictRequest,
    _get_draft_or_404,
    _outdated_reason,
    drafts_collection,
)
from app.lineage import lineage_id
from app.live_jobs import run_per_email, summary_reconnect, summary_sent, summary_workflow
from app.live_ledger import LiveLedger, ledger_collection
from app.live_runner import (
    LIVE_LOCK_WAIT_SECONDS,
    MAX_NOTIFICATION_EMAIL_TIMEOUT_SECONDS,
    live_workflow_id,
    prepare_live_workflow,
    run_live_workflow,
    send_failure_email,
    send_no_new_invoices_email,
    validate_live_workflow,
)
from app.trial_runner import (
    CONTAINER_KILL_GRACE_SECONDS,
    MIN_TRIAL_TIMEOUT_SECONDS,
    TrialSafetyError,
    execute_workflow_in_container,
    max_live_duration_seconds,
    validate_container_name,
)

logger = logging.getLogger(__name__)

ID_PATTERN = re.compile(r"[0-9a-f]{32}")
STORAGE_ERROR = "Run storage unavailable"
ACTIVE_RUN = {"code": "run_active", "message": "This draft already has a run that is active or needs review"}
SETUP_ERROR = "Live runs are not set up yet"
SETUP_ERROR_DETAIL = {"code": "run_not_configured", "message": SETUP_ERROR}
RUN_ERRORS = {
    "run_busy": "Another run is currently using the executor. Nothing was written.",
    "run_failed": "The run failed. Check the workbook and mail before trying again.",
    "run_outcome_unknown": (
        "The run outcome could not be confirmed. Check the workbook, mail and executor "
        "before starting another run."
    ),
    "run_skipped": "This run was skipped because it could not start.",
    "draft_changed": "The draft approval changed before the run could start.",
    "schedule_changed": "The schedule changed before the run could start.",
    "activation_drift": ACTIVATION_DRIFT["message"],
}
_RUN_ERRORS_SHEETS = {
    **RUN_ERRORS,
    "run_failed": "The run failed. Check the Google Sheet and mail before trying again.",
    "run_outcome_unknown": (
        "The run outcome could not be confirmed. Check the Google Sheet, mail and executor "
        "before starting another run."
    ),
}


def _run_error_message(code: str | None) -> str | None:
    if code is None:
        return None
    table = _RUN_ERRORS_SHEETS if settings.spreadsheet == "sheets" else RUN_ERRORS
    return table.get(code)
ACKNOWLEDGE_MARGIN_MS = CONTAINER_KILL_GRACE_SECONDS * 1000
COMPILE_BUDGET_SECONDS = 120
PER_EMAIL_BUDGET_SECONDS = 1800  # one job per email; what does not fit waits for the next run
ACCOUNT_NEEDED = {
    "code": "connection_needed", "app": "gmail",
    "message": "Connect gmail in Apps before a real run, so TeachOnce knows which emails it already wrote.",
}
_RUN_DEADLINE_AT_MS: ContextVar[int | None] = ContextVar("_RUN_DEADLINE_AT_MS", default=None)
_RUN_BEFORE_EXECUTE: ContextVar[Callable[[], bool] | None] = ContextVar("_RUN_BEFORE_EXECUTE", default=None)


class RunRoute(APIRoute):
    invalid_request_detail = "Invalid run request"
    def get_route_handler(self):
        handler = super().get_route_handler()

        @wraps(handler)
        async def validate(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, self.invalid_request_detail) from None

        return validate


router = APIRouter(prefix="/api/v1", route_class=RunRoute)


class StartRunRequest(StrictRequest):
    revision: int = Field(ge=1, le=2**63 - 1)


class RunCounts(ProviderStrictModel):
    found: int = Field(default=0, ge=0, le=2**63 - 1)
    written: int = Field(default=0, ge=0, le=2**63 - 1)
    skipped: int = Field(default=0, ge=0, le=2**63 - 1)


class HeldEmail(ProviderStrictModel):
    """An email not written again because an earlier append could not be confirmed."""

    sender: str
    subject: str


class RunOutcome(ProviderStrictModel):
    """The executor must prove it has stopped before returning a terminal result."""

    status: Literal["succeeded", "failed", "unknown"]
    counts: RunCounts = Field(default_factory=RunCounts)
    verified_apps: list[ConnectionApp] = Field(default_factory=list)
    error_code: Literal["run_busy", "run_failed", "run_outcome_unknown", "activation_drift"] | None = None
    held: list[HeldEmail] | None = None  # set only by the one-email-at-a-time path
    not_done: int = 0
    summary_sent: bool = False
    reconnect_app: Literal["gmail", "sheets"] | None = None


@dataclass(frozen=True)
class LiveRunSettings:
    container: str
    gmail_credential_id: str
    excel_credential_id: str = ""
    workbook_id: str = ""
    worksheet_id: str = ""
    label_id: str = ""
    timeout_seconds: int = 300
    spreadsheet: Literal["excel", "sheets"] = "excel"
    sheets_credential_id: str = ""
    spreadsheet_id: str = ""
    sheet_name: str = ""

    def evidence_for(self, app: ConnectionApp) -> str:
        if app == "gmail":
            credential_id = self.gmail_credential_id
        elif app == "sheets":
            credential_id = self.sheets_credential_id
        else:
            credential_id = self.excel_credential_id
        return connection_evidence(app, self.container, credential_id)


class RunRunner(Protocol):
    def __call__(
        self, *, run_id: str, draft_id: str, revision: int, state: dict[str, Any]
    ) -> RunOutcome: ...


class LiveRunNotConfiguredError(RuntimeError):
    """Live workflow setup or executor is unavailable."""


def _live_settings() -> LiveRunSettings:
    if not settings.live_run_enabled:
        raise LiveRunNotConfiguredError()
    if settings.spreadsheet == "sheets":
        setup = LiveRunSettings(
            container=settings.live_run_container_name.strip(),
            gmail_credential_id=credential_id("gmail", "live"),
            label_id=settings.live_run_label_id.strip(),
            timeout_seconds=settings.live_run_timeout_seconds,
            spreadsheet="sheets",
            sheets_credential_id=credential_id("sheets", "live"),
            spreadsheet_id=settings.live_run_spreadsheet_id.strip(),
            sheet_name=settings.live_run_sheet_name.strip(),
        )
        if not all((
            setup.container,
            setup.gmail_credential_id,
            setup.sheets_credential_id,
            setup.spreadsheet_id,
            setup.sheet_name,
            setup.label_id,
        )):
            raise LiveRunNotConfiguredError()
        return setup

    setup = LiveRunSettings(
        container=settings.live_run_container_name.strip(),
        gmail_credential_id=credential_id("gmail", "live"),
        excel_credential_id=credential_id("excel", "live"),
        workbook_id=settings.live_run_workbook_id.strip(),
        worksheet_id=settings.live_run_worksheet_id.strip(),
        label_id=settings.live_run_label_id.strip(),
        timeout_seconds=settings.live_run_timeout_seconds,
        spreadsheet="excel",
    )
    if not all((
        setup.container,
        setup.gmail_credential_id,
        setup.excel_credential_id,
        setup.workbook_id,
        setup.worksheet_id,
        setup.label_id,
    )):
        raise LiveRunNotConfiguredError()

    return setup


def _build_run_executor(
    setup: LiveRunSettings,
    drafting: Any,
    deps: Any,
) -> RunRunner:
    if setup.spreadsheet == "sheets":
        setup_ids = {
            "gmailCredentialId": setup.gmail_credential_id,
            "sheetsCredentialId": setup.sheets_credential_id,
            "spreadsheetId": setup.spreadsheet_id,
            "sheetName": setup.sheet_name,
            "labelId": setup.label_id,
        }
    else:
        setup_ids = {
            "gmailCredentialId": setup.gmail_credential_id,
            "excelCredentialId": setup.excel_credential_id,
            "workbookId": setup.workbook_id,
            "worksheetId": setup.worksheet_id,
            "labelId": setup.label_id,
        }

    def execute(
        *,
        run_id: str,
        draft_id: str,
        revision: int,
        state: dict[str, Any],
        deadline_at_ms: int | None = None,
    ) -> RunOutcome:
        effective_deadline_ms = (
            deadline_at_ms if deadline_at_ms is not None else _RUN_DEADLINE_AT_MS.get()
        )
        try:
            restored = restore_ai_draft(drafting, state)
            send_to = extract_confirmed_send_to(restored)
            if not send_to:
                return RunOutcome(status="failed", error_code="run_failed")
            confirm_payload = {
                "confirmed": True,
                "actorId": "teachonce-user",
                "confirmedAt": _timestamp(),
            }
            compiled = drafting.build_run_workflow(
                restored,
                confirmation=confirm_payload,
                setup=setup_ids,
                dependencies=deps,
                container=setup.container,
            )
            prepared = prepare_live_workflow(
                compiled,
                workflow_id=live_workflow_id(),
                timezone=settings.trial_timezone,
            )
            required_ms = (
                max_live_duration_seconds(
                    setup.timeout_seconds, lock_wait_seconds=LIVE_LOCK_WAIT_SECONDS,
                )
                * 1000
            )
            if effective_deadline_ms is not None and effective_deadline_ms - _now_ms() < required_ms:
                return RunOutcome(status="failed", error_code="run_failed")
            if setup.spreadsheet == "sheets":
                return _run_sheets_per_email(
                    setup, prepared, send_to=send_to, run_id=run_id, draft_id=draft_id,
                    deadline_ms=effective_deadline_ms, required_ms=required_ms,
                )
            else:
                result = run_live_workflow(
                    prepared,
                    container=setup.container,
                    expected_workbook_id=setup.workbook_id,
                    expected_worksheet_id=setup.worksheet_id,
                    expected_gmail_credential_id=setup.gmail_credential_id,
                    expected_excel_credential_id=setup.excel_credential_id,
                    expected_label_id=setup.label_id,
                    expected_send_to=send_to,
                    timeout_seconds=setup.timeout_seconds,
                    lock_timeout_seconds=LIVE_LOCK_WAIT_SECONDS,
                )
        except (DraftProviderError, TrialSafetyError):
            return RunOutcome(status="failed", error_code="run_failed")
        except drafting.DraftingError:
            return RunOutcome(status="failed", error_code="run_failed")

        return RunOutcome(
            status=result.status,
            counts=RunCounts(found=result.found, written=result.written, skipped=result.skipped),
            verified_apps=list(result.verified_apps),
            error_code=result.error_code,
        )

    return execute


def _run_sheets_per_email(
    setup: LiveRunSettings,
    prepared: dict[str, Any],
    *,
    send_to: str,
    run_id: str,
    draft_id: str,
    deadline_ms: int | None,
    required_ms: int,
) -> RunOutcome:
    guard = _RUN_BEFORE_EXECUTE.get()
    account = ledger_account(setup)
    if guard is None or account is None:
        return RunOutcome(status="failed", error_code="run_failed")
    validate_live_workflow(
        prepared,
        spreadsheet="sheets",
        expected_spreadsheet_id=setup.spreadsheet_id,
        expected_sheet_name=setup.sheet_name,
        expected_gmail_credential_id=setup.gmail_credential_id,
        expected_sheets_credential_id=setup.sheets_credential_id,
        expected_label_id=setup.label_id,
        expected_send_to=send_to,
    )
    drafts = drafts_collection()
    lineage = lineage_id(drafts, _get_draft_or_404(drafts, draft_id))

    def has_time(needed_ms: int) -> bool:
        return guard() and (deadline_ms is None or deadline_ms - _now_ms() >= needed_ms)

    def execute(job, before_execute=guard):
        return execute_workflow_in_container(
            job, container=setup.container, workflow_id=job["id"],
            timeout_seconds=setup.timeout_seconds, lock_timeout_seconds=LIVE_LOCK_WAIT_SECONDS,
            temp_prefix="teachonce-live", before_execute=before_execute,
        )

    result = run_per_email(
        prepared,
        lineage=lineage,
        run_id=run_id,
        ledger=LiveLedger(
            ledger_collection(), spreadsheet_id=setup.spreadsheet_id,
            sheet_name=setup.sheet_name, account_subject=account,
        ),
        execute=execute,
        may_continue=lambda: has_time(required_ms),
    )
    consent_holds = guard()

    sent = False
    summary_reconnect_app: Literal["gmail"] | None = None
    if result.found and has_time(required_ms):
        # The rows are already recorded, so a failed summary can never write again.
        try:
            summary = summary_workflow(prepared, lineage=lineage, result=result)
            # Inside the lock the lock wait is already spent; the run itself must still fit.
            docker_ms = 1000 * max_live_duration_seconds(setup.timeout_seconds)
            docker = execute(summary, lambda: has_time(docker_ms))
            sent = summary_sent(summary, docker)
            if not sent:
                summary_reconnect_app = summary_reconnect(summary, docker)
        except Exception:
            logger.warning("Summary email could not be confirmed: run_id=%s", run_id)
    reconnect_app = result.reconnect or summary_reconnect_app
    apps_to_mark = list(dict.fromkeys(
        app for app in (result.reconnect, summary_reconnect_app) if app is not None
    ))
    for app in apps_to_mark:
        try:
            mark_reconnect(
                app, container=setup.container,
                credential_id=setup.gmail_credential_id if app == "gmail" else setup.sheets_credential_id,
            )
        except PyMongoError:
            logger.warning("Reconnect state not saved: run_id=%s", run_id)

    status, error_code = result.status, None
    if status == "failed":
        error_code = "run_busy" if result.busy else "run_failed" if consent_holds else "activation_drift"
    elif status == "unknown":
        error_code = "run_outcome_unknown"
    verified = []
    if status == "succeeded":
        verified = ["gmail", "sheets"] if result.written else ["gmail"]
    return RunOutcome(
        status=status,
        error_code=error_code,
        counts=RunCounts(
            found=result.found, written=result.written, skipped=result.found - result.written,
        ),
        verified_apps=verified,
        held=[HeldEmail(sender=e.sender, subject=e.subject) for e in result.held],
        not_done=result.not_done,
        summary_sent=sent,
        reconnect_app=reconnect_app,
    )


def get_run_runner(setup: LiveRunSettings) -> RunRunner:
    """Bind the approved-workflow builder and validated live executor."""
    if settings.draft_provider != "ai":
        raise LiveRunNotConfiguredError()
    try:
        validate_container_name(setup.container)
        drafting = _import_drafting()
        deps = _get_dependencies(drafting, default_task())
    except (TrialSafetyError, ProviderNotConfiguredError, DraftProviderError):
        raise LiveRunNotConfiguredError() from None
    return _build_run_executor(setup, drafting, deps)


def prepare_run() -> tuple[LiveRunSettings, RunRunner]:
    try:
        setup = _live_settings()
        return setup, get_run_runner(setup)
    except LiveRunNotConfiguredError:
        raise HTTPException(503, SETUP_ERROR_DETAIL) from None
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@lru_cache
def runs_collection():
    collection = drafts_collection().database.runs.with_options(
        write_concern=WriteConcern(w="majority"),
    )
    collection.create_index(
        "lineageId",
        name="one_held_run_per_lineage",
        unique=True,
        partialFilterExpression={"leaseHeld": True},
    )
    collection.create_index([("lineageId", 1), ("startedAt", DESCENDING)])
    return collection


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def _validate_id(value: str, kind: str) -> None:
    if ID_PATTERN.fullmatch(value) is None:
        raise HTTPException(422, f"Invalid {kind} ID")


def _serialize_run(run: dict) -> dict:
    code = run.get("errorCode")
    per_email = isinstance(run.get("held"), list)  # its counts are known job by job
    hide_counts = (
        code == "run_skipped" or run["status"] == "running"
        or (code == "run_outcome_unknown" and not per_email)
    )
    raw_counts = run.get("counts")
    counts = (
        None
        if hide_counts or not isinstance(raw_counts, dict)
        else {name: raw_counts[name] for name in ("found", "written", "skipped")}
    )
    error_message = (
        run["errorMessage"]
        if code == "run_skipped" and isinstance(run.get("errorMessage"), str)
        else _run_error_message(code)
    )
    payload: dict[str, Any] = {
        "runId": run["_id"],
        "draftId": run["draftId"],
        "trigger": run["trigger"],
        "status": run["status"],
        "startedAt": run["startedAt"],
        "finishedAt": run["finishedAt"],
        "counts": counts,
        "error": {"code": code, "message": error_message} if code in RUN_ERRORS else None,
        "needsReview": code == "run_outcome_unknown" and bool(run.get("leaseHeld")),
    }
    if per_email:
        payload["held"] = run["held"]
        payload["notDone"] = run.get("notDone", 0)
        if "summaryEmail" in run:
            payload["summaryEmail"] = run["summaryEmail"]
    failure_email = run.get("failureEmail")
    if failure_email in ("sent", "not_sent"):
        payload["failureEmail"] = failure_email
    completion_notice = run.get("noNewInvoicesEmail")
    if completion_notice in ("attempted", "sent"):
        payload["noNewInvoicesEmail"] = completion_notice
    reconnect_app = run.get("reconnectApp")
    payload["reconnectApp"] = reconnect_app if reconnect_app in ("gmail", "sheets") else None
    return payload


def _draft_notice_recipient(state: dict[str, Any]) -> str | None:
    restored = restore_ai_draft(_import_drafting(), state)
    return extract_confirmed_send_to(restored)


def _sheets_late_guard(
    *,
    draft_id: str,
    revision: int,
    expected_state: dict[str, Any],
    expected_setup: LiveRunSettings,
    expected_fingerprint: str,
    run_collection: Any = None,
    run_id: str | None = None,
    expected_send_to: str | None = None,
    require_running: bool = False,
) -> Callable[[], bool]:
    """Re-verify approval, setup, consent fingerprint and master switch at execute time."""
    def check() -> bool:
        try:
            if not settings.live_run_enabled or settings.spreadsheet != "sheets":
                return False
            draft = drafts_collection().find_one({
                "draftId": draft_id, "revision": revision, "status": "approved",
            })
            if draft is None or not isinstance(draft.get("state"), dict):
                return False
            if draft["state"] != expected_state:
                return False
            if require_running and (run_collection is None or run_id is None):
                return False
            if run_collection is not None and run_id is not None:
                stored = run_collection.find_one({"_id": run_id})
                if stored is None or stored.get("activationFingerprint") != expected_fingerprint:
                    return False
                if require_running:
                    deadline_at = stored.get("deadlineAt")
                    if (
                        stored.get("status") != "running"
                        or stored.get("leaseHeld") is not True
                        or stored.get("executionStarted") is not True
                        or isinstance(deadline_at, bool)
                        or not isinstance(deadline_at, (int, float))
                        or deadline_at <= _now_ms()
                    ):
                        return False
            current_setup, _ = ensure_activation(draft, expected_fingerprint=expected_fingerprint)
            if current_setup != expected_setup:
                return False
            if expected_send_to is not None and _draft_notice_recipient(draft["state"]) != expected_send_to:
                return False
            return True
        except Exception:
            return False

    return check


def _notice_reconnect_callback(
    collection,
    run_id: str,
    setup: LiveRunSettings,
) -> Callable[[], None]:
    """Mark matching Gmail binding and backfill reconnectApp on auth expiry."""
    def _record() -> None:
        try:
            mark_reconnect(
                "gmail",
                container=setup.container,
                credential_id=setup.gmail_credential_id,
            )
        except Exception:
            logger.warning("Notice reconnect mark failed: run_id=%s", run_id)
        try:
            collection.update_one(
                {
                    "_id": run_id,
                    "$or": [
                        {"reconnectApp": {"$exists": False}},
                        {"reconnectApp": None},
                    ],
                },
                {"$set": {"reconnectApp": "gmail"}},
            )
        except Exception:
            logger.warning("Notice reconnect receipt update failed: run_id=%s", run_id)

    return _record


def _maybe_send_failure_email(
    collection,
    run_id: str,
    draft_id: str,
    setup: LiveRunSettings | None = None,
) -> None:
    """Send at most one fixed failure email per run. Never alters run status or lease."""
    try:
        claimed = collection.find_one_and_update(
            {"_id": run_id, "failureEmail": {"$exists": False}},
            {"$set": {"failureEmail": "not_sent"}},
        )
        if claimed is None:
            return
        draft = drafts_collection().find_one({"draftId": draft_id})
        if draft is None or not isinstance(draft.get("state"), dict):
            return
        is_skipped_record = (
            claimed.get("errorCode") == "run_skipped"
            and claimed.get("executionStarted") is False
            and claimed.get("leaseHeld") is False
        )
        expected_fingerprint = claimed.get("activationFingerprint")
        is_sheets = (
            bool(expected_fingerprint)
            or settings.spreadsheet == "sheets"
            or (setup is not None and setup.spreadsheet == "sheets")
        )
        if is_sheets:
            if settings.spreadsheet != "sheets":
                return
            if not settings.live_run_enabled or draft.get("status") != "approved":
                return
            if expected_fingerprint:
                current_setup, _ = ensure_activation(
                    draft, expected_fingerprint=expected_fingerprint,
                )
            elif is_skipped_record:
                current_setup, expected_fingerprint = ensure_activation(draft)
            else:
                return
            if setup is not None and current_setup != setup:
                return
            setup = current_setup
        elif setup is None:
            setup = _live_settings()
        send_to = _draft_notice_recipient(draft["state"])
        if not send_to:
            return
        before_execute = None
        if is_sheets:
            before_execute = _sheets_late_guard(
                draft_id=draft_id,
                revision=draft["revision"],
                expected_state=draft["state"],
                expected_setup=setup,
                expected_fingerprint=expected_fingerprint,
                expected_send_to=send_to,
            )
        failure_timeout = min(
            max(setup.timeout_seconds, MIN_TRIAL_TIMEOUT_SECONDS),
            MAX_NOTIFICATION_EMAIL_TIMEOUT_SECONDS,
        )
        kwargs: dict[str, Any] = {
            "container": setup.container,
            "gmail_credential_id": setup.gmail_credential_id,
            "send_to": send_to,
            "timezone": settings.trial_timezone,
            "timeout_seconds": failure_timeout,
            "lock_timeout_seconds": LIVE_LOCK_WAIT_SECONDS,
        }
        if before_execute is not None:
            kwargs["before_execute"] = before_execute
        kwargs["on_auth_expired"] = _notice_reconnect_callback(collection, run_id, setup)
        sent = send_failure_email(**kwargs)
        if sent:
            collection.update_one({"_id": run_id}, {"$set": {"failureEmail": "sent"}})
    except Exception:
        logger.warning("Failure email not sent: run_id=%s", run_id)


def _maybe_send_no_new_invoices_email(
    collection,
    run_id: str,
    state: dict[str, Any],
    setup: LiveRunSettings,
) -> None:
    """Claim the completion notice durably before any external send attempt."""
    try:
        claimed = collection.find_one_and_update(
            {
                "_id": run_id,
                "status": "succeeded",
                "counts.found": 0,
                "noNewInvoicesEmail": {"$exists": False},
            },
            {"$set": {"noNewInvoicesEmail": "attempted"}},
        )
        if claimed is None:
            return
        expected_fingerprint = claimed.get("activationFingerprint")
        is_sheets = bool(expected_fingerprint) or setup.spreadsheet == "sheets"
        before_execute = None
        send_to = _draft_notice_recipient(state)
        if not send_to:
            return
        if is_sheets:
            if settings.spreadsheet != "sheets":
                return
            draft = drafts_collection().find_one({"draftId": claimed["draftId"], "status": "approved"})
            if not settings.live_run_enabled or draft is None or not expected_fingerprint:
                return
            current_setup, _ = ensure_activation(draft, expected_fingerprint=expected_fingerprint)
            if current_setup != setup:
                return
            before_execute = _sheets_late_guard(
                draft_id=claimed["draftId"],
                revision=draft["revision"],
                expected_state=draft["state"],
                expected_setup=setup,
                expected_fingerprint=expected_fingerprint,
                run_collection=collection,
                run_id=run_id,
                expected_send_to=send_to,
            )
        kwargs: dict[str, Any] = {
            "container": setup.container,
            "gmail_credential_id": setup.gmail_credential_id,
            "send_to": send_to,
            "timezone": settings.trial_timezone,
            "timeout_seconds": setup.timeout_seconds,
            "lock_timeout_seconds": LIVE_LOCK_WAIT_SECONDS,
        }
        if before_execute is not None:
            kwargs["before_execute"] = before_execute
        kwargs["on_auth_expired"] = _notice_reconnect_callback(collection, run_id, setup)
        if send_no_new_invoices_email(**kwargs):
            collection.update_one({"_id": run_id}, {"$set": {"noNewInvoicesEmail": "sent"}})
    except Exception:
        logger.warning("No-new-invoices email could not be confirmed: run_id=%s", run_id)


def _dispatch_failure_email_async(
    collection,
    run_id: str,
    draft_id: str,
    setup: LiveRunSettings | None = None,
) -> Thread:
    thread = Thread(
        target=_maybe_send_failure_email,
        args=(collection, run_id, draft_id, setup),
        name=f"teachonce-failure-email-{run_id[:8]}",
        daemon=True,
    )
    thread.start()
    return thread


def _expire_run(collection, run: dict) -> dict:
    if run["status"] != "running" or run["deadlineAt"] > _now_ms():
        return run
    updated = collection.find_one_and_update(
        {"_id": run["_id"], "status": "running"},
        {"$set": {
            "status": "failed",
            "finishedAt": _timestamp(),
            "errorCode": "run_outcome_unknown",
        }},
        return_document=ReturnDocument.AFTER,
    )
    result = updated or collection.find_one({"_id": run["_id"]})
    if updated is not None:
        _dispatch_failure_email_async(collection, run["_id"], run["draftId"])
    return result


def _finish_run(
    collection,
    run_id: str,
    *,
    error_code: str | None,
    counts: RunCounts,
    verified_connections: dict | None = None,
    per_email: dict | None = None,
    reconnect_app: Literal["gmail", "sheets"] | None = None,
) -> bool:
    # A worker may still be writing after the deadline, so only a proved terminal
    # outcome recorded before expiry can release the lease.
    updated = collection.find_one_and_update(
        {"_id": run_id, "status": "running", "deadlineAt": {"$gt": _now_ms()}},
        {"$set": {
            "status": "failed" if error_code else "succeeded",
            "finishedAt": _timestamp(),
            "counts": counts.model_dump(),
            "errorCode": error_code,
            "leaseHeld": error_code == "run_outcome_unknown",
            "verifiedConnections": verified_connections or {},
            **({"reconnectApp": reconnect_app} if reconnect_app is not None else {}),
            **(per_email or {}),
        }},
        return_document=ReturnDocument.AFTER,
    )
    return updated is not None


def _execute_run(
    collection,
    run_id: str,
    draft_id: str,
    revision: int,
    setup: LiveRunSettings,
    runner: RunRunner,
    *,
    schedule_current: Callable[[], bool] | None = None,
    activation_fingerprint: str | None = None,
) -> None:
    try:
        # Even an accidental second dispatch of the same record must never start it twice.
        claimed = collection.find_one_and_update(
            {
                "_id": run_id,
                "status": "running",
                "executionStarted": False,
                "deadlineAt": {"$gt": _now_ms()},
            },
            {"$set": {"executionStarted": True}},
        )
        if claimed is None:
            return

        draft = drafts_collection().find_one({
            "draftId": draft_id, "revision": revision, "status": "approved",
        })
        if draft is None or not isinstance(draft.get("state"), dict):
            if setup.spreadsheet == "sheets":
                _finish_run(collection, run_id, error_code="activation_drift", counts=RunCounts())
                return
            finished = _finish_run(collection, run_id, error_code="draft_changed", counts=RunCounts())
            if finished:
                latest_draft = drafts_collection().find_one({"draftId": draft_id}, {"status": 1})
                if latest_draft is None or latest_draft.get("status") != "replaced":
                    _maybe_send_failure_email(collection, run_id, draft_id, setup)
            return
        if schedule_current is not None and not schedule_current():
            _finish_run(collection, run_id, error_code="schedule_changed", counts=RunCounts())
            return
        if setup.spreadsheet == "sheets":
            try:
                current_setup, _ = ensure_activation(draft, expected_fingerprint=activation_fingerprint)
                if current_setup != setup or not settings.live_run_enabled:
                    raise HTTPException(409, ACTIVATION_DRIFT)
            except (HTTPException, PyMongoError):
                _finish_run(collection, run_id, error_code="activation_drift", counts=RunCounts())
                return
        if claimed["deadlineAt"] <= _now_ms():
            return

        token = _RUN_DEADLINE_AT_MS.set(claimed["deadlineAt"])
        guard_token = None
        if setup.spreadsheet == "sheets" and activation_fingerprint is not None:
            guard_token = _RUN_BEFORE_EXECUTE.set(_sheets_late_guard(
                draft_id=draft_id,
                revision=revision,
                expected_state=draft["state"],
                expected_setup=setup,
                expected_fingerprint=activation_fingerprint,
                run_collection=collection,
                run_id=run_id,
                require_running=True,
            ))
        try:
            outcome = RunOutcome.model_validate(runner(
                run_id=run_id, draft_id=draft_id, revision=revision, state=draft["state"],
            ))
        except Exception as exc:
            logger.warning("Run outcome unknown: run_id=%s error_type=%s", run_id, type(exc).__name__)
            outcome = RunOutcome(status="unknown")
        finally:
            if guard_token is not None:
                _RUN_BEFORE_EXECUTE.reset(guard_token)
            _RUN_DEADLINE_AT_MS.reset(token)

        if outcome.status == "succeeded":
            error_code = None
        elif outcome.status == "failed":
            error_code = outcome.error_code or "run_failed"
        else:
            error_code = "run_outcome_unknown"
        verified = (
            {app: setup.evidence_for(app) for app in outcome.verified_apps}
            if outcome.status == "succeeded" else {}
        )
        finished = _finish_run(
            collection, run_id, error_code=error_code, counts=outcome.counts,
            verified_connections=verified,
            reconnect_app=outcome.reconnect_app,
            per_email=None if outcome.held is None else {
                "held": [email.model_dump() for email in outcome.held], "notDone": outcome.not_done,
                **({"summaryEmail": "sent" if outcome.summary_sent else "not_sent"}
                   if outcome.counts.found else {}),
                # Every job has returned, so review need not wait for the whole run budget.
                "deadlineAt": min(claimed["deadlineAt"], _now_ms() + 1000 * max_live_duration_seconds(
                    setup.timeout_seconds, lock_wait_seconds=LIVE_LOCK_WAIT_SECONDS,
                )),
            },
        )
        if finished:
            if error_code is not None:
                if error_code != "activation_drift" and not outcome.summary_sent:
                    _maybe_send_failure_email(collection, run_id, draft_id, setup)
            elif outcome.counts == RunCounts() and outcome.verified_apps == ["gmail"]:
                _maybe_send_no_new_invoices_email(collection, run_id, draft["state"], setup)
    except PyMongoError:
        logger.error("Run storage unavailable: run_id=%s", run_id)


def record_skipped_run(
    draft_id: str, revision: int, *, reason: str, notify: bool = True,
    error_code: str = "run_skipped",
) -> str | None:
    """Persist a scheduled firing that could not start, without acquiring a lease."""
    try:
        collection = runs_collection()
        drafts = drafts_collection()
        draft = drafts.find_one({"draftId": draft_id})
        try:
            draft_lineage_id = lineage_id(drafts, draft) if draft is not None else draft_id
        except HTTPException:
            draft_lineage_id = draft_id
        run_id = uuid4().hex
        now = _timestamp()
        collection.insert_one({
            "_id": run_id,
            "draftId": draft_id,
            "lineageId": draft_lineage_id,
            "revision": revision,
            "trigger": "schedule",
            "status": "failed",
            "startedAt": now,
            "finishedAt": now,
            "deadlineAt": _now_ms(),
            "executionStarted": False,
            "leaseHeld": False,
            "counts": None,
            "errorCode": error_code,
            "errorMessage": f"This run was skipped because {reason}.",
        })
        if notify:
            _maybe_send_failure_email(collection, run_id, draft_id)
        return run_id
    except PyMongoError:
        logger.warning("Run storage unavailable: draft_id=%s", draft_id)
        return None


def _require_approved(draft: dict, revision: int) -> None:
    if draft["revision"] != revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    if draft["status"] != "approved" or not isinstance(draft.get("state"), dict):
        raise HTTPException(409, "Draft is not approved for a live run")


def reserve_run(
    draft_id: str, revision: int, *, trigger: Literal["manual", "schedule"],
) -> tuple[str, partial]:
    _validate_id(draft_id, "draft")
    drafts = drafts_collection()
    draft = _get_draft_or_404(drafts, draft_id)
    _require_approved(draft, revision)
    if not settings.live_run_enabled:
        raise HTTPException(503, SETUP_ERROR_DETAIL)
    reason = _outdated_reason(draft["state"])
    if reason:
        raise HTTPException(409, {"code": OUTDATED_CODE, "message": reason})
    try:
        draft_lineage_id = lineage_id(drafts, draft)
        collection = runs_collection()
        active = collection.find_one({"lineageId": draft_lineage_id, "leaseHeld": True})
        if active is not None:
            _expire_run(collection, active)
            raise HTTPException(409, ACTIVE_RUN)
        activation_fingerprint = None
        if settings.spreadsheet == "sheets":
            setup, activation_fingerprint = ensure_activation(draft)
            if ledger_account(setup) is None:
                raise HTTPException(409, ACCOUNT_NEEDED)
            try:
                runner = get_run_runner(setup)
            except LiveRunNotConfiguredError:
                raise HTTPException(503, SETUP_ERROR_DETAIL) from None
        else:
            setup, runner = prepare_run()
        run_id = uuid4().hex
        deadline_seconds = COMPILE_BUDGET_SECONDS + max_live_duration_seconds(
            setup.timeout_seconds, lock_wait_seconds=LIVE_LOCK_WAIT_SECONDS,
        )
        if setup.spreadsheet == "sheets":
            deadline_seconds += PER_EMAIL_BUDGET_SECONDS
        collection.insert_one({
            "_id": run_id,
            "draftId": draft_id,
            "lineageId": draft_lineage_id,
            "revision": revision,
            "trigger": trigger,
            "status": "running",
            "startedAt": _timestamp(),
            "finishedAt": None,
            "deadlineAt": _now_ms() + deadline_seconds * 1000,
            "executionStarted": False,
            "leaseHeld": True,
            "counts": RunCounts().model_dump(),
            "errorCode": None,
            **({"activationFingerprint": activation_fingerprint} if activation_fingerprint else {}),
        })
    except DuplicateKeyError:
        raise HTTPException(409, ACTIVE_RUN) from None
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None
    return run_id, partial(
        _execute_run, collection, run_id, draft_id, revision, setup, runner,
        activation_fingerprint=activation_fingerprint,
    )


@router.post("/drafts/{draft_id}/runs", status_code=202)
def start_run(draft_id: str, body: StartRunRequest, background_tasks: BackgroundTasks):
    run_id, dispatch = reserve_run(draft_id, body.revision, trigger="manual")
    background_tasks.add_task(dispatch)
    return {"runId": run_id, "status": "running"}


@router.get("/runs/{run_id}")
def get_run(run_id: str, response: Response):
    _validate_id(run_id, "run")
    response.headers["Cache-Control"] = "no-store"
    try:
        collection = runs_collection()
        run = collection.find_one({"_id": run_id})
        if run is None:
            raise HTTPException(404, "Run not found")
        return _serialize_run(_expire_run(collection, run))
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@router.post("/runs/{run_id}/acknowledge")
def acknowledge_run(run_id: str):
    _validate_id(run_id, "run")
    try:
        collection = runs_collection()
        run = collection.find_one({"_id": run_id})
        if run is None:
            raise HTTPException(404, "Run not found")
        run = _expire_run(collection, run)
        if (
            run.get("errorCode") == "run_outcome_unknown"
            and not run.get("leaseHeld")
            and run.get("acknowledgedAt") is not None
        ):
            return _serialize_run(run)
        cutoff = _now_ms() - ACKNOWLEDGE_MARGIN_MS
        updated = collection.find_one_and_update(
            {
                "_id": run_id,
                "errorCode": "run_outcome_unknown",
                "leaseHeld": True,
                "deadlineAt": {"$lte": cutoff},
            },
            {"$set": {
                "leaseHeld": False,
                "acknowledgedAt": _timestamp(),
            }},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            latest = collection.find_one({"_id": run_id})
            if (
                latest is not None
                and latest.get("errorCode") == "run_outcome_unknown"
                and not latest.get("leaseHeld")
                and latest.get("acknowledgedAt") is not None
            ):
                return _serialize_run(latest)
            raise HTTPException(409, "Run cannot be acknowledged")
        return _serialize_run(updated)
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@router.get("/drafts/{draft_id}/runs")
def list_runs(draft_id: str, response: Response, limit: Annotated[int, Query(ge=1, le=100)] = 10):
    _validate_id(draft_id, "draft")
    response.headers["Cache-Control"] = "no-store"
    drafts = drafts_collection()
    draft = _get_draft_or_404(drafts, draft_id)
    try:
        draft_lineage_id = lineage_id(drafts, draft)
        collection = runs_collection()
        history = collection.find({"lineageId": draft_lineage_id}).sort("startedAt", DESCENDING).limit(limit)
        return [_serialize_run(_expire_run(collection, run)) for run in history]
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@router.get("/connections")
def connections():
    live = settings.live_run_enabled
    container = (settings.live_run_container_name if live else settings.trial_container_name).strip()
    apps: tuple[ConnectionApp, ...] = ("gmail", "sheets") if settings.spreadsheet == "sheets" else ("gmail", "excel")
    mode = "live" if live else "trial"
    statuses = []
    try:
        for app in apps:
            reference, metadata = connection_snapshot(app, mode)
            status = "not_checked"
            if not reference:
                status = "not_connected"
            elif container:
                evidence = {f"verifiedConnections.{app}": connection_evidence(app, container, reference)}
                if drafts_collection().find_one(evidence, {"_id": 1}) or runs_collection().find_one(
                    {"status": "succeeded", **evidence}, {"_id": 1},
                ):
                    status = "connected"
            statuses.append({"app": app, "status": status, **metadata})
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None
    return statuses
