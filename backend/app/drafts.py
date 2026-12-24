import logging
import math
import time
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from gridfs.errors import NoFile
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import PyMongoError

from app.core.config import settings
from app.draft_provider import (
    DraftProviderError,
    DraftResult,
    ProviderNotConfiguredError,
    PreviewUnavailableError,
    ProviderTrialResult,
    TrialNotConfiguredError,
    get_draft_provider,
)
from app.packet import build_packet, has_secret
from app.recordings import RecordedSession, recordings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")

STALE_REVISION_DETAIL = "Draft revision is stale"
WRONG_STATE_DETAIL = "Draft is not in a valid state for this action"
DRAFT_NOT_FOUND_DETAIL = "Draft not found"
RECORDING_NOT_FOUND_DETAIL = "Recording not found"
STORAGE_UNAVAILABLE_DETAIL = "Draft storage unavailable"
AI_FORBIDDEN_DETAIL = "Recording is not approved for AI use"
SECRET_IN_CHANGE_MESSAGE_DETAIL = "Please leave out passwords and keys."
ANOTHER_CHANGE_APPROVED_DETAIL = "Another change was approved in the meantime."

PROVIDER_NOT_CONFIGURED_CODE = "ai_not_configured"
PROVIDER_NOT_CONFIGURED_MESSAGE = "AI draft provider is not configured."
TRIAL_NOT_CONFIGURED_CODE = "trial_not_configured"
TRIAL_NOT_CONFIGURED_MESSAGE = "Trial runs are not set up yet. Nothing was written."
INVALID_ANSWER_CODE = "invalid_answer"
PROVIDER_ERROR_CODE = "provider_error"
PROVIDER_ERROR_MESSAGE = "Draft processing failed. Please try again."
TRIAL_PROVIDER_ERROR_MESSAGE = (
    "The trial did not finish. Some rows may have been written. "
    "Check the test file before trying again."
)
INTERRUPTED_CODE = "interrupted"
INTERRUPTED_DRAFTING_MESSAGE = "Drafting was interrupted before it finished. Start a new draft to try again."
INTERRUPTED_TESTING_MESSAGE = (
    "Trial was interrupted before it finished. Rows may have been written. "
    "The trial will not be started again automatically."
)

ACTIVE_STATUSES = ("drafting", "testing")
TRIAL_ALLOWED_STATUSES = ("ready", "tested")
CHANGE_ALLOWED_STATUSES = ("ready", "tested", "approved")
REJECT_ALLOWED_STATUSES = ("needs_answers", "ready", "tested", "failed")


class StrictRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class CreateDraftRequest(StrictRequest):
    recordingId: str = Field(min_length=1, max_length=128)


class AnswerItem(StrictRequest):
    questionId: str = Field(min_length=1, max_length=128)
    value: Any


class AnswersRequest(StrictRequest):
    revision: int = Field(ge=1)
    answers: list[AnswerItem]


class TrialRequest(StrictRequest):
    revision: int = Field(ge=1)
    confirmed: Literal[True]


class PreviewRequest(StrictRequest):
    revision: int = Field(ge=1)


class DecisionRequest(StrictRequest):
    revision: int = Field(ge=1)
    decision: Literal["approve", "reject"]


