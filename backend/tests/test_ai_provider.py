import builtins
import copy
import json
import logging
import sys
import threading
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
    DraftProviderError,
    ProviderNotConfiguredError,
    get_draft_provider,
)
from app.drafts import TRIAL_NOT_CONFIGURED_CODE, TRIAL_NOT_CONFIGURED_MESSAGE
from app.main import app


class FakeDraftsCollection:
    """Thread-safe in-memory stand-in for PyMongo collection supporting atomic CAS."""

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


RECORDING_ID = "c" * 32


def _make_approved_session() -> dict:
    return {
        "id": "rec_ai_test",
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
            "approved": True,
            "allowedForAI": True,
            "taskDescription": "Copy new invoice emails to Excel and email a summary",
            "reviewedAt": 3200,
        },
    }


def _load_ai_test_helpers():
    pytest.importorskip("teachonce_ai")
    ai_tests_dir = str(Path(__file__).resolve().parents[2] / "ai" / "tests")
    if ai_tests_dir not in sys.path:
        sys.path.insert(0, ai_tests_dir)
    from test_gmail_to_excel_e2e import (
        PLAN_RESPONSE,
        DeterministicExcelModel,
        ExcelReviewMcp,
    )

    return PLAN_RESPONSE, DeterministicExcelModel, ExcelReviewMcp


def _two_question_plan(base_plan: dict) -> dict:
    plan = copy.deepcopy(base_plan)
    action_map = {
        "action_gmail_search": "action_0",
        "action_excel_append": "action_1",
        "action_gmail_notify": "action_0",
    }
    evidence_map = {
        "evt_gmail_message": "evt_0",
        "evt_excel_append": "evt_1",
    }

    def remap_tree(node):
        if isinstance(node, dict):
            for key, value in list(node.items()):
                if key == "evidenceActionIds" and isinstance(value, list):
                    node[key] = list(dict.fromkeys(action_map.get(item, "action_0") for item in value))
                elif key == "evidenceRefIds" and isinstance(value, list):
                    node[key] = list(dict.fromkeys(evidence_map.get(item, "evt_0") for item in value))
                else:
                    remap_tree(value)
        elif isinstance(node, list):
            for item in node:
                remap_tree(item)

    remap_tree(plan)
    for step in plan["steps"]:
        if step["stepId"] == "step_search":
            for field in step["config"]:
                if field["fieldPath"] == "query":
                    field["value"] = None
                    field["provenance"] = [{"kind": "inferred"}]
        if step["stepId"] == "step_notify":
            for field in step["config"]:
                if field["fieldPath"] == "sendTo":
                    field["value"] = None
                    field["provenance"] = [{"kind": "inferred"}]
    plan["readiness"] = {
        "status": "draft_valid",
        "issues": [
            {
                "issueId": "TECHNICAL_CAPABILITY_REVIEW",
                "severity": "blocking",
                "message": "Review inferred steps.",
            },
            {
                "issueId": "MISSING_QUERY",
                "severity": "blocking",
                "message": "Missing query.",
                "stepId": "step_search",
                "fieldPath": "query",
            },
            {
                "issueId": "MISSING_SEND_TO",
                "severity": "blocking",
                "message": "Missing recipient.",
                "stepId": "step_notify",
                "fieldPath": "sendTo",
            },
        ],
    }
    return plan


def _assert_no_workflow_leak(payload: dict | str) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    for forbidden in ("workflowDraft", "workflow_draft", "n8n-nodes-base", "step_search", "step_excel"):
        assert forbidden not in text


@pytest.fixture
def ai_env(monkeypatch):
    collection = FakeDraftsCollection()
    recs = FakeRecordings({RECORDING_ID: json.dumps(_make_approved_session()).encode()})
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: collection)
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    monkeypatch.setattr(settings, "draft_provider", "ai")
    monkeypatch.setattr(settings, "draft_timeout_seconds", 600)
    monkeypatch.setattr(ai_provider, "_cached_deps", {})
    return collection, recs, TestClient(app)


