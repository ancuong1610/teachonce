import copy
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from gridfs.errors import NoFile
from pydantic import ValidationError
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app.core.config import Settings, settings
from app.draft_provider import DraftResult, Question, SimulatedDraftProvider, Step
from app.drafts import (
    STALE_REVISION_DETAIL,
    TRIAL_PROVIDER_ERROR_MESSAGE,
    WRONG_STATE_DETAIL,
    _run_draft_task,
    _run_trial_task,
)
from app.main import app


class FakeDraftsCollection:
    """Thread-safe in-memory stand-in for PyMongo collection supporting atomic CAS."""

    def __init__(self):
        self._lock = threading.Lock()
        self._docs: dict[str, dict] = {}

    def insert_one(self, doc: dict):
        with self._lock:
            self._docs[doc["draftId"]] = copy.deepcopy(doc)

    def find(self, query: dict, projection: dict | None = None):
        with self._lock:
            results = []
            for doc in self._docs.values():
                matched = True
                for k, v in query.items():
                    actual = doc.get(k)
                    if isinstance(v, dict) and "$nin" in v:
                        if actual in v["$nin"]:
                            matched = False
                            break
                    elif actual != v:
                        matched = False
                        break
                if matched:
                    if projection is None:
                        results.append(copy.deepcopy(doc))
                    else:
                        projected = {}
                        if projection.get("_id", 1) and "_id" in doc:
                            projected["_id"] = copy.deepcopy(doc["_id"])
                        for path, inc in projection.items():
                            if not inc or path == "_id":
                                continue
                            parts = path.split(".")
                            if len(parts) == 1:
                                if path in doc:
                                    projected[path] = copy.deepcopy(doc[path])
                            elif len(parts) == 2:
                                parent = doc.get(parts[0])
                                if isinstance(parent, dict) and parts[1] in parent:
                                    projected.setdefault(parts[0], {})[parts[1]] = copy.deepcopy(parent[parts[1]])
                        results.append(projected)
            return results

    def find_one(self, query: dict):
        with self._lock:
            doc = self._docs.get(query.get("draftId"))
            if doc is None or not all(doc.get(k) == v for k, v in query.items()):
                return None
            return copy.deepcopy(doc)

    def find_one_and_update(
        self,
        query: dict,
        update: dict,
        return_document=ReturnDocument.BEFORE,
    ):
        with self._lock:
            doc = self._docs.get(query.get("draftId"))
            if doc is None or not all(doc.get(k) == v for k, v in query.items()):
                return None
            before = copy.deepcopy(doc)
            for key, value in update.get("$set", {}).items():
                doc[key] = copy.deepcopy(value)
            for key, delta in update.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + delta
            after = copy.deepcopy(doc)
            return after if return_document == ReturnDocument.AFTER else before


class FakeRecordings:
    def __init__(self, items: dict[str, bytes]):
        self._items = items

    def get(self, key: str):
        if key not in self._items:
            raise NoFile()
        result = Mock()
        result.read.return_value = self._items[key]
        return result


def make_session(*, approved: bool = True, allowed_for_ai: bool = True, include_review: bool = True) -> dict:
    session = {
        "id": "rec_test",
        "version": "1.0",
        "workflowName": "Check invoices",
        "href": "https://mail.google.com/",
        "startedAt": 1000,
        "endedAt": 3000,
        "privacy": {
            "maskAllInputs": True,
            "maskTextClass": "rr-mask",
            "blockClass": "rr-block",
            "ignoreClass": "rr-ignore",
            "collectFonts": False,
        },
        "phases": [{"id": "first", "at": 999, "title": "Check inbox"}],
        "events": [{"type": 4, "timestamp": 1100, "data": {"href": "https://mail.google.com/"}}],
        "captures": [],
    }
    if include_review:
        session["review"] = {
            "approved": approved,
            "allowedForAI": allowed_for_ai,
            "taskDescription": "Copy invoice rows to Excel",
            "reviewedAt": 3200,
        }
    return session


RECORDING_ID = "a" * 32


@pytest.fixture
def env(monkeypatch):
    collection = FakeDraftsCollection()
    recs = FakeRecordings({RECORDING_ID: json.dumps(make_session()).encode()})
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: collection)
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    monkeypatch.setattr(settings, "draft_provider", "simulated")
    monkeypatch.setattr(settings, "draft_timeout_seconds", 600)
    return collection, recs, TestClient(app)


