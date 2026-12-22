import copy
import json
import logging
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from gridfs.errors import NoFile
from pymongo import ReturnDocument

from app import ai_provider
from app.core.config import settings
from app.draft_provider import (
    DraftResult,
    ProviderNotConfiguredError,
    SimulatedDraftProvider,
    UnavailableDraftProvider,
)
from app.drafts import (
    ChangeRequest,
    PROVIDER_ERROR_CODE,
    PROVIDER_ERROR_MESSAGE,
    SECRET_IN_CHANGE_MESSAGE_DETAIL,
    STALE_REVISION_DETAIL,
    WRONG_STATE_DETAIL,
)
from app.main import app


class FakeDraftsCollection:
    def __init__(self):
        self._lock = threading.Lock()
        self._docs: dict[str, dict] = {}

    def insert_one(self, doc: dict):
        with self._lock:
            self._docs[doc["draftId"]] = copy.deepcopy(doc)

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


RECORDING_ID = "d" * 32


def _make_session(*, approved: bool = True, allowed_for_ai: bool = True) -> dict:
    return {
        "id": "rec_chg_test",
        "version": "1.0",
        "workflowName": "Copy invoice emails to Excel",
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
        "events": [
            {"type": 4, "timestamp": 1100, "data": {"href": "https://mail.google.com/"}},
            {"type": 4, "timestamp": 1200, "data": {"href": "https://excel.cloud.microsoft/"}},
        ],
        "captures": [],
        "review": {
            "approved": approved,
            "allowedForAI": allowed_for_ai,
            "taskDescription": "Copy invoice emails from Acme into Excel with sender, subject and date",
            "reviewedAt": 3200,
        },
    }


@pytest.fixture
def sim_env(monkeypatch):
    collection = FakeDraftsCollection()
    recs = FakeRecordings({RECORDING_ID: json.dumps(_make_session()).encode()})
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: collection)
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    monkeypatch.setattr(settings, "draft_provider", "simulated")
    monkeypatch.setattr(settings, "draft_timeout_seconds", 600)
    return collection, recs, TestClient(app)


def _create_ready_draft(client: TestClient) -> dict:
    create = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert create.status_code == 202
    draft_id = create.json()["draftId"]
    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["replacesDraftId"] is None
    ans = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": draft["revision"],
            "answers": [{"questionId": "q_duplicates", "value": "Skip duplicates"}],
        },
    )
    assert ans.status_code == 202
    ready = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert ready["status"] == "ready"
    return ready


def test_change_from_ready_creates_new_draft_and_keeps_old_unchanged(sim_env, caplog):
    collection, _, client = sim_env
    caplog.set_level(logging.INFO)
    ready = _create_ready_draft(client)
    old_doc_before = collection.find_one({"draftId": ready["draftId"]})

    secret_msg = "UNIQUE_CHANGE_9911 only keep From and Subject"
    resp = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": secret_msg},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert set(body) == {"draftId", "status"}
    assert body["status"] == "drafting"
    new_draft_id = body["draftId"]
    assert new_draft_id != ready["draftId"]

    new_draft = client.get(f"/api/v1/drafts/{new_draft_id}").json()
    assert new_draft["replacesDraftId"] == ready["draftId"]
    assert new_draft["status"] == "needs_answers"
    assert len(new_draft["questions"]) == 1
    q = new_draft["questions"][0]
    assert q["id"] == "q_columns"
    assert q["suggestedAnswer"] == ["From", "Subject"]
    assert q["currentAnswer"] == ["From", "Subject", "Received date"]

    # Old draft completely unchanged
    assert collection.find_one({"draftId": ready["draftId"]}) == old_doc_before

    # Message is neither stored nor logged
    assert secret_msg not in json.dumps(collection.find_one({"draftId": new_draft_id}))
    assert secret_msg not in caplog.text

    # No trial allowed before answering the new draft's questions
    trial = client.post(
        f"/api/v1/drafts/{new_draft_id}/trial",
        json={"revision": new_draft["revision"], "confirmed": True},
    )
    assert trial.status_code == 409
    assert trial.json()["detail"] == WRONG_STATE_DETAIL