def test_full_path_ai_provider_and_trial_not_configured(ai_env, monkeypatch, caplog):
    PLAN_RESPONSE, DeterministicExcelModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    collection, _, client = ai_env
    model = DeterministicExcelModel(_two_question_plan(PLAN_RESPONSE))
    mcp = ExcelReviewMcp()
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=mcp)

    monkeypatch.setattr(drafting, "load_drafting_dependencies", lambda task="gmail-to-excel": deps)
    caplog.set_level(logging.INFO)

    # 1. Recording -> Draft (needs_answers)
    create = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert create.status_code == 202
    draft_id = create.json()["draftId"]
    _assert_no_workflow_leak(create.json())

    draft_resp = client.get(f"/api/v1/drafts/{draft_id}")
    assert draft_resp.status_code == 200
    draft = draft_resp.json()
    assert draft["status"] == "needs_answers"
    assert len(draft["questions"]) == 2
    assert "state" not in draft
    _assert_no_workflow_leak(draft)
    assert len(model.calls) == 1

    # State stores the AI DraftResult as a JSON string
    stored = collection.find_one({"draftId": draft_id})
    assert stored["state"]["provider"] == "ai"
    assert isinstance(stored["state"]["draft"], str)
    parsed_state = json.loads(stored["state"]["draft"])
    assert "workflowDraft" in parsed_state

    # 2. Answer questions -> ready (never calls model again)
    by_slug = {q["id"].split("_", 2)[2]: q for q in draft["questions"]}
    answers_resp = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": draft["revision"],
            "answers": [
                {"questionId": by_slug["query"]["id"], "value": "from:billing@example.test subject:Invoice"},
                {"questionId": by_slug["summary_email"]["id"], "value": "owner@example.com"},
            ],
        },
    )
    assert answers_resp.status_code == 202
    _assert_no_workflow_leak(answers_resp.json())

    ready_resp = client.get(f"/api/v1/drafts/{draft_id}")
    assert ready_resp.status_code == 200
    ready = ready_resp.json()
    assert ready["status"] == "ready"
    assert ready["questions"] == []
    assert len(ready["steps"]) >= 1
    assert "state" not in ready
    _assert_no_workflow_leak(ready)
    assert len(model.calls) == 1

    # 3. Trial -> trial_not_configured, returned to ready (retryable, not failed)
    trial_resp = client.post(
        f"/api/v1/drafts/{draft_id}/trial",
        json={"revision": ready["revision"], "confirmed": True},
    )
    assert trial_resp.status_code == 202
    _assert_no_workflow_leak(trial_resp.json())

    after_trial = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert after_trial["status"] == "ready"
    assert after_trial["error"] == {
        "code": TRIAL_NOT_CONFIGURED_CODE,
        "message": TRIAL_NOT_CONFIGURED_MESSAGE,
    }
    assert after_trial["trialResult"] is None
    _assert_no_workflow_leak(after_trial)

    # Can be tried again later
    retry_resp = client.post(
        f"/api/v1/drafts/{draft_id}/trial",
        json={"revision": after_trial["revision"], "confirmed": True},
    )
    assert retry_resp.status_code == 202
    after_retry = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert after_retry["status"] == "ready"
    assert after_retry["error"]["code"] == TRIAL_NOT_CONFIGURED_CODE

    # No workflow draft content leaked into logs
    _assert_no_workflow_leak(caplog.text)


def test_missing_environment_gives_ai_not_configured(ai_env, monkeypatch):
    pytest.importorskip("teachonce_ai")
    _, _, client = ai_env
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("TEACHONCE_PLAN_MODEL", raising=False)

    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    draft = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert draft["status"] == "failed"
    assert draft["error"]["code"] == "ai_not_configured"
    assert "state" not in draft


