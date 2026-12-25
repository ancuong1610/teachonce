from copy import deepcopy
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from app import ai_provider, connection_bindings as bindings, runs
from app.connection_evidence import connection_evidence
from app.main import app
from app.trial_runner import PreviewResult, TrialExecutionResult
from test_connection_bindings import configured


@pytest.fixture
def provider_with_grants(configured, monkeypatch):
    _, collection = configured
    for application in ("gmail", "sheets"):
        assert bindings.save_binding(
            application, expected_version=0, credential_id=f"managed-{application}",
            container="n8n1", account=f"{application}@example.net", subject="subject",
        )
    for key, value in {
        "spreadsheet": "sheets", "live_run_enabled": False, "trial_container_name": "n8n1",
        "trial_spreadsheet_id": "test-spreadsheet", "trial_sheet_name": "Test",
        "trial_label_id": "test-label",
    }.items():
        monkeypatch.setattr(ai_provider.settings, key, value)

    drafting = Mock()
    ai_draft = drafting.DraftResult.model_validate_json.return_value
    ai_draft.steps = []
    ai_draft.workflow_draft.steps = []
    monkeypatch.setattr(ai_provider, "_import_drafting", lambda: drafting)
    monkeypatch.setattr(ai_provider, "prepare_trial_workflow", Mock())
    return ai_provider.AiDraftProvider(dependencies=object()), collection


STATE = {"provider": "ai", "draft": "{}"}


def test_preview_expiry_invalidates_current_gmail_evidence(provider_with_grants, monkeypatch):
    provider, _ = provider_with_grants
    evidence = connection_evidence("gmail", "n8n1", "managed-gmail")
    drafts = Mock()
    drafts.find_one.side_effect = lambda query, _: {"_id": "draft"} if query == {
        "verifiedConnections.gmail": evidence,
    } else None
    history = Mock()
    history.find_one.return_value = None
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", lambda: history)
    client = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000))
    assert client.get("/api/v1/connections").json()[0]["status"] == "connected"

    failure = PreviewResult(status="failed", error_category="auth_expired")
    command = Mock(return_value=failure)
    monkeypatch.setattr(ai_provider, "run_preview_workflow", command)
    assert provider.preview_trial(STATE) == failure
    assert command.call_args.kwargs["expected_gmail_credential_id"] == "managed-gmail"
    assert client.get("/api/v1/connections").json()[0] == {
        "app": "gmail", "status": "not_connected", "grantStatus": "reconnect",
        "account": "gmail@example.net",
    }
    assert bindings.connection_metadata("sheets")["grantStatus"] == "granted"


@pytest.mark.parametrize("category,failed_app,reconnect_app", [
    ("auth_expired", "sheets", "sheets"),
    ("auth_expired", "gmail", "gmail"),
    ("auth_expired", None, None),
    ("auth_expired", "other", None),
    ("auth_expired", "excel", None),
    ("other", "gmail", None),
    ("not_found", "sheets", None),
])
def test_trial_marks_only_proven_expired_google_app(provider_with_grants, monkeypatch,
                                                   category, failed_app, reconnect_app):
    provider, collection = provider_with_grants
    before = deepcopy(collection.docs)
    failure = TrialExecutionResult(status="failed", error_category=category, failed_node_type=failed_app)
    monkeypatch.setattr(ai_provider, "run_trial_workflow", Mock(return_value=failure))
    result = provider.run_trial(STATE, confirmation={"confirmed": True})
    assert result.trialResult.status == "failed"
    assert result.verifiedConnections == {}
    for application in ("gmail", "sheets"):
        if application == reconnect_app:
            assert bindings.connection_metadata(application) == {
                "grantStatus": "reconnect", "account": f"{application}@example.net",
            }
            assert bindings.credential_id(application, "trial") == ""
        else:
            assert collection.docs[application] == before[application]


def test_late_trial_failure_cannot_downgrade_replacement(provider_with_grants, monkeypatch):
    provider, collection = provider_with_grants

    def fail_after_replacement(*args, **kwargs):
        assert kwargs["expected_sheets_credential_id"] == "managed-sheets"
        assert bindings.save_binding(
            "sheets", expected_version=1, credential_id="replacement-sheets",
            container="n8n1", account="new@example.net", subject="new-subject",
        )
        return TrialExecutionResult(status="failed", error_category="auth_expired", failed_node_type="sheets")

    monkeypatch.setattr(ai_provider, "run_trial_workflow", fail_after_replacement)
    result = provider.run_trial(STATE, confirmation={"confirmed": True})
    assert result.trialResult.status == "failed"
    assert bindings.credential_id("sheets", "trial") == "replacement-sheets"
    assert collection.docs["sheets"]["version"] == 2
    assert bindings.connection_metadata("sheets") == {"grantStatus": "granted", "account": "new@example.net"}


def test_expiry_storage_failure_preserves_preview_result_and_sanitizes_log(provider_with_grants, monkeypatch, caplog):
    provider, collection = provider_with_grants
    failure = PreviewResult(status="failed", error_category="auth_expired")
    monkeypatch.setattr(ai_provider, "run_preview_workflow", Mock(return_value=failure))
    monkeypatch.setattr(collection, "update_one", Mock(side_effect=PyMongoError("private DB details")))
    assert provider.preview_trial(STATE) == failure
    assert "PyMongoError" in caplog.text
    assert "private DB details" not in caplog.text
    assert "managed-gmail" not in caplog.text


def test_preview_non_auth_failure_preserves_grants(provider_with_grants, monkeypatch):
    provider, collection = provider_with_grants
    before = deepcopy(collection.docs)
    failure = PreviewResult(status="failed", error_category="other")
    monkeypatch.setattr(ai_provider, "run_preview_workflow", Mock(return_value=failure))
    assert provider.preview_trial(STATE) == failure
    assert collection.docs == before