def _create_ready_draft(client: TestClient) -> dict:
    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    draft_id = resp.json()["draftId"]
    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["status"] == "needs_answers"
    resp = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": draft["revision"],
            "answers": [{"questionId": "q_duplicates", "value": "Skip duplicates"}],
        },
    )
    assert resp.status_code == 202
    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["status"] == "ready"
    return draft


def test_full_happy_path_simulated(env):
    collection, _, client = env
    create = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert create.status_code == 202
    created = create.json()
    assert created["status"] == "drafting"
    draft_id = created["draftId"]

    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["status"] == "needs_answers"
    assert len(draft["questions"]) == 1
    assert "state" not in draft
    assert "state" in collection.find_one({"draftId": draft_id})

    answered = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": draft["revision"],
            "answers": [{"questionId": draft["questions"][0]["id"], "value": "Skip duplicates"}],
        },
    )
    assert answered.status_code == 202
    assert answered.json()["status"] == "drafting"

    ready = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert ready["status"] == "ready"
    assert len(ready["steps"]) == 6
    assert ready["questions"] == []
    assert "state" not in ready

    trial = client.post(
        f"/api/v1/drafts/{draft_id}/trial",
        json={"revision": ready["revision"], "confirmed": True},
    )
    assert trial.status_code == 202
    assert trial.json()["status"] == "testing"

    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["status"] == "tested"
    assert tested["trialResult"]["status"] == "succeeded"
    assert "simulated" in tested["trialResult"]["message"].lower()
    assert len(tested["trialResult"]["steps"]) == 6
    assert "state" not in tested

    approved = client.post(
        f"/api/v1/drafts/{draft_id}/decision",
        json={"revision": tested["revision"], "decision": "approve"},
    )
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "approved"
    assert "state" not in body


@pytest.mark.parametrize(
    "kwargs",
    [
        {"include_review": False},
        {"include_review": True, "approved": True, "allowed_for_ai": False},
    ],
)
def test_no_ai_permission_never_calls_provider(env, monkeypatch, kwargs):
    collection, _, client = env
    recs = FakeRecordings({RECORDING_ID: json.dumps(make_session(**kwargs)).encode()})
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    provider = Mock()
    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: provider)

    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 403
    provider.create_draft.assert_not_called()
    assert collection._docs == {}


def test_unknown_recording_returns_404(env):
    _, _, client = env
    resp = client.post("/api/v1/drafts", json={"recordingId": "b" * 32})
    assert resp.status_code == 404


def test_default_provider_is_unavailable(env, monkeypatch):
    _, _, client = env
    monkeypatch.delenv("TEACHONCE_DRAFT_PROVIDER", raising=False)
    monkeypatch.delenv("draft_provider", raising=False)
    fresh_settings = Settings(_env_file=None)
    assert fresh_settings.draft_provider == "unavailable"
    monkeypatch.setattr("app.draft_provider.settings", fresh_settings)
    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    draft = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert draft["status"] == "failed"
    assert draft["error"]["code"] == "ai_not_configured"
    assert "state" not in draft


def test_stale_revision_returns_409(env):
    _, _, client = env
    draft = _create_ready_draft(client)
    resp = client.post(
        f"/api/v1/drafts/{draft['draftId']}/trial",
        json={"revision": draft["revision"] + 5, "confirmed": True},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == STALE_REVISION_DETAIL


def test_double_trial_click_starts_only_one(env, monkeypatch):
    collection, _, client = env
    ready = _create_ready_draft(client)
    draft_id = ready["draftId"]
    rev = ready["revision"]

    barrier = threading.Barrier(2)
    gate_lock = threading.Lock()
    entered = 0
    original_update = collection.find_one_and_update

    def synced_update(query, update, return_document=ReturnDocument.BEFORE):
        nonlocal entered
        with gate_lock:
            should_wait = entered < 2
            entered += 1
        if should_wait:
            barrier.wait(timeout=5)
        return original_update(query, update, return_document=return_document)

    monkeypatch.setattr(collection, "find_one_and_update", synced_update)

    real_provider = SimulatedDraftProvider()
    spy_provider = Mock(wraps=real_provider)
    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: spy_provider)

    def fire(_):
        return client.post(
            f"/api/v1/drafts/{draft_id}/trial",
            json={"revision": rev, "confirmed": True},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(fire, range(2)))

    codes = sorted(r.status_code for r in responses)
    assert codes == [202, 409]
    conflict = next(r for r in responses if r.status_code == 409)
    assert conflict.json()["detail"] == STALE_REVISION_DETAIL
    assert spy_provider.run_trial.call_count == 1
    assert collection.find_one({"draftId": draft_id})["status"] == "tested"