class ChangeRequest(StrictRequest):
    revision: int = Field(ge=1)
    message: str = Field(min_length=1, max_length=500)

    @field_validator("message", mode="before")
    @classmethod
    def _strip_message(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


@lru_cache
def drafts_collection():
    client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    return client.teachonce.drafts


def _now_ms() -> int:
    return int(time.time() * 1000)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _created_at_iso(doc: dict[str, Any]) -> str | None:
    created_at = doc.get("createdAt")
    if isinstance(created_at, str) and created_at:
        return created_at
    started_at = doc.get("startedAt")
    if isinstance(started_at, int) and not isinstance(started_at, bool):
        return datetime.fromtimestamp(started_at / 1000, UTC).isoformat()
    doc_id = doc.get("_id")
    generation_time = getattr(doc_id, "generation_time", None)
    if isinstance(generation_time, datetime):
        return generation_time.astimezone(UTC).isoformat()
    return None


def _created_at_sort_key(doc: dict[str, Any]) -> float:
    raw = _created_at_iso(doc)
    if not raw:
        return float("-inf")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return float("-inf")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _serialize_draft_summary(doc: dict[str, Any]) -> dict[str, Any]:
    trial_result = doc.get("trialResult")
    trial_summary = (
        {"status": trial_result["status"]}
        if isinstance(trial_result, dict) and isinstance(trial_result.get("status"), str)
        else None
    )
    return {
        "draftId": doc["draftId"],
        "revision": doc["revision"],
        "status": doc["status"],
        "goal": doc["goal"],
        "steps": doc["steps"],
        "replacesDraftId": doc.get("replacesDraftId"),
        "trialResult": trial_summary,
        "createdAt": _created_at_iso(doc),
    }


def _serialize_draft(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "draftId": doc["draftId"],
        "revision": doc["revision"],
        "status": doc["status"],
        "replacesDraftId": doc.get("replacesDraftId"),
        "replacedByDraftId": (
            doc.get("replacedByDraftId") if doc["status"] == "replaced" else None
        ),
        "goal": doc["goal"],
        "steps": doc["steps"],
        "questions": doc["questions"],
        "trialResult": doc["trialResult"],
        "error": doc["error"],
        "canRetryTrial": doc["status"] == "failed"
        and doc.get("failedFrom") == "testing",
    }


def _cas_update(
    collection: Any,
    draft_id: str,
    expected_revision: int,
    expected_status: str,
    updates: dict[str, Any],
) -> dict[str, Any] | None:
    return collection.find_one_and_update(
        {
            "draftId": draft_id,
            "revision": expected_revision,
            "status": expected_status,
        },
        {
            "$set": updates,
            "$inc": {"revision": 1},
        },
        return_document=ReturnDocument.AFTER,
    )


def _exact_match(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    return left == right


def _value_matches_question(value: Any, question: dict[str, Any]) -> bool:
    answer_type = question["answerType"]
    options = question.get("options") or []
    required = bool(question.get("required", True))
    if answer_type == "text":
        return isinstance(value, str) and (not required or value.strip() != "")
    if answer_type == "connection":
        if not isinstance(value, str) or (required and value.strip() == ""):
            return False
        return not options or any(_exact_match(value, opt) for opt in options)
    if answer_type == "boolean":
        return isinstance(value, bool)
    if answer_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if answer_type == "single_select":
        return any(_exact_match(value, opt) for opt in options)
    if answer_type == "multi_select":
        if not isinstance(value, list):
            return False
        if required and len(value) == 0:
            return False
        return all(any(_exact_match(item, opt) for opt in options) for item in value)
    return False


def _validate_answers(questions: list[dict[str, Any]], answers: list[AnswerItem]) -> list[dict[str, Any]]:
    by_id = {q["id"]: q for q in questions}
    seen: set[str] = set()
    validated: list[dict[str, Any]] = []
    for item in answers:
        qid = item.questionId
        if qid not in by_id:
            raise HTTPException(422, "Unknown question ID")
        if qid in seen:
            raise HTTPException(422, "Duplicate question ID")
        seen.add(qid)
        if not _value_matches_question(item.value, by_id[qid]):
            raise HTTPException(422, "Answer does not match expected type or options")
        validated.append({"questionId": qid, "value": item.value})
    for qid, question in by_id.items():
        if question.get("required", True) and qid not in seen:
            raise HTTPException(422, "Missing required answer")
    return validated


def _load_authorized_packet(recording_id_hex: str) -> dict[str, Any]:
    try:
        raw = recordings().get(recording_id_hex).read()
    except NoFile:
        raise HTTPException(404, RECORDING_NOT_FOUND_DETAIL) from None
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    try:
        session = RecordedSession.model_validate_json(raw)
    except ValueError:
        raise HTTPException(500, "Stored recording is invalid") from None
    review = session.review
    if not (review and review.approved and review.allowedForAI):
        raise HTTPException(403, AI_FORBIDDEN_DETAIL)
    try:
        return build_packet(session, recording_id_hex)
    except ValueError:
        raise HTTPException(500, "Stored recording is invalid") from None


def _get_draft_or_404(collection: Any, draft_id: str) -> dict[str, Any]:
    try:
        doc = collection.find_one({"draftId": draft_id})
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if doc is None:
        raise HTTPException(404, DRAFT_NOT_FOUND_DETAIL)
    return doc


def _conflict_after_failed_cas(collection: Any, draft_id: str, expected_revision: int) -> HTTPException:
    latest = _get_draft_or_404(collection, draft_id)
    if latest["revision"] != expected_revision:
        return HTTPException(409, STALE_REVISION_DETAIL)
    return HTTPException(409, WRONG_STATE_DETAIL)


def _fail_draft(
    collection: Any,
    draft_id: str,
    expected_revision: int,
    expected_status: str,
    code: str,
    message: str,
) -> None:
    try:
        _cas_update(
            collection,
            draft_id,
            expected_revision,
            expected_status,
            {
                "status": "failed",
                "failedFrom": expected_status,
                "error": {"code": code, "message": message},
                "startedAt": None,
            },
        )
    except PyMongoError:
        logger.error("Draft failure update failed: draft_id=%s", draft_id)


def _restore_draft(
    collection: Any,
    draft_id: str,
    expected_revision: int,
    expected_status: str,
    restore_status: str,
    code: str,
    message: str,
    *,
    extra_updates: dict[str, Any] | None = None,
) -> None:
    updates: dict[str, Any] = {
        "status": restore_status,
        "error": {"code": code, "message": message},
        "failedFrom": None,
        "startedAt": None,
    }
    if extra_updates:
        updates.update(extra_updates)
    try:
        _cas_update(
            collection,
            draft_id,
            expected_revision,
            expected_status,
            updates,
        )
    except PyMongoError:
        logger.error(
            "Draft restore failed: draft_id=%s expected_status=%s",
            draft_id,
            expected_status,
        )


def _apply_draft_result(
    collection: Any,
    draft_id: str,
    expected_revision: int,
    expected_status: str,
    raw_result: Any,
) -> None:
    result = DraftResult.model_validate(raw_result)
    next_status = "needs_answers" if result.questions else "ready"
    _cas_update(
        collection,
        draft_id,
        expected_revision,
        expected_status,
        {
            "status": next_status,
            "goal": result.goal,
            "steps": [step.model_dump() for step in result.steps],
            "questions": [question.model_dump() for question in result.questions],
            "state": result.state,
            "error": None,
            "failedFrom": None,
            "startedAt": None,
        },
    )


def _run_draft_task(
    draft_id: str,
    expected_revision: int,
    packet: dict[str, Any],
    *,
    state: dict[str, Any] | None = None,
    answers: list[dict[str, Any]] | None = None,
) -> None:
    collection = drafts_collection()
    try:
        provider = get_draft_provider()
        if state is None:
            raw = provider.create_draft(packet, draft_id=draft_id)
        else:
            raw = provider.answer_questions(state, answers or [], packet=packet)
        _apply_draft_result(collection, draft_id, expected_revision, "drafting", raw)
    except ProviderNotConfiguredError:
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "drafting",
            PROVIDER_NOT_CONFIGURED_CODE,
            PROVIDER_NOT_CONFIGURED_MESSAGE,
        )
    except DraftProviderError as exc:
        logger.error("Draft provider error: draft_id=%s code=%s", draft_id, exc.code)
        if state is not None and exc.code == INVALID_ANSWER_CODE:
            _restore_draft(
                collection,
                draft_id,
                expected_revision,
                "drafting",
                "needs_answers",
                exc.code,
                exc.message,
            )
        else:
            _fail_draft(
                collection,
                draft_id,
                expected_revision,
                "drafting",
                exc.code,
                exc.message,
            )
    except PyMongoError:
        logger.error("Draft save failed: draft_id=%s", draft_id)
    except Exception as exc:
        logger.error("Draft provider failed: draft_id=%s error_type=%s", draft_id, type(exc).__name__)
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "drafting",
            PROVIDER_ERROR_CODE,
            PROVIDER_ERROR_MESSAGE,
        )