def test_change_allowed_from_tested_and_approved(sim_env):
    _, _, client = sim_env
    ready = _create_ready_draft(client)

    trial = client.post(
        f"/api/v1/drafts/{ready['draftId']}/trial",
        json={"revision": ready["revision"], "confirmed": True},
    )
    assert trial.status_code == 202
    tested = client.get(f"/api/v1/drafts/{ready['draftId']}").json()
    assert tested["status"] == "tested"

    chg_tested = client.post(
        f"/api/v1/drafts/{tested['draftId']}/changes",
        json={"revision": tested["revision"], "message": "Only keep From and Subject"},
    )
    assert chg_tested.status_code == 202
    assert client.get(f"/api/v1/drafts/{chg_tested.json()['draftId']}").json()["replacesDraftId"] == tested["draftId"]

    decision = client.post(
        f"/api/v1/drafts/{tested['draftId']}/decision",
        json={"revision": tested["revision"], "decision": "approve"},
    )
    assert decision.status_code == 200
    approved = decision.json()
    assert approved["status"] == "approved"

    chg_approved = client.post(
        f"/api/v1/drafts/{approved['draftId']}/changes",
        json={"revision": approved["revision"], "message": "Only keep From and Subject"},
    )
    assert chg_approved.status_code == 202
    assert client.get(f"/api/v1/drafts/{chg_approved.json()['draftId']}").json()["replacesDraftId"] == approved["draftId"]


def test_change_conflicts_and_validation(sim_env):
    collection, recs, client = sim_env

    # 404 for unknown draft
    assert client.post(
        "/api/v1/drafts/missing/changes",
        json={"revision": 1, "message": "Change something"},
    ).status_code == 404

    # 409 from needs_answers
    create = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    needs = client.get(f"/api/v1/drafts/{create.json()['draftId']}").json()
    resp = client.post(
        f"/api/v1/drafts/{needs['draftId']}/changes",
        json={"revision": needs["revision"], "message": "Change something"},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == WRONG_STATE_DETAIL

    # Stale revision -> 409
    ready = _create_ready_draft(client)
    stale = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"] + 1, "message": "Change something"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == STALE_REVISION_DETAIL

    # Validation errors -> 422
    for bad_body in (
        {"revision": ready["revision"], "message": ""},
        {"revision": ready["revision"], "message": "   "},
        {"revision": ready["revision"], "message": "x" * 501},
        {"revision": ready["revision"], "message": "ok", "extra": True},
        {"revision": 0, "message": "ok"},
    ):
        r = client.post(f"/api/v1/drafts/{ready['draftId']}/changes", json=bad_body)
        assert r.status_code == 422

    # Re-checks recording approval and AI permission
    recs._items[RECORDING_ID] = json.dumps(_make_session(allowed_for_ai=False)).encode()
    forbidden = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": "Change columns"},
    )
    assert forbidden.status_code == 403

    # Also fails with 409 from rejected
    recs._items[RECORDING_ID] = json.dumps(_make_session(allowed_for_ai=True)).encode()
    rejected = client.post(
        f"/api/v1/drafts/{ready['draftId']}/decision",
        json={"revision": ready["revision"], "decision": "reject"},
    ).json()
    assert collection.find_one({"draftId": ready["draftId"]})["status"] == "rejected"
    assert client.post(
        f"/api/v1/drafts/{rejected['draftId']}/changes",
        json={"revision": rejected["revision"], "message": "Change columns"},
    ).status_code == 409


def test_change_draft_timeout_marks_failed(sim_env):
    collection, _, client = sim_env
    ready = _create_ready_draft(client)
    new_id = "f" * 32
    collection.insert_one({
        "draftId": new_id,
        "recordingId": RECORDING_ID,
        "replacesDraftId": ready["draftId"],
        "revision": 1,
        "status": "drafting",
        "goal": "",
        "steps": [],
        "questions": [],
        "trialResult": None,
        "error": None,
        "state": None,
        "failedFrom": None,
        "startedAt": int((time.time() - settings.draft_timeout_seconds - 5) * 1000),
    })
    resp = client.get(f"/api/v1/drafts/{new_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "failed"
    assert data["error"]["code"] == "interrupted"
    assert data["replacesDraftId"] == ready["draftId"]


def test_unavailable_provider_fails_change_draft(sim_env, monkeypatch):
    _, _, client = sim_env
    ready = _create_ready_draft(client)

    with pytest.raises(ProviderNotConfiguredError):
        UnavailableDraftProvider().propose_change({}, "msg", packet={}, draft_id="x")

    monkeypatch.setattr(settings, "draft_provider", "none")
    resp = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": "Only keep From"},
    )
    assert resp.status_code == 202
    failed = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "ai_not_configured"