@pytest.mark.parametrize(
    "status,failed_from,trial_status",
    [
        ("drafting", None, None),
        ("ready", None, None),
        ("testing", None, None),
        ("tested", None, "succeeded"),
        ("approved", None, "succeeded"),
        ("rejected", None, None),
        ("failed", "drafting", None),
    ],
)
def test_answers_wrong_state(env, status, failed_from, trial_status):
    collection, _, client = env
    trial_result = (
        {"status": trial_status, "finishedAt": "2026-01-01T00:00:00+00:00", "steps": [], "rowsWritten": 0, "message": "ok"}
        if trial_status
        else None
    )
    collection.insert_one(
        {
            "draftId": "d1",
            "recordingId": RECORDING_ID,
            "revision": 3,
            "status": status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": trial_result,
            "error": None,
            "state": {"s": 1},
            "failedFrom": failed_from,
            "startedAt": None,
        }
    )
    resp = client.post("/api/v1/drafts/d1/answers", json={"revision": 3, "answers": []})
    assert resp.status_code == 409
    assert resp.json()["detail"] == WRONG_STATE_DETAIL


@pytest.mark.parametrize(
    "status,failed_from",
    [
        ("drafting", None),
        ("needs_answers", None),
        ("testing", None),
        ("approved", None),
        ("rejected", None),
        ("failed", "drafting"),
    ],
)
def test_trial_wrong_state(env, status, failed_from):
    collection, _, client = env
    collection.insert_one(
        {
            "draftId": "d2",
            "recordingId": RECORDING_ID,
            "revision": 2,
            "status": status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": None,
            "state": {"s": 1},
            "failedFrom": failed_from,
            "startedAt": None,
        }
    )
    resp = client.post("/api/v1/drafts/d2/trial", json={"revision": 2, "confirmed": True})
    assert resp.status_code == 409
    assert resp.json()["detail"] == WRONG_STATE_DETAIL


def test_trial_allowed_after_failed_trial_and_requires_confirmed_true(env):
    collection, _, client = env
    collection.insert_one(
        {
            "draftId": "d_retry",
            "recordingId": RECORDING_ID,
            "revision": 4,
            "status": "failed",
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": {"code": "interrupted", "message": "interrupted"},
            "state": {"provider": "simulated"},
            "failedFrom": "testing",
            "startedAt": None,
        }
    )
    assert client.post("/api/v1/drafts/d_retry/trial", json={"revision": 4, "confirmed": False}).status_code == 422
    resp = client.post("/api/v1/drafts/d_retry/trial", json={"revision": 4, "confirmed": True})
    assert resp.status_code == 202
    assert client.get("/api/v1/drafts/d_retry").json()["status"] == "tested"


@pytest.mark.parametrize(
    "status,trial_status",
    [
        ("drafting", None),
        ("needs_answers", None),
        ("ready", None),
        ("testing", None),
        ("tested", "failed"),
        ("approved", "succeeded"),
        ("rejected", None),
        ("failed", None),
    ],
)
def test_approve_wrong_state(env, status, trial_status):
    collection, _, client = env
    trial_result = (
        {"status": trial_status, "finishedAt": "2026-01-01T00:00:00+00:00", "steps": [], "rowsWritten": 0, "message": "m"}
        if trial_status
        else None
    )
    collection.insert_one(
        {
            "draftId": "d3",
            "recordingId": RECORDING_ID,
            "revision": 1,
            "status": status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": trial_result,
            "error": None,
            "state": {},
            "failedFrom": None,
            "startedAt": None,
        }
    )
    resp = client.post("/api/v1/drafts/d3/decision", json={"revision": 1, "decision": "approve"})
    assert resp.status_code == 409
    assert resp.json()["detail"] == WRONG_STATE_DETAIL


@pytest.mark.parametrize("status", ["drafting", "testing", "approved", "rejected"])
def test_reject_wrong_state(env, status):
    collection, _, client = env
    collection.insert_one(
        {
            "draftId": "d4",
            "recordingId": RECORDING_ID,
            "revision": 1,
            "status": status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": None,
            "state": {},
            "failedFrom": None,
            "startedAt": None,
        }
    )
    resp = client.post("/api/v1/drafts/d4/decision", json={"revision": 1, "decision": "reject"})
    assert resp.status_code == 409
    assert resp.json()["detail"] == WRONG_STATE_DETAIL