def _run_change_task(
    draft_id: str,
    expected_revision: int,
    source_state: dict[str, Any],
    message: str,
    packet: dict[str, Any],
) -> None:
    collection = drafts_collection()
    try:
        provider = get_draft_provider()
        raw = provider.propose_change(
            source_state, message, packet=packet, draft_id=draft_id
        )
        result = DraftResult.model_validate(raw)
        if not result.questions:
            logger.error("Draft change result had no questions: draft_id=%s", draft_id)
            _fail_draft(
                collection,
                draft_id,
                expected_revision,
                "drafting",
                PROVIDER_ERROR_CODE,
                PROVIDER_ERROR_MESSAGE,
            )
            return
        _apply_draft_result(collection, draft_id, expected_revision, "drafting", result)
    except ProviderNotConfiguredError:
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "drafting",
            PROVIDER_NOT_CONFIGURED_CODE,
            PROVIDER_NOT_CONFIGURED_MESSAGE,
        )
    except DraftProviderError as exc:
        logger.error("Draft change provider error: draft_id=%s code=%s", draft_id, exc.code)
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "drafting",
            exc.code,
            exc.message,
        )
    except PyMongoError:
        logger.error("Draft change save failed: draft_id=%s", draft_id)
    except Exception as exc:
        logger.error(
            "Draft change provider failed: draft_id=%s error_type=%s",
            draft_id,
            type(exc).__name__,
        )
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "drafting",
            PROVIDER_ERROR_CODE,
            PROVIDER_ERROR_MESSAGE,
        )


