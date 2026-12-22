"""Approved, explicitly triggered workflow executions."""

import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache, partial, wraps
from typing import Annotated, Any, Callable, Literal, Protocol
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import Field
from pymongo import DESCENDING, ReturnDocument, WriteConcern
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.connection_evidence import ConnectionApp, connection_evidence
from app.core.config import settings
from app.draft_provider import ProviderStrictModel
from app.drafts import STALE_REVISION_DETAIL, StrictRequest, _get_draft_or_404, drafts_collection

logger = logging.getLogger(__name__)

ID_PATTERN = re.compile(r"[0-9a-f]{32}")
STORAGE_ERROR = "Run storage unavailable"
ACTIVE_RUN = "This draft already has a run that is active or needs review"
SETUP_ERROR = "Live runs are not set up yet"
RUN_ERRORS = {
    "run_failed": "The run failed. Check the workbook and mail before trying again.",
    "run_outcome_unknown": (
        "The run outcome could not be confirmed. Check the workbook, mail and executor "
        "before starting another run."
    ),
    "draft_changed": "The draft approval changed before the run could start.",
    "schedule_changed": "The schedule changed before the run could start.",
}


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


class RunOutcome(ProviderStrictModel):
    """The executor must prove it has stopped before returning a terminal result."""

    status: Literal["succeeded", "failed", "unknown"]
    counts: RunCounts = Field(default_factory=RunCounts)
    verified_apps: list[ConnectionApp] = Field(default_factory=list)


@dataclass(frozen=True)
class LiveRunSettings:
    container: str
    gmail_credential_id: str
    excel_credential_id: str
    workbook_id: str
    worksheet_id: str
    label_id: str
    notification_email: str
    timeout_seconds: int

    def evidence_for(self, app: ConnectionApp) -> str:
        credential_id = self.gmail_credential_id if app == "gmail" else self.excel_credential_id
        return connection_evidence(app, self.container, credential_id)


class RunRunner(Protocol):
    def __call__(
        self, *, run_id: str, draft_id: str, revision: int, state: dict[str, Any]
    ) -> RunOutcome: ...


class LiveRunNotConfiguredError(RuntimeError):
    """Live workflow setup or executor is unavailable."""


def _live_settings() -> LiveRunSettings:
    setup = LiveRunSettings(
        container=settings.live_run_container_name.strip(),
        gmail_credential_id=settings.live_run_gmail_credential_id.strip(),
        excel_credential_id=settings.live_run_excel_credential_id.strip(),
        workbook_id=settings.live_run_workbook_id.strip(),
        worksheet_id=settings.live_run_worksheet_id.strip(),
        label_id=settings.live_run_label_id.strip(),
        notification_email=settings.live_run_notification_email.strip(),
        timeout_seconds=settings.live_run_timeout_seconds,
    )
    if not settings.live_run_enabled or not all((
        setup.container,
        setup.gmail_credential_id,
        setup.excel_credential_id,
        setup.workbook_id,
        setup.worksheet_id,
        setup.label_id,
        setup.notification_email,
    )):
        raise LiveRunNotConfiguredError()

    return setup


def get_run_runner(setup: LiveRunSettings) -> RunRunner:
    """Bind the approved-workflow builder and validated live executor here."""
    raise LiveRunNotConfiguredError()


def prepare_run() -> tuple[LiveRunSettings, RunRunner]:
    try:
        setup = _live_settings()
        return setup, get_run_runner(setup)
    except LiveRunNotConfiguredError:
        raise HTTPException(503, SETUP_ERROR) from None


@lru_cache
def runs_collection():
    collection = drafts_collection().database.runs.with_options(
        write_concern=WriteConcern(w="majority"),
    )
    collection.create_index(
        "draftId",
        name="one_held_run_per_draft",
        unique=True,
        partialFilterExpression={"leaseHeld": True},
    )
    collection.create_index([("draftId", 1), ("startedAt", DESCENDING)])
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
    counts = run["counts"]
    return {
        "runId": run["_id"],
        "draftId": run["draftId"],
        "trigger": run["trigger"],
        "status": run["status"],
        "startedAt": run["startedAt"],
        "finishedAt": run["finishedAt"],
        "counts": {name: counts[name] for name in ("found", "written", "skipped")},
        "error": {"code": code, "message": RUN_ERRORS[code]} if code in RUN_ERRORS else None,
    }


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
    return updated or collection.find_one({"_id": run["_id"]})


def _finish_run(
    collection,
    run_id: str,
    *,
    error_code: str | None,
    counts: RunCounts,
    verified_connections: dict | None = None,
) -> None:
    # A worker may still be writing after the deadline, so only a proved terminal
    # outcome recorded before expiry can release the lease.
    collection.update_one(
        {"_id": run_id, "status": "running", "deadlineAt": {"$gt": _now_ms()}},
        {"$set": {
            "status": "failed" if error_code else "succeeded",
            "finishedAt": _timestamp(),
            "counts": counts.model_dump(),
            "errorCode": error_code,
            "leaseHeld": error_code == "run_outcome_unknown",
            "verifiedConnections": verified_connections or {},
        }},
    )