@pytest.mark.parametrize("status", ["needs_answers", "ready", "tested", "failed"])
def test_reject_allowed_states(env, status):
    collection, _, client = env
    collection.insert_one(
        {
            "draftId": f"dr_{status}",
            "recordingId": RECORDING_ID,
            "revision": 1,
            "status": status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": None,
            "state": {"secret": "hidden"},
            "failedFrom": None,
            "startedAt": None,
        }
    )
    resp = client.post(f"/api/v1/drafts/dr_{status}/decision", json={"revision": 1, "decision": "reject"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    assert "state" not in resp.json()


def test_answer_validation(env):
    collection, _, client = env
    collection.insert_one(
        {
            "draftId": "dq",
            "recordingId": RECORDING_ID,
            "revision": 1,
            "status": "needs_answers",
            "goal": "g",
            "steps": [],
            "questions": [
                {"id": "q_choice", "text": "t", "reason": "r", "answerType": "single_select", "options": [1, "a"], "required": True, "suggestedAnswer": None},
                {"id": "q_multi", "text": "t", "reason": "r", "answerType": "multi_select", "options": ["x", "y"], "required": True, "suggestedAnswer": None},
                {"id": "q_num", "text": "t", "reason": "r", "answerType": "number", "options": [], "required": True, "suggestedAnswer": None},
                {"id": "q_bool", "text": "t", "reason": "r", "answerType": "boolean", "options": [], "required": False, "suggestedAnswer": None},
            ],
            "trialResult": None,
            "error": None,
            "state": {"provider": "simulated"},
            "failedFrom": None,
            "startedAt": None,
        }
    )
    base = [
        {"questionId": "q_choice", "value": "a"},
        {"questionId": "q_multi", "value": ["x"]},
        {"questionId": "q_num", "value": 3},
    ]

    # Unknown question ID
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": base + [{"questionId": "nope", "value": "x"}]}).status_code == 422
    # Duplicate question ID
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": base + [{"questionId": "q_num", "value": 4}]}).status_code == 422
    # Missing required
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": base[:2]}).status_code == 422
    # Bool must not match integer option 1
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": [{"questionId": "q_choice", "value": True}, base[1], base[2]]}).status_code == 422
    # Bool must not satisfy number
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": [base[0], base[1], {"questionId": "q_num", "value": True}]}).status_code == 422
    # Invalid multi_select option
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": [base[0], {"questionId": "q_multi", "value": ["z"]}, base[2]]}).status_code == 422
    # Invalid boolean value
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": base + [{"questionId": "q_bool", "value": "yes"}]}).status_code == 422
    # Valid with optional omitted
    assert client.post("/api/v1/drafts/dq/answers", json={"revision": 1, "answers": base}).status_code == 202


def test_more_than_five_questions_refused(env, monkeypatch):
    _, _, client = env
    six_questions = [
        {
            "id": f"q{i}",
            "text": "Question?",
            "reason": "Need detail",
            "answerType": "text",
            "options": [],
            "required": True,
            "suggestedAnswer": None,
        }
        for i in range(6)
    ]
    bad_provider = Mock()
    bad_provider.create_draft.return_value = {
        "goal": "g",
        "steps": [],
        "questions": six_questions,
        "state": {"s": 1},
    }
    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: bad_provider)

    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    draft = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert draft["status"] == "failed"
    assert draft["error"]["code"] == "provider_error"


def test_provider_exception_hides_secret_from_response_and_logs(env, monkeypatch, caplog):
    _, _, client = env
    secret = "SUPER_SECRET_TOKEN_XYZ_999"
    bad_provider = Mock()
    bad_provider.create_draft.side_effect = RuntimeError(f"leaked {secret}")
    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: bad_provider)

    with caplog.at_level(logging.DEBUG):
        resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
        assert resp.status_code == 202
        draft_resp = client.get(f"/api/v1/drafts/{resp.json()['draftId']}")

    assert draft_resp.status_code == 200
    assert draft_resp.json()["status"] == "failed"
    assert secret not in draft_resp.text
    assert secret not in caplog.text
    assert "RuntimeError" in caplog.text
    assert resp.json()["draftId"] in caplog.text