def _run_trial_task(
    draft_id: str,
    expected_revision: int,
    state: dict[str, Any],
    confirmation: dict[str, Any],
    *,
    previous_status: str = "ready",
    previous_trial_result: dict[str, Any] | None = None,
) -> None:
    collection = drafts_collection()
    try:
        provider = get_draft_provider()
        raw = provider.run_trial(state, confirmation=confirmation)
        result = ProviderTrialResult.model_validate(raw)
        # Write evidence only for the apps the trial actually verified.
        evidence = (
            {f"verifiedConnections.{app}": value for app, value in result.verifiedConnections.items()}
            if result.trialResult.status == "succeeded" else {}
        )
        _cas_update(
            collection,
            draft_id,
            expected_revision,
            "testing",
            {
                "status": "tested",
                "trialResult": result.trialResult.model_dump(),
                **evidence,
                "state": result.state,
                "error": None,
                "failedFrom": None,
                "startedAt": None,
            },
        )
    except TrialNotConfiguredError:
        restore_status = previous_status if previous_status in TRIAL_ALLOWED_STATUSES else "ready"
        extra_updates = (
            {"trialResult": previous_trial_result}
            if restore_status == "tested" and previous_trial_result is not None
            else None
        )
        _restore_draft(
            collection,
            draft_id,
            expected_revision,
            "testing",
            restore_status,
            TRIAL_NOT_CONFIGURED_CODE,
            TRIAL_NOT_CONFIGURED_MESSAGE,
            extra_updates=extra_updates,
        )
    except ProviderNotConfiguredError:
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "testing",
            PROVIDER_NOT_CONFIGURED_CODE,
            PROVIDER_NOT_CONFIGURED_MESSAGE,
        )
    except PyMongoError:
        logger.error("Draft trial save failed: draft_id=%s", draft_id)
    except Exception as exc:
        logger.error("Draft provider failed: draft_id=%s error_type=%s", draft_id, type(exc).__name__)
        _fail_draft(
            collection,
            draft_id,
            expected_revision,
            "testing",
            PROVIDER_ERROR_CODE,
            TRIAL_PROVIDER_ERROR_MESSAGE,
        )


def _expire_if_interrupted(collection: Any, doc: dict[str, Any]) -> dict[str, Any]:
    status = doc["status"]
    started_at = doc.get("startedAt")
    if status not in ACTIVE_STATUSES or not isinstance(started_at, int):
        return doc
    if _now_ms() - started_at <= settings.draft_timeout_seconds * 1000:
        return doc
    message = INTERRUPTED_TESTING_MESSAGE if status == "testing" else INTERRUPTED_DRAFTING_MESSAGE
    try:
        updated = _cas_update(
            collection,
            doc["draftId"],
            doc["revision"],
            status,
            {
                "status": "failed",
                "failedFrom": status,
                "error": {"code": INTERRUPTED_CODE, "message": message},
                "startedAt": None,
            },
        )
        if updated is not None:
            return updated
        return _get_draft_or_404(collection, doc["draftId"])
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None