def _execute_run(
    collection,
    run_id: str,
    draft_id: str,
    revision: int,
    setup: LiveRunSettings,
    runner: RunRunner,
    *,
    schedule_current: Callable[[], bool] | None = None,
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
            _finish_run(collection, run_id, error_code="draft_changed", counts=RunCounts())
            return
        if schedule_current is not None and not schedule_current():
            _finish_run(collection, run_id, error_code="schedule_changed", counts=RunCounts())
            return
        if claimed["deadlineAt"] <= _now_ms():
            return

        try:
            outcome = RunOutcome.model_validate(runner(
                run_id=run_id, draft_id=draft_id, revision=revision, state=draft["state"],
            ))
        except Exception as exc:
            logger.warning("Run outcome unknown: run_id=%s error_type=%s", run_id, type(exc).__name__)
            outcome = RunOutcome(status="unknown")

        errors = {"succeeded": None, "failed": "run_failed", "unknown": "run_outcome_unknown"}
        verified = (
            {app: setup.evidence_for(app) for app in outcome.verified_apps}
            if outcome.status == "succeeded" else {}
        )
        _finish_run(
            collection, run_id, error_code=errors[outcome.status], counts=outcome.counts,
            verified_connections=verified,
        )
    except PyMongoError:
        logger.error("Run storage unavailable: run_id=%s", run_id)


def _require_approved(draft: dict, revision: int) -> None:
    if draft["revision"] != revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    if draft["status"] != "approved" or not isinstance(draft.get("state"), dict):
        raise HTTPException(409, "Draft is not approved for a live run")


def reserve_run(
    draft_id: str, revision: int, *, trigger: Literal["manual", "schedule"],
) -> tuple[str, partial]:
    _validate_id(draft_id, "draft")
    _require_approved(_get_draft_or_404(drafts_collection(), draft_id), revision)
    try:
        collection = runs_collection()
        active = collection.find_one({"draftId": draft_id, "leaseHeld": True})
        if active is not None:
            _expire_run(collection, active)
            raise HTTPException(409, ACTIVE_RUN)
        setup, runner = prepare_run()
        run_id = uuid4().hex
        collection.insert_one({
            "_id": run_id,
            "draftId": draft_id,
            "revision": revision,
            "trigger": trigger,
            "status": "running",
            "startedAt": _timestamp(),
            "finishedAt": None,
            "deadlineAt": _now_ms() + setup.timeout_seconds * 1000,
            "executionStarted": False,
            "leaseHeld": True,
            "counts": RunCounts().model_dump(),
            "errorCode": None,
        })
    except DuplicateKeyError:
        raise HTTPException(409, ACTIVE_RUN) from None
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None
    return run_id, partial(_execute_run, collection, run_id, draft_id, revision, setup, runner)


@router.post("/drafts/{draft_id}/runs", status_code=202)
def start_run(draft_id: str, body: StartRunRequest, background_tasks: BackgroundTasks):
    run_id, dispatch = reserve_run(draft_id, body.revision, trigger="manual")
    background_tasks.add_task(dispatch)
    return {"runId": run_id, "status": "running"}


@router.get("/runs/{run_id}")
def get_run(run_id: str):
    _validate_id(run_id, "run")
    try:
        collection = runs_collection()
        run = collection.find_one({"_id": run_id})
        if run is None:
            raise HTTPException(404, "Run not found")
        return _serialize_run(_expire_run(collection, run))
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@router.get("/drafts/{draft_id}/runs")
def list_runs(draft_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 10):
    _validate_id(draft_id, "draft")
    _get_draft_or_404(drafts_collection(), draft_id)
    try:
        collection = runs_collection()
        history = collection.find({"draftId": draft_id}).sort("startedAt", DESCENDING).limit(limit)
        return [_serialize_run(_expire_run(collection, run)) for run in history]
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@router.get("/connections")
def connections():
    live = settings.live_run_enabled
    container = (settings.live_run_container_name if live else settings.trial_container_name).strip()
    app_refs: dict[ConnectionApp, str] = {
        "gmail": settings.live_run_gmail_credential_id if live else settings.trial_gmail_credential_id,
        "excel": settings.live_run_excel_credential_id if live else settings.trial_excel_credential_id,
    }

    statuses = []
    try:
        for app, reference in app_refs.items():
            credential_id = reference.strip()
            status = "not_checked"
            if not credential_id:
                status = "not_connected"
            elif container:
                evidence = {f"verifiedConnections.{app}": connection_evidence(app, container, credential_id)}
                if drafts_collection().find_one(evidence, {"_id": 1}) or runs_collection().find_one(
                    {"status": "succeeded", **evidence}, {"_id": 1},
                ):
                    status = "connected"
            statuses.append({"app": app, "status": status})
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None
    return statuses