def test_result_arriving_after_reject_is_ignored(env):
    collection, _, _ = env
    collection.insert_one(
        {
            "draftId": "d_late",
            "recordingId": RECORDING_ID,
            "revision": 3,
            "status": "rejected",
            "goal": "old",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": None,
            "state": {"s": "old"},
            "failedFrom": None,
            "startedAt": None,
        }
    )
    # Background task thinks draft is still at revision 2 in drafting/testing.
    _run_draft_task("d_late", 2, {})
    _run_trial_task("d_late", 2, {"provider": "simulated"}, {"confirmed": True})
    doc = collection.find_one({"draftId": "d_late"})
    assert doc["status"] == "rejected"
    assert doc["revision"] == 3
    assert doc["trialResult"] is None


@pytest.mark.parametrize("active_status,expect_rows_warning", [("drafting", False), ("testing", True)])
def test_interrupted_draft_fails_on_get(env, monkeypatch, active_status, expect_rows_warning):
    collection, _, client = env
    now_ms = 2_000_000
    monkeypatch.setattr("app.drafts._now_ms", lambda: now_ms)
    monkeypatch.setattr(settings, "draft_timeout_seconds", 600)
    collection.insert_one(
        {
            "draftId": f"d_int_{active_status}",
            "recordingId": RECORDING_ID,
            "revision": 2,
            "status": active_status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": None,
            "state": {"secret": "hidden"},
            "failedFrom": None,
            "startedAt": now_ms - 601_000,
        }
    )
    resp = client.get(f"/api/v1/drafts/d_int_{active_status}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"
    assert body["revision"] == 3
    assert body["error"]["code"] == "interrupted"
    assert "state" not in body
    if expect_rows_warning:
        assert "rows" in body["error"]["message"].lower()
        assert "automatically" in body["error"]["message"].lower()


def test_storage_failure_returns_503(env, monkeypatch):
    _, _, client = env
    broken = Mock()
    broken.find_one.side_effect = PyMongoError("down")
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: broken)
    assert client.get("/api/v1/drafts/any").status_code == 503


def test_start_trial_clears_previous_trial_result(env, monkeypatch):
    collection, _, client = env
    collection.insert_one(
        {
            "draftId": "d_clear_trial",
            "recordingId": RECORDING_ID,
            "revision": 3,
            "status": "tested",
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": {
                "status": "succeeded",
                "finishedAt": "2026-01-01T00:00:00+00:00",
                "steps": [],
                "rowsWritten": 1,
                "message": "old",
            },
            "error": None,
            "state": {"provider": "simulated"},
            "failedFrom": None,
            "startedAt": None,
        }
    )
    failing_provider = Mock()
    failing_provider.run_trial.side_effect = RuntimeError("boom")
    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: failing_provider)

    resp = client.post("/api/v1/drafts/d_clear_trial/trial", json={"revision": 3, "confirmed": True})
    assert resp.status_code == 202
    draft = client.get("/api/v1/drafts/d_clear_trial").json()
    assert draft["status"] == "failed"
    assert draft["trialResult"] is None
    assert draft["error"]["code"] == "provider_error"
    assert draft["error"]["message"] == TRIAL_PROVIDER_ERROR_MESSAGE


def test_question_options_and_duplicate_ids_validation():
    with pytest.raises(ValidationError):
        Question(id="q1", text="t", reason="r", answerType="single_select", options=[], required=True)
    with pytest.raises(ValidationError):
        Question(id="q2", text="t", reason="r", answerType="multi_select", options=[], required=True)
    optional_multi = Question(id="q3", text="t", reason="r", answerType="multi_select", options=[], required=False)
    assert optional_multi.options == []

    q = Question(id="dup_q", text="t", reason="r", answerType="text")
    with pytest.raises(ValidationError):
        DraftResult(goal="g", steps=[], questions=[q, q], state={})

    s = Step(id="dup_s", label="l", effect="read")
    with pytest.raises(ValidationError):
        DraftResult(goal="g", steps=[s, s], questions=[], state={})