def _load_ai_test_helpers():
    pytest.importorskip("teachonce_ai")
    ai_tests_dir = str(Path(__file__).resolve().parents[2] / "ai" / "tests")
    if ai_tests_dir not in sys.path:
        sys.path.insert(0, ai_tests_dir)
    from intent_helpers import DESCRIBED, FakeIntentModel
    from test_gmail_to_excel_e2e import ExcelReviewMcp

    return DESCRIBED, FakeIntentModel, ExcelReviewMcp


def test_ai_provider_propose_change_and_error_mapping(monkeypatch):
    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    collection = FakeDraftsCollection()
    recs = FakeRecordings({RECORDING_ID: json.dumps(_make_session()).encode()})
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: collection)
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    monkeypatch.setattr(settings, "draft_provider", "ai")
    monkeypatch.setattr(settings, "draft_timeout_seconds", 600)
    monkeypatch.setattr(ai_provider, "_cached_deps", {})

    model = FakeIntentModel(
        INTENT,
        {
            "supported": True,
            "emailSearch": None,
            "columns": ["From", "Subject"],
            "summaryEmailTo": None,
        },
        {
            "supported": False,
            "emailSearch": None,
            "columns": None,
            "summaryEmailTo": None,
        },
    )
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    monkeypatch.setattr(drafting, "load_drafting_dependencies", lambda task="gmail-to-excel": deps)
    client = TestClient(app)

    # Create and answer initial draft
    draft_id = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID}).json()["draftId"]
    initial = client.get(f"/api/v1/drafts/{draft_id}").json()
    by_slug = {q["id"].split("_", 2)[2]: q for q in initial["questions"]}
    client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": initial["revision"],
            "answers": [
                {"questionId": by_slug["query"]["id"], "value": "from:acme subject:invoice"},
                {"questionId": by_slug["columns"]["id"], "value": ["From", "Subject", "Received date"]},
                {"questionId": by_slug["summary_email"]["id"], "value": "owner@example.com"},
            ],
        },
    )
    ready = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert ready["status"] == "ready"

    # Valid change via AI provider
    chg = client.post(
        f"/api/v1/drafts/{draft_id}/changes",
        json={"revision": ready["revision"], "message": "Only keep From and Subject"},
    )
    assert chg.status_code == 202
    changed = client.get(f"/api/v1/drafts/{chg.json()['draftId']}").json()
    assert changed["replacesDraftId"] == draft_id
    assert changed["status"] == "needs_answers"
    assert len(changed["questions"]) == 1
    assert changed["questions"][0]["suggestedAnswer"] == ["From", "Subject"]
    assert changed["questions"][0]["currentAnswer"] == ["From", "Subject", "Received date"]

    # Unsupported change -> failed with change_not_supported
    unsup = client.post(
        f"/api/v1/drafts/{draft_id}/changes",
        json={"revision": ready["revision"], "message": "Add a VAT column"},
    )
    assert unsup.status_code == 202
    failed = client.get(f"/api/v1/drafts/{unsup.json()['draftId']}").json()
    assert failed["status"] == "failed"
    assert failed["error"] == {
        "code": "change_not_supported",
        "message": "TeachOnce cannot make that change yet.",
    }

    # Verify INVALID_CHANGE mapping
    mapped = ai_provider._map_drafting_error(drafting.DraftingError("INVALID_CHANGE", "secret detail"))
    assert mapped.code == "invalid_change"
    assert "secret detail" not in mapped.message