OUTDATED_CODE = "draft_outdated"
# A draft in one of these waits for the person, so it must not ask for work it cannot use.
OUTDATABLE_STATUSES = ("needs_answers", "ready", "tested")


def _outdated_reason(state: Any) -> str | None:
    if not isinstance(state, dict):
        return None
    check = getattr(get_draft_provider(), "outdated_reason", None)
    reason = check(state) if check else None
    return reason if isinstance(reason, str) else None


def _retire_if_outdated(collection: Any, doc: dict[str, Any]) -> dict[str, Any]:
    def candidate(found: dict[str, Any]) -> bool:
        return found["status"] in OUTDATABLE_STATUSES or (
            found["status"] == "failed" and found.get("failedFrom") == "testing"
        )

    if not candidate(doc):
        return doc
    try:
        if "state" not in doc:  # the list reads without state and error
            doc = _get_draft_or_404(collection, doc["draftId"])
            if not candidate(doc):
                return doc
        status = doc["status"]
        retryable = status == "failed"
        reason = _outdated_reason(doc.get("state"))
        if reason is None:
            return doc
        # A failed trial may have warned about written rows: keep that warning.
        if retryable and isinstance(doc.get("error"), dict):
            reason = f"{doc['error']['message']} {reason}"
        updated = _cas_update(
            collection,
            doc["draftId"],
            doc["revision"],
            status,
            {
                "status": "failed",
                "failedFrom": "outdated",
                "error": {"code": OUTDATED_CODE, "message": reason},
                "startedAt": None,
            },
        )
        if updated is not None:
            return updated
        return _get_draft_or_404(collection, doc["draftId"])
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None


def _refuse_if_outdated(collection: Any, doc: dict[str, Any]) -> None:
    if _retire_if_outdated(collection, doc)["revision"] != doc["revision"]:
        raise HTTPException(409, WRONG_STATE_DETAIL)


def _parse_recording_id(value: str) -> str:
    try:
        return UUID(value).hex
    except ValueError:
        raise HTTPException(422, "Invalid recordingId") from None


@router.post("/drafts", status_code=202)
def create_draft(body: CreateDraftRequest, background_tasks: BackgroundTasks):
    recording_id_hex = _parse_recording_id(body.recordingId)
    packet = _load_authorized_packet(recording_id_hex)
    draft_id = uuid4().hex
    doc = {
        "draftId": draft_id,
        "recordingId": recording_id_hex,
        "replacesDraftId": None,
        "replacedByDraftId": None,
        "revision": 1,
        "status": "drafting",
        "goal": "",
        "steps": [],
        "questions": [],
        "trialResult": None,
        "error": None,
        "state": None,
        "failedFrom": None,
        "startedAt": _now_ms(),
        "createdAt": _now_iso(),
    }
    try:
        drafts_collection().insert_one(doc)
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    background_tasks.add_task(_run_draft_task, draft_id, 1, packet)
    return {"draftId": draft_id, "status": "drafting"}


LIST_LIMIT = 100
LIST_PROJECTION = {
    "draftId": 1,
    "revision": 1,
    "status": 1,
    "goal": 1,
    "steps": 1,
    "replacesDraftId": 1,
    "trialResult.status": 1,
    "createdAt": 1,
    "startedAt": 1,
    "failedFrom": 1,
}


@router.get("/drafts")
def list_drafts():
    collection = drafts_collection()
    try:
        docs = list(collection.find({"status": {"$nin": ["rejected", "replaced"]}}, LIST_PROJECTION))
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    result_docs = []
    for doc in docs:
        created_at = _created_at_iso(doc)
        updated = _retire_if_outdated(collection, _expire_if_interrupted(collection, doc))
        if not updated.get("createdAt") and created_at:
            updated["createdAt"] = created_at
        if updated.get("status") not in ("rejected", "replaced"):
            result_docs.append(updated)
    result_docs.sort(key=_created_at_sort_key, reverse=True)
    return [_serialize_draft_summary(doc) for doc in result_docs[:LIST_LIMIT]]


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str):
    collection = drafts_collection()
    doc = _get_draft_or_404(collection, draft_id)
    doc = _retire_if_outdated(collection, _expire_if_interrupted(collection, doc))
    return _serialize_draft(doc)