@pytest.mark.parametrize("task_kind", ["draft", "trial"])
def test_get_draft_provider_failure_ends_in_failed(env, monkeypatch, task_kind):
    collection, _, _ = env
    status = "drafting" if task_kind == "draft" else "testing"
    collection.insert_one(
        {
            "draftId": f"d_prov_{task_kind}",
            "recordingId": RECORDING_ID,
            "revision": 1,
            "status": status,
            "goal": "g",
            "steps": [],
            "questions": [],
            "trialResult": None,
            "error": None,
            "state": {},
            "failedFrom": None,
            "startedAt": 1000,
        }
    )

    def broken_provider():
        raise RuntimeError("bad config")

    monkeypatch.setattr("app.drafts.get_draft_provider", broken_provider)
    if task_kind == "draft":
        _run_draft_task(f"d_prov_{task_kind}", 1, {})
    else:
        _run_trial_task(f"d_prov_{task_kind}", 1, {}, {"confirmed": True})

    doc = collection.find_one({"draftId": f"d_prov_{task_kind}"})
    assert doc["status"] == "failed"
    assert doc["error"]["code"] == "provider_error"
    if task_kind == "trial":
        assert doc["error"]["message"] == TRIAL_PROVIDER_ERROR_MESSAGE


@pytest.mark.parametrize(
    "status,failed_from,expected",
    [
        ("failed", "testing", True),
        ("failed", "drafting", False),
        ("failed", None, False),
        ("testing", "testing", False),
        ("tested", None, False),
        ("ready", None, False),
    ],
)
def test_can_retry_trial_flag(status, failed_from, expected):
    from app.drafts import _serialize_draft

    doc = {
        "draftId": "d", "revision": 1, "status": status, "goal": "g", "steps": [],
        "questions": [], "trialResult": None, "error": None, "failedFrom": failed_from,
    }
    assert _serialize_draft(doc)["canRetryTrial"] is expected


def test_list_drafts_filters_sorts_expires_and_hides_secrets(env, monkeypatch):
    from datetime import UTC, datetime

    from bson import ObjectId

    collection, _, client = env
    fixed_now_ms = int(datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC).timestamp() * 1000)
    monkeypatch.setattr("app.drafts._now_ms", lambda: fixed_now_ms)
    stale_started_at = int(datetime(2026, 12, 21, 11, 45, 0, tzinfo=UTC).timestamp() * 1000)

    def seed(draft_id: str, status: str, **extra):
        doc = {
            "draftId": draft_id,
            "recordingId": RECORDING_ID,
            "replacesDraftId": None,
            "replacedByDraftId": None,
            "revision": 1,
            "status": status,
            "goal": f"Goal {draft_id}",
            "steps": [{"id": "s1", "label": "Read emails", "effect": "read", "app": "gmail"}],
            "questions": [{"id": "q1", "text": "secret q"}],
            "trialResult": None,
            "error": None,
            "state": {"secret": "must-not-leak"},
            "failedFrom": None,
            "startedAt": None,
        }
        doc.update(extra)
        collection.insert_one(doc)

    # Excluded statuses
    seed("d_rejected", "rejected", createdAt="2026-12-22T10:00:00+00:00")
    seed("d_replaced", "replaced", createdAt="2026-12-22T11:00:00+00:00")

    # Older doc using Mongo _id generation_time only
    oid_time = datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC)
    seed("d_oid", "ready", _id=ObjectId.from_datetime(oid_time))

    # Older doc using startedAt ms fallback (stale drafting -> gets expired)
    seed("d_stale", "drafting", startedAt=stale_started_at)

    # Newest approved doc + pending change draft referencing it
    seed("d_approved", "approved", createdAt="2026-12-22T08:00:00Z")
    seed(
        "d_change",
        "needs_answers",
        replacesDraftId="d_approved",
        createdAt="2026-12-22T10:00:00+01:00",
    )

    resp = client.get("/api/v1/drafts")
    assert resp.status_code == 200
    items = resp.json()
    assert [i["draftId"] for i in items] == ["d_change", "d_approved", "d_stale", "d_oid"]

    for item in items:
        assert "state" not in item
        assert "recordingId" not in item
        assert "questions" not in item
        assert "error" not in item
        assert item["createdAt"]

    by_id = {i["draftId"]: i for i in items}
    assert by_id["d_stale"]["status"] == "failed"
    assert by_id["d_stale"]["createdAt"] == datetime.fromtimestamp(stale_started_at / 1000, UTC).isoformat()
    assert by_id["d_change"]["replacesDraftId"] == "d_approved"
    assert by_id["d_oid"]["createdAt"] == oid_time.isoformat()


