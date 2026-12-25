"""Daily schedules for approved revisions, dispatched by the backend."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache, partial
from threading import Event, Thread
from typing import Callable
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import Field, field_validator
from pymongo import ReturnDocument, WriteConcern
from pymongo.errors import DuplicateKeyError, PyMongoError

from app import runs
from app.core.config import settings
from app.drafts import _get_draft_or_404, drafts_collection
from app.lineage import lineage_id
from app.trial_runner import validate_timezone

logger = logging.getLogger(__name__)

POLL_SECONDS = 5
DISPATCH_WORKERS = 2
STORAGE_ERROR = "Schedule storage unavailable"
REPLACED_DETAIL = "This schedule belongs to a newer draft"
DEFAULT_SCHEDULE = {"enabled": False, "time": "07:00", "timezone": "UTC", "nextRunAt": None}


class ScheduleRoute(runs.RunRoute):
    invalid_request_detail = "Invalid schedule request"


router = APIRouter(prefix="/api/v1", route_class=ScheduleRoute)


class ScheduleRequest(runs.StartRunRequest):
    enabled: bool
    time: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$", min_length=5, max_length=5)
    timezone: str = Field(min_length=1, max_length=128)

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        return validate_timezone(value)


@lru_cache
def schedules_collection():
    collection = drafts_collection().database.schedules.with_options(
        write_concern=WriteConcern(w="majority"),
    )
    collection.create_index("nextRunAt", partialFilterExpression={"enabled": True})
    return collection


def _now() -> datetime:
    return datetime.now(UTC)


def _millis(instant: datetime) -> int:
    return int(instant.timestamp() * 1000)


def next_occurrence(after: datetime, local_time: str, timezone: str) -> datetime:
    """Return the next future firing, skipping gaps and using the first fold."""
    zone = ZoneInfo(timezone)
    clock = time.fromisoformat(local_time)
    day = after.astimezone(zone).date()
    while True:
        wall_time = datetime.combine(day, clock)
        candidate = wall_time.replace(tzinfo=zone, fold=0).astimezone(UTC)
        if candidate > after and candidate.astimezone(zone).replace(tzinfo=None) == wall_time:
            return candidate
        day += timedelta(days=1)


def _public_schedule(doc: dict | None) -> dict:
    if doc is None:
        return DEFAULT_SCHEDULE.copy()
    due_ms = doc["nextRunAt"]
    due = datetime.fromtimestamp(due_ms / 1000, UTC) if due_ms is not None else None
    now = _now()
    if due is not None and due <= now:
        due = next_occurrence(now, doc["time"], doc["timezone"])
    return {
        "enabled": doc["enabled"],
        "time": doc["time"],
        "timezone": doc["timezone"],
        "nextRunAt": due.isoformat() if due is not None else None,
    }


def _approved_draft(drafts, draft_id: str, revision: int | None = None) -> dict:
    runs._validate_id(draft_id, "draft")
    draft = _get_draft_or_404(drafts, draft_id)
    runs._require_approved(draft, draft["revision"] if revision is None else revision)
    return draft


@router.get("/drafts/{draft_id}/schedule")
def get_schedule(draft_id: str):
    drafts = drafts_collection()
    draft = _approved_draft(drafts, draft_id)
    try:
        doc = schedules_collection().find_one({
            "_id": lineage_id(drafts, draft), "draftId": draft_id,
        })
        return _public_schedule(doc)
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


@router.put("/drafts/{draft_id}/schedule")
def put_schedule(draft_id: str, body: ScheduleRequest):
    drafts = drafts_collection()
    draft = _approved_draft(drafts, draft_id, body.revision)
    if body.enabled:
        if runs.settings.spreadsheet == "sheets" and runs.settings.live_run_enabled:
            try:
                setup, _ = runs.ensure_activation(draft)
                runs.get_run_runner(setup)
            except runs.LiveRunNotConfiguredError:
                raise HTTPException(503, runs.SETUP_ERROR_DETAIL) from None
            except PyMongoError:
                raise HTTPException(503, runs.STORAGE_ERROR) from None
        else:
            runs.prepare_run()
    due = next_occurrence(_now(), body.time, body.timezone) if body.enabled else None
    try:
        collection = schedules_collection()
        current = {"_id": lineage_id(drafts, draft), "draftId": draft_id}
        changes = {"$set": {
            **body.model_dump(),
            "generation": uuid4().hex,
            "nextRunAt": _millis(due) if due is not None else None,
        }}
        try:
            updated = collection.find_one_and_update(
                current, changes, upsert=True, return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            updated = collection.find_one_and_update(
                current, changes, return_document=ReturnDocument.AFTER,
            )
            if updated is None:
                raise HTTPException(409, REPLACED_DETAIL) from None
        return _public_schedule(updated)
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


def transfer_schedule(old_draft_id: str, new_draft_id: str) -> dict:
    """Atomically move the daily schedule after the direct replacement is approved."""
    drafts = drafts_collection()
    _approved_draft(drafts, old_draft_id)
    replacement = _approved_draft(drafts, new_draft_id)
    if replacement.get("replacesDraftId") != old_draft_id:
        raise HTTPException(409, "Draft is not the approved replacement")
    try:
        collection = schedules_collection()
        current_lineage_id = lineage_id(drafts, replacement)
        updates = {
            "draftId": new_draft_id,
            "revision": replacement["revision"],
            "generation": uuid4().hex,
        }
        try:
            updated = collection.find_one_and_update(
                {"_id": current_lineage_id, "draftId": old_draft_id},
                {"$set": updates, "$setOnInsert": DEFAULT_SCHEDULE},
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            updated = collection.find_one({"_id": current_lineage_id, "draftId": new_draft_id})
            if updated is None:
                raise HTTPException(409, REPLACED_DETAIL) from None
        return _public_schedule(updated)
    except PyMongoError:
        raise HTTPException(503, STORAGE_ERROR) from None


def _fire(collection, schedule: dict, started_at: datetime, now: datetime, stop: Event) -> None:
    if stop.is_set():
        return
    current = {
        "_id": schedule["_id"],
        "draftId": schedule["draftId"],
        "generation": schedule["generation"],
        "enabled": True,
    }
    next_due = _millis(next_occurrence(now, schedule["time"], schedule["timezone"]))
    try:
        claimed = collection.find_one_and_update(
            {**current, "nextRunAt": schedule["nextRunAt"]},
            {"$set": {"nextRunAt": next_due}},
        )
        # Claiming advances the schedule before dispatch. Transient errors and
        # restarts may skip a firing, and the same firing cannot be replayed.
        if claimed is None or schedule["nextRunAt"] <= _millis(started_at) or stop.is_set():
            return
        _, dispatch = runs.reserve_run(schedule["draftId"], schedule["revision"], trigger="schedule")
        dispatch(schedule_current=lambda: collection.find_one(current) is not None)
    except HTTPException as error:
        logger.info("Scheduled run skipped: draft_id=%s status=%s", schedule["draftId"], error.status_code)
        if error.status_code == 409 and isinstance(error.detail, dict) and error.detail.get("code") in (
            "activation_drift", "activation_required", "connection_needed",
        ):
            runs.record_skipped_run(
                schedule["draftId"], schedule["revision"], reason="activation changed",
                notify=False, error_code="activation_drift",
            )
            return
        reason = None
        if error.status_code == 409 and error.detail == runs.ACTIVE_RUN:
            reason = "a previous run is still active or needs review"
        elif (
            error.status_code == 409
            and isinstance(error.detail, dict)
            and error.detail.get("code") == runs.OUTDATED_CODE
        ):
            reason = "the approved draft is outdated"
        elif error.status_code == 503 and error.detail == runs.SETUP_ERROR_DETAIL:
            reason = "live runs are not set up yet"
        if reason is not None:
            runs.record_skipped_run(schedule["draftId"], schedule["revision"], reason=reason)
    except PyMongoError:
        logger.warning("Schedule storage unavailable")


def _poll(
    collection,
    started_at: datetime,
    now: datetime,
    stop: Event,
    submit: Callable[[Callable[[], None]], bool],
) -> None:
    due = collection.find({"enabled": True, "nextRunAt": {"$lte": _millis(now)}}).sort("nextRunAt", 1)
    for schedule in due:
        if stop.is_set() or not submit(partial(_fire, collection, schedule, started_at, now, stop)):
            return


def _worker(stop: Event, started_at: datetime) -> None:
    executor = ThreadPoolExecutor(max_workers=DISPATCH_WORKERS, thread_name_prefix="teachonce-run")
    pending = set()

    def submit(firing: Callable[[], None]) -> bool:
        finished = {task for task in pending if task.done()}
        for task in finished:
            if error := task.exception():
                logger.error("Schedule dispatch failed: error_type=%s", type(error).__name__)
        pending.difference_update(finished)
        if len(pending) >= DISPATCH_WORKERS:
            return False
        pending.add(executor.submit(firing))
        return True

    try:
        while not stop.is_set():
            try:
                _poll(schedules_collection(), started_at, _now(), stop, submit)
            except PyMongoError:
                logger.warning("Schedule storage unavailable")
            stop.wait(POLL_SECONDS)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


@asynccontextmanager
async def scheduler_lifespan(_app):
    if not settings.live_run_enabled:
        yield
        return

    stop = Event()
    worker = Thread(target=_worker, args=(stop, _now()), name="teachonce-scheduler", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        await asyncio.to_thread(worker.join, POLL_SECONDS + 1)