@router.post("/drafts/{draft_id}/answers", status_code=202)
def submit_answers(draft_id: str, body: AnswersRequest, background_tasks: BackgroundTasks):
    collection = drafts_collection()
    doc = _get_draft_or_404(collection, draft_id)
    if doc["revision"] != body.revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    if doc["status"] != "needs_answers":
        raise HTTPException(409, WRONG_STATE_DETAIL)
    _refuse_if_outdated(collection, doc)
    validated = _validate_answers(doc["questions"], body.answers)
    packet = _load_authorized_packet(doc["recordingId"])
    try:
        updated = _cas_update(
            collection,
            draft_id,
            body.revision,
            "needs_answers",
            {
                "status": "drafting",
                "error": None,
                "failedFrom": None,
                "startedAt": _now_ms(),
            },
        )
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if updated is None:
        raise _conflict_after_failed_cas(collection, draft_id, body.revision)
    background_tasks.add_task(
        _run_draft_task,
        draft_id,
        updated["revision"],
        packet,
        state=updated.get("state") or {},
        answers=validated,
    )
    return {
        "draftId": draft_id,
        "revision": updated["revision"],
        "status": updated["status"],
    }


@router.post("/drafts/{draft_id}/trial", status_code=202)
def start_trial(draft_id: str, body: TrialRequest, background_tasks: BackgroundTasks):
    collection = drafts_collection()
    doc = _get_draft_or_404(collection, draft_id)
    if doc["revision"] != body.revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    status = doc["status"]
    failed_after_trial = status == "failed" and doc.get("failedFrom") == "testing"
    if status not in TRIAL_ALLOWED_STATUSES and not failed_after_trial:
        raise HTTPException(409, WRONG_STATE_DETAIL)
    if not isinstance(doc.get("state"), dict):
        raise HTTPException(409, WRONG_STATE_DETAIL)
    _refuse_if_outdated(collection, doc)
    try:
        updated = _cas_update(
            collection,
            draft_id,
            body.revision,
            status,
            {
                "status": "testing",
                "trialResult": None,
                "error": None,
                "failedFrom": None,
                "startedAt": _now_ms(),
            },
        )
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if updated is None:
        raise _conflict_after_failed_cas(collection, draft_id, body.revision)
    background_tasks.add_task(
        _run_trial_task,
        draft_id,
        updated["revision"],
        updated["state"],
        {"confirmed": True},
        previous_status=status,
        previous_trial_result=doc.get("trialResult"),
    )
    return {
        "draftId": draft_id,
        "revision": updated["revision"],
        "status": updated["status"],
    }


@router.post("/drafts/{draft_id}/preview")
def preview_trial(draft_id: str, body: PreviewRequest, response: Response):
    """Show one real email and the row it would add. Writes and stores none of it.

    Like a trial, it leaves an inactive workflow (no email content) in n8n.
    """
    collection = drafts_collection()
    doc = _get_draft_or_404(collection, draft_id)
    if doc["revision"] != body.revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    if doc["status"] not in TRIAL_ALLOWED_STATUSES or not isinstance(doc.get("state"), dict):
        raise HTTPException(409, WRONG_STATE_DETAIL)
    _refuse_if_outdated(collection, doc)
    try:
        preview = get_draft_provider().preview_trial(doc["state"])
    except PreviewUnavailableError:
        raise HTTPException(409, {"code": "preview_unavailable"}) from None
    except TrialNotConfiguredError:
        raise HTTPException(409, {"code": TRIAL_NOT_CONFIGURED_CODE}) from None
    except Exception as exc:
        # The type only: the message could quote the email that was read.
        logger.error("Draft preview failed: draft_id=%s error_type=%s", draft_id, type(exc).__name__)
        raise HTTPException(502, {"code": "preview_failed"}) from None
    if preview.status != "succeeded":
        code = "reconnect" if preview.error_category == "auth_expired" else "preview_failed"
        raise HTTPException(502, {"code": code})
    response.headers["Cache-Control"] = "no-store"
    return {"emailCount": preview.email_count, "email": preview.email, "columns": preview.columns}