def test_list_drafts_stores_created_at_and_limits_to_100(env):
    collection, _, client = env
    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    created_id = resp.json()["draftId"]
    assert isinstance(collection.find_one({"draftId": created_id})["createdAt"], str)

    for i in range(105):
        collection.insert_one(
            {
                "draftId": f"d_{i:03d}",
                "recordingId": RECORDING_ID,
                "replacesDraftId": None,
                "revision": 1,
                "status": "ready",
                "goal": f"Task {i}",
                "steps": [],
                "questions": [],
                "trialResult": None,
                "error": None,
                "state": {},
                "startedAt": None,
                "createdAt": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00",
            }
        )

    listed = client.get("/api/v1/drafts")
    assert listed.status_code == 200
    assert len(listed.json()) == 100


def test_list_drafts_returns_503_on_storage_error(env, monkeypatch):
    _, _, client = env
    broken = Mock()
    broken.find.side_effect = PyMongoError("db down")
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: broken)
    resp = client.get("/api/v1/drafts")
    assert resp.status_code == 503


OUTDATED = "This workflow was made with an older setup. Record the task again."


def _make_outdated(monkeypatch):
    monkeypatch.setattr("app.drafts._outdated_reason", lambda state: OUTDATED)


@pytest.mark.parametrize("read", ["get", "list"])
def test_outdated_draft_fails_before_asking_questions(env, monkeypatch, read):
    collection, _, client = env
    draft_id = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID}).json()["draftId"]
    _make_outdated(monkeypatch)
    if read == "list":
        assert client.get("/api/v1/drafts").json()[0]["status"] == "failed"
    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["status"] == "failed"
    assert draft["error"] == {"code": "draft_outdated", "message": OUTDATED}
    assert draft["canRetryTrial"] is False


@pytest.mark.parametrize("path,extra", [
    ("answers", {"answers": [{"questionId": "q_duplicates", "value": "Skip duplicates"}]}),
    ("trial", {"confirmed": True}),
])
def test_outdated_draft_rejects_answers_and_trial(env, monkeypatch, path, extra):
    collection, _, client = env
    draft_id = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID}).json()["draftId"]
    revision = client.get(f"/api/v1/drafts/{draft_id}").json()["revision"]
    if path == "trial":
        collection._docs[draft_id]["status"] = "ready"
    _make_outdated(monkeypatch)
    resp = client.post(f"/api/v1/drafts/{draft_id}/{path}", json={"revision": revision, **extra})
    assert resp.status_code == 409
    assert collection._docs[draft_id]["error"]["code"] == "draft_outdated"


def test_change_of_outdated_approved_draft_fails_at_once(env, monkeypatch):
    collection, _, client = env
    draft = _create_ready_draft(client)
    collection._docs[draft["draftId"]]["status"] = "approved"
    _make_outdated(monkeypatch)
    resp = client.post(
        f"/api/v1/drafts/{draft['draftId']}/changes",
        json={"revision": draft["revision"], "message": "Also add the date"},
    )
    assert resp.status_code == 202
    change = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert change["status"] == "failed"
    assert change["error"]["message"] == OUTDATED
    assert change["questions"] == []
    assert collection._docs[draft["draftId"]]["status"] == "approved"


def test_outdated_tested_draft_cannot_be_approved(env, monkeypatch):
    collection, _, client = env
    draft = _create_ready_draft(client)
    collection._docs[draft["draftId"]].update(status="tested", trialResult={"status": "succeeded"})
    _make_outdated(monkeypatch)
    resp = client.post(
        f"/api/v1/drafts/{draft['draftId']}/decision",
        json={"revision": draft["revision"], "decision": "approve"},
    )
    assert resp.status_code == 409
    assert collection._docs[draft["draftId"]]["status"] == "failed"


@pytest.mark.parametrize("list_first", [False, True])
def test_outdated_after_failed_trial_keeps_the_row_warning(env, monkeypatch, list_first):
    collection, _, client = env
    draft = _create_ready_draft(client)
    collection._docs[draft["draftId"]].update(
        status="failed", failedFrom="testing",
        error={"code": "interrupted", "message": "Rows may have been written."},
    )
    _make_outdated(monkeypatch)
    if list_first:
        assert client.get("/api/v1/drafts").json()[0]["status"] == "failed"
    error = client.get(f"/api/v1/drafts/{draft['draftId']}").json()["error"]
    assert error["message"] == f"Rows may have been written. {OUTDATED}"