def test_missing_package_gives_ai_not_configured(ai_env, monkeypatch):
    _, _, client = ai_env
    real_import = builtins.__import__

    def fail_import(name, *args, **kwargs):
        if name == "teachonce_ai" or name.startswith("teachonce_ai."):
            raise ModuleNotFoundError("No module named 'teachonce_ai'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_import)
    monkeypatch.delitem(sys.modules, "teachonce_ai", raising=False)
    monkeypatch.delitem(sys.modules, "teachonce_ai.drafting", raising=False)

    provider = get_draft_provider()
    with pytest.raises(ProviderNotConfiguredError):
        provider.create_draft({}, draft_id="d_missing")

    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    draft = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert draft["status"] == "failed"
    assert draft["error"]["code"] == "ai_not_configured"


@pytest.mark.parametrize(
    ("ai_code", "expected_code", "expected_message"),
    [
        ("UNKNOWN_TASK", "task_not_supported", "This task is not supported yet."),
        ("PLAN_FAILED", "ai_unavailable", "The AI could not be reached. Please try again."),
        ("INVALID_PACKET", "record_again", "The recording could not be read. Please record again."),
        ("TOTALLY_NEW_ERROR", "provider_error", "Draft processing failed. Please try again."),
    ],
)
def test_drafting_error_mapped_without_model_text(
    ai_env, monkeypatch, caplog, ai_code, expected_code, expected_message
):
    pytest.importorskip("teachonce_ai")
    from teachonce_ai import drafting

    _, _, client = ai_env
    secret_model_text = "SECRET_MODEL_LEAK_workflowDraft_raw_output"

    def fail_create_draft(packet, *, draft_id, dependencies):
        raise drafting.DraftingError(ai_code, secret_model_text)

    monkeypatch.setattr(drafting, "load_drafting_dependencies", lambda task="gmail-to-excel": object())
    monkeypatch.setattr(drafting, "create_draft", fail_create_draft)
    caplog.set_level(logging.INFO)

    resp = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert resp.status_code == 202
    draft = client.get(f"/api/v1/drafts/{resp.json()['draftId']}").json()
    assert draft["status"] == "failed"
    assert draft["error"] == {"code": expected_code, "message": expected_message}
    assert secret_model_text not in json.dumps(draft)
    assert secret_model_text not in caplog.text


def test_map_drafting_error_for_config_code():
    pytest.importorskip("teachonce_ai")
    from teachonce_ai.drafting import DraftingError

    err = ai_provider._map_drafting_error(DraftingError("MODEL_NOT_CONFIGURED", "raw detail"))
    assert isinstance(err, ProviderNotConfiguredError)

    mapped = ai_provider._map_drafting_error(DraftingError("PLAN_FAILED", "raw detail"))
    assert isinstance(mapped, DraftProviderError)
    assert mapped.code == "ai_unavailable"


def test_invalid_answer_restores_needs_answers_and_allows_retry(ai_env, monkeypatch):
    PLAN_RESPONSE, DeterministicExcelModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    collection, _, client = ai_env
    model = DeterministicExcelModel(_two_question_plan(PLAN_RESPONSE))
    mcp = ExcelReviewMcp()
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=mcp)

    monkeypatch.setattr(drafting, "load_drafting_dependencies", lambda task="gmail-to-excel": deps)

    create = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert create.status_code == 202
    draft_id = create.json()["draftId"]

    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["status"] == "needs_answers"
    initial_revision = draft["revision"]
    initial_questions = copy.deepcopy(draft["questions"])
    initial_goal = draft["goal"]
    initial_steps = copy.deepcopy(draft["steps"])
    initial_state = copy.deepcopy(collection.find_one({"draftId": draft_id})["state"])
    by_slug = {q["id"].split("_", 2)[2]: q for q in draft["questions"]}

    # 1. Wrong email address -> returns to needs_answers with invalid_answer error
    bad_resp = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": initial_revision,
            "answers": [
                {"questionId": by_slug["query"]["id"], "value": "from:billing@example.test subject:Invoice"},
                {"questionId": by_slug["summary_email"]["id"], "value": "not-an-email"},
            ],
        },
    )
    assert bad_resp.status_code == 202

    after_bad = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert after_bad["status"] == "needs_answers"
    assert after_bad["revision"] > initial_revision
    assert after_bad["error"]["code"] == "invalid_answer"
    assert after_bad["error"]["message"]
    assert after_bad["questions"] == initial_questions
    assert after_bad["goal"] == initial_goal
    assert after_bad["steps"] == initial_steps
    assert collection.find_one({"draftId": draft_id})["state"] == initial_state
    assert "state" not in after_bad

    # 2. Stale revision is still refused
    stale_resp = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": initial_revision,
            "answers": [
                {"questionId": by_slug["query"]["id"], "value": "from:billing@example.test subject:Invoice"},
                {"questionId": by_slug["summary_email"]["id"], "value": "owner@example.com"},
            ],
        },
    )
    assert stale_resp.status_code == 409

    # 3. Retry with current revision and valid email -> ready, error cleared
    good_resp = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={
            "revision": after_bad["revision"],
            "answers": [
                {"questionId": by_slug["query"]["id"], "value": "from:billing@example.test subject:Invoice"},
                {"questionId": by_slug["summary_email"]["id"], "value": "owner@example.com"},
            ],
        },
    )
    assert good_resp.status_code == 202

    ready = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert ready["status"] == "ready"
    assert ready["error"] is None
    assert ready["questions"] == []
    assert len(model.calls) == 1