def _claim_old_draft(collection: Any, old_draft_id: str, new_draft_id: str) -> bool:
    """Atomically claim an approved old draft before approving its replacement.

    Returns True if this call acquired (or already held) the claim on an approved
    old draft. Raises 409 if another replacement already claimed or replaced it.
    Returns False if the old draft is missing or not approved.
    """
    try:
        old_doc = collection.find_one({"draftId": old_draft_id})
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if old_doc is None:
        return False
    old_status = old_doc["status"]
    if old_status == "replaced":
        if old_doc.get("replacedByDraftId") != new_draft_id:
            raise HTTPException(409, ANOTHER_CHANGE_APPROVED_DETAIL)
        return False
    if old_status != "approved":
        return False

    try:
        claimed = collection.find_one_and_update(
            {
                "draftId": old_draft_id,
                "status": "approved",
                "replacedByDraftId": None,
            },
            {"$set": {"replacedByDraftId": new_draft_id}},
            return_document=ReturnDocument.AFTER,
        )
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if claimed is not None:
        return True

    # Claim failed: inspect the current state of the old draft.
    try:
        latest = collection.find_one({"draftId": old_draft_id})
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if latest is None:
        return False
    if latest["status"] == "replaced":
        if latest.get("replacedByDraftId") != new_draft_id:
            raise HTTPException(409, ANOTHER_CHANGE_APPROVED_DETAIL)
        return False
    if latest["status"] == "approved":
        if latest.get("replacedByDraftId") == new_draft_id:
            return True
        raise HTTPException(409, ANOTHER_CHANGE_APPROVED_DETAIL)
    return False


def _release_old_draft_claim(collection: Any, old_draft_id: str, new_draft_id: str) -> None:
    try:
        collection.find_one_and_update(
            {
                "draftId": old_draft_id,
                "status": "approved",
                "replacedByDraftId": new_draft_id,
            },
            {"$set": {"replacedByDraftId": None}},
            return_document=ReturnDocument.AFTER,
        )
    except PyMongoError:
        logger.error(
            "Failed to release replacement claim: old_draft_id=%s draft_id=%s",
            old_draft_id,
            new_draft_id,
        )


def _release_old_draft_claim_if_unapproved(
    collection: Any, old_draft_id: str, new_draft_id: str
) -> None:
    try:
        latest_new = collection.find_one({"draftId": new_draft_id})
    except PyMongoError:
        logger.error(
            "Failed to re-read draft before releasing replacement claim: "
            "old_draft_id=%s draft_id=%s",
            old_draft_id,
            new_draft_id,
        )
        return
    if latest_new is None or latest_new.get("status") == "approved":
        return
    _release_old_draft_claim(collection, old_draft_id, new_draft_id)


def _finalize_replacement(collection: Any, old_draft_id: str, new_draft_id: str) -> None:
    """Transfer schedule and mark an approved old draft as replaced."""
    try:
        old_doc = collection.find_one({"draftId": old_draft_id})
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if old_doc is None:
        return
    old_status = old_doc["status"]
    if old_status == "replaced":
        if old_doc.get("replacedByDraftId") == new_draft_id:
            return
        raise HTTPException(409, ANOTHER_CHANGE_APPROVED_DETAIL)
    if old_status != "approved":
        return

    holder = old_doc.get("replacedByDraftId")
    if holder not in (None, new_draft_id):
        raise HTTPException(409, ANOTHER_CHANGE_APPROVED_DETAIL)

    # Local import avoids an import cycle between drafts.py and schedules.py.
    from app.schedules import transfer_schedule

    transfer_schedule(old_draft_id, new_draft_id)

    try:
        updated_old = _cas_update(
            collection,
            old_draft_id,
            old_doc["revision"],
            "approved",
            {
                "status": "replaced",
                "replacedByDraftId": new_draft_id,
                "error": None,
                "startedAt": None,
            },
        )
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if updated_old is None:
        try:
            latest = collection.find_one({"draftId": old_draft_id})
        except PyMongoError:
            raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
        if latest is None:
            return
        if latest["status"] == "replaced":
            if latest.get("replacedByDraftId") == new_draft_id:
                return
            raise HTTPException(409, ANOTHER_CHANGE_APPROVED_DETAIL)
        if latest["status"] == "approved":
            raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL)