@pytest.mark.parametrize(
    "secret_message",
    [
        "search for password: supersecret123",
        "use sk-1234567890123456789012345",
    ],
)
def test_change_refuses_secrets_in_message(sim_env, secret_message):
    collection, _, client = sim_env
    ready = _create_ready_draft(client)
    before = set(collection._docs)

    resp = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": secret_message},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == SECRET_IN_CHANGE_MESSAGE_DETAIL
    assert "supersecret123" not in resp.text
    assert "sk-1234567890123456789012345" not in resp.text
    assert set(collection._docs) == before


@pytest.mark.parametrize(
    "allowed_message",
    [
        "search for password reset emails",
        "send the summary to alice@example.com",
        "ignore emails containing [removed]",
    ],
)
def test_change_allows_ordinary_words_and_emails(sim_env, allowed_message):
    _, _, client = sim_env
    ready = _create_ready_draft(client)

    resp = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": allowed_message},
    )
    assert resp.status_code == 202


def test_change_rechecks_source_draft_before_insert(sim_env, monkeypatch):
    collection, _, client = sim_env
    ready = _create_ready_draft(client)
    draft_id = ready["draftId"]

    # Revision changed while loading the recording -> 409 stale revision, nothing inserted
    from app import drafts as drafts_mod

    orig_load = drafts_mod._load_authorized_packet

    def bump_revision(recording_id_hex: str):
        collection._docs[draft_id]["revision"] += 1
        return orig_load(recording_id_hex)

    monkeypatch.setattr("app.drafts._load_authorized_packet", bump_revision)
    before = set(collection._docs)
    resp = client.post(
        f"/api/v1/drafts/{draft_id}/changes",
        json={"revision": ready["revision"], "message": "Only keep From"},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == STALE_REVISION_DETAIL
    assert set(collection._docs) == before

    # Status changed while loading the recording -> 409 wrong state, nothing inserted
    current_rev = collection._docs[draft_id]["revision"]

    def mark_rejected(recording_id_hex: str):
        collection._docs[draft_id]["status"] = "rejected"
        return orig_load(recording_id_hex)

    monkeypatch.setattr("app.drafts._load_authorized_packet", mark_rejected)
    resp = client.post(
        f"/api/v1/drafts/{draft_id}/changes",
        json={"revision": current_rev, "message": "Only keep From"},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"] == WRONG_STATE_DETAIL
    assert set(collection._docs) == before


def test_validation_error_does_not_echo_input_ctx_or_url(sim_env):
    _, _, client = sim_env
    ready = _create_ready_draft(client)
    sentinel = "RAW_INPUT_SECRET_VALUE_4455"

    resp = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": sentinel * 30},
    )
    assert resp.status_code == 422
    assert sentinel not in resp.text
    body = resp.json()
    assert isinstance(body["detail"], list)
    assert body["detail"]
    for item in body["detail"]:
        assert set(item) == {"loc", "msg", "type"}
        assert "input" not in item
        assert "ctx" not in item
        assert "url" not in item


def test_change_result_without_questions_fails_draft(sim_env, monkeypatch):
    _, _, client = sim_env
    ready = _create_ready_draft(client)

    class EmptyQuestionsProvider(SimulatedDraftProvider):
        def propose_change(self, state, message, *, packet, draft_id):
            return DraftResult(
                goal="Updated goal",
                steps=[],
                questions=[],
                state={"provider": "simulated", "draftId": draft_id, "stage": "ready"},
            )

    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: EmptyQuestionsProvider())
    resp = client.post(
        f"/api/v1/drafts/{ready['draftId']}/changes",
        json={"revision": ready["revision"], "message": "Only keep From"},
    )
    assert resp.status_code == 202
    failed = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert failed["status"] == "failed"
    assert failed["error"] == {
        "code": PROVIDER_ERROR_CODE,
        "message": PROVIDER_ERROR_MESSAGE,
    }


def test_change_message_length_counts_after_trimming():
    assert ChangeRequest(revision=1, message=" " + "a" * 500 + "\n").message == "a" * 500
    for bad in ("   ", "a" * 501):
        with pytest.raises(ValueError):
            ChangeRequest(revision=1, message=bad)