@router.post("/drafts/{draft_id}/decision")
def decide_draft(draft_id: str, body: DecisionRequest):
    collection = drafts_collection()
    doc = _get_draft_or_404(collection, draft_id)
    if doc["revision"] != body.revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    status = doc["status"]
    replaces_draft_id = doc.get("replacesDraftId")
    if body.decision == "approve":
        if status == "approved" and isinstance(replaces_draft_id, str):
            _finalize_replacement(collection, replaces_draft_id, draft_id)
            return _serialize_draft(doc)
        trial_result = doc.get("trialResult")
        if status != "tested" or not trial_result or trial_result.get("status") != "succeeded":
            raise HTTPException(409, WRONG_STATE_DETAIL)
        _refuse_if_outdated(collection, doc)
        next_status = "approved"
    else:
        if status not in REJECT_ALLOWED_STATUSES:
            raise HTTPException(409, WRONG_STATE_DETAIL)
        next_status = "rejected"

    claimed_old = False
    if next_status == "approved" and isinstance(replaces_draft_id, str):
        claimed_old = _claim_old_draft(collection, replaces_draft_id, draft_id)

    try:
        updated = _cas_update(
            collection,
            draft_id,
            body.revision,
            status,
            {
                "status": next_status,
                "error": None,
                "startedAt": None,
            },
        )
    except PyMongoError:
        if claimed_old and isinstance(replaces_draft_id, str):
            _release_old_draft_claim_if_unapproved(collection, replaces_draft_id, draft_id)
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if updated is None:
        if claimed_old and isinstance(replaces_draft_id, str):
            _release_old_draft_claim_if_unapproved(collection, replaces_draft_id, draft_id)
        raise _conflict_after_failed_cas(collection, draft_id, body.revision)

    if next_status == "approved" and isinstance(replaces_draft_id, str):
        _finalize_replacement(collection, replaces_draft_id, draft_id)
    elif next_status == "rejected" and isinstance(replaces_draft_id, str):
        _release_old_draft_claim(collection, replaces_draft_id, draft_id)
    return _serialize_draft(updated)


def _check_changeable_draft(doc: dict[str, Any], expected_revision: int) -> None:
    if doc["revision"] != expected_revision:
        raise HTTPException(409, STALE_REVISION_DETAIL)
    if doc["status"] not in CHANGE_ALLOWED_STATUSES:
        raise HTTPException(409, WRONG_STATE_DETAIL)
    if not isinstance(doc.get("state"), dict):
        raise HTTPException(409, WRONG_STATE_DETAIL)


@router.post("/drafts/{draft_id}/changes", status_code=202)
def propose_draft_change(draft_id: str, body: ChangeRequest, background_tasks: BackgroundTasks):
    if has_secret(body.message):
        raise HTTPException(422, SECRET_IN_CHANGE_MESSAGE_DETAIL)
    collection = drafts_collection()
    doc = _get_draft_or_404(collection, draft_id)
    _check_changeable_draft(doc, body.revision)
    packet = _load_authorized_packet(doc["recordingId"])
    # Re-read and re-check revision and status right before inserting.
    latest = _get_draft_or_404(collection, draft_id)
    _check_changeable_draft(latest, body.revision)
    outdated = _outdated_reason(latest["state"])
    new_draft_id = uuid4().hex
    new_doc = {
        "draftId": new_draft_id,
        "recordingId": latest["recordingId"],
        "replacesDraftId": draft_id,
        "replacedByDraftId": None,
        "revision": 1,
        "status": "drafting",
        "goal": "",
        "steps": [],
        "questions": [],
        "trialResult": None,
        "error": None,
        "state": None,
        "failedFrom": None,
        "startedAt": _now_ms(),
        "createdAt": _now_iso(),
    }
    if outdated:
        new_doc.update(
            status="failed",
            failedFrom="outdated",
            error={"code": OUTDATED_CODE, "message": outdated},
            startedAt=None,
        )
    try:
        collection.insert_one(new_doc)
    except PyMongoError:
        raise HTTPException(503, STORAGE_UNAVAILABLE_DETAIL) from None
    if outdated:
        return {"draftId": new_draft_id, "status": "failed"}
    background_tasks.add_task(
        _run_change_task,
        new_draft_id,
        1,
        latest["state"],
        body.message.strip(),
        packet,
    )
    return {"draftId": new_draft_id, "status": "drafting"}
