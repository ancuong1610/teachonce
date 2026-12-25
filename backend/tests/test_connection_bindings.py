from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError, PyMongoError

from app import ai_provider, connection_bindings as bindings, runs
from app.connection_evidence import connection_evidence
from app.draft_provider import TrialNotConfiguredError
from app.main import app


class Collection:
    def __init__(self):
        self.docs = {}

    def find_one(self, query):
        return deepcopy(self.docs.get(query["_id"]))

    def insert_one(self, doc):
        if doc["_id"] in self.docs:
            raise DuplicateKeyError("duplicate")
        self.docs[doc["_id"]] = deepcopy(doc)

    def update_one(self, query, update, upsert=False):
        doc = self.docs.get(query["_id"])
        if doc is None and upsert:
            doc = self.docs.setdefault(query["_id"], {"_id": query["_id"]})
        if doc is None or any(doc.get(key) != value for key, value in query.items()):
            return SimpleNamespace(matched_count=0)
        doc.update(update["$set"])
        doc["version"] = doc.get("version", 0) + update["$inc"]["version"]
        for key in update.get("$unset", {}):
            doc.pop(key, None)
        return SimpleNamespace(matched_count=1)


@pytest.fixture
def configured(monkeypatch):
    config = SimpleNamespace(
        google_connections_enabled=True, google_client_id="client", google_client_secret="secret",
        google_n8n_container_name="n8n1", trial_container_name="n8n1", live_run_container_name="n8n2",
        trial_gmail_credential_id="legacy-gmail", live_run_gmail_credential_id="legacy-live-gmail",
        trial_sheets_credential_id="legacy-sheets", trial_excel_credential_id="legacy-excel",
    )
    collection = Collection()
    monkeypatch.setattr(bindings, "settings", config)
    monkeypatch.setattr(bindings, "bindings_collection", lambda: collection)
    return config, collection


def _save(version, identifier="managed-gmail"):
    return bindings.save_binding(
        "gmail", expected_version=version, credential_id=identifier,
        container="n8n1", account="account@example.net", subject="subject",
    )


def test_feature_disabled_preserves_legacy_fallback_only_for_absent_binding(configured):
    config, _ = configured
    config.google_connections_enabled = False
    assert bindings.credential_id("gmail", "trial") == "legacy-gmail"
    assert bindings.credential_id("gmail", "live") == "legacy-live-gmail"
    assert bindings.connection_metadata("gmail") == {"grantStatus": "unavailable"}
    assert _save(0)
    assert bindings.credential_id("gmail", "trial") == "managed-gmail"
    assert bindings.credential_id("gmail", "live") == ""
    unavailable = {"grantStatus": "unavailable", "account": "account@example.net"}
    assert bindings.connection_metadata("gmail") == unavailable
    assert bindings.connection_snapshot("gmail", "trial") == ("managed-gmail", unavailable)
    bindings.disconnect_binding("gmail")
    assert bindings.credential_id("gmail", "trial") == ""
    assert bindings.credential_id("gmail", "live") == ""


def test_disconnect_binding_remains_authoritative_after_feature_disabled(configured):
    config, _ = configured
    assert _save(0)
    bindings.disconnect_binding("gmail")
    config.google_connections_enabled = False
    assert bindings.credential_id("gmail", "trial") == ""
    assert bindings.credential_id("gmail", "live") == ""
    assert bindings.connection_metadata("gmail") == {"grantStatus": "unavailable"}


@pytest.mark.parametrize("enabled", [False, True])
def test_binding_store_error_fails_closed(configured, monkeypatch, enabled):
    config, _ = configured
    config.google_connections_enabled = enabled
    database = Mock(side_effect=PyMongoError("private database details"))
    monkeypatch.setattr(bindings, "bindings_collection", database)
    with pytest.raises(PyMongoError):
        bindings.credential_id("gmail", "trial")
    with pytest.raises(PyMongoError):
        bindings.credential_id("sheets", "trial")
    assert bindings.credential_id("excel", "trial") == "legacy-excel"
    with pytest.raises(TrialNotConfiguredError, match="Trial settings are unavailable"):
        ai_provider._read_trial_settings()
    monkeypatch.setattr(runs.settings, "live_run_enabled", True)
    with pytest.raises(HTTPException) as error:
        runs.prepare_run()
    assert error.value.status_code == 503
    assert error.value.detail == runs.STORAGE_ERROR


def test_grant_resolves_only_in_matching_container_and_cas_replaces(configured):
    _, collection = configured
    assert bindings.credential_id("gmail", "trial") == "legacy-gmail"
    assert bindings.connection_metadata("gmail") == {"grantStatus": "not_connected"}
    assert bindings.binding_version("gmail") == 0
    assert _save(0)
    assert not _save(0)
    assert bindings.binding_version("gmail") == 1
    assert bindings.credential_id("gmail", "trial") == "managed-gmail"
    assert bindings.credential_id("gmail", "live") == ""
    assert bindings.credential_id("excel", "trial") == "legacy-excel"
    assert bindings.credential_id("sheets", "trial") == "legacy-sheets"
    assert bindings.connection_metadata("gmail") == {"grantStatus": "granted", "account": "account@example.net"}
    assert bindings.connection_metadata("excel") == {"grantStatus": "unavailable"}
    assert _save(1, "replacement")
    assert not _save(1)
    assert bindings.credential_id("gmail", "trial") == "replacement"
    assert set(collection.docs["gmail"]) == {
        "_id", "version", "grantStatus", "n8nCredentialId", "container", "account", "subject", "updatedAt",
    }


def test_disconnect_tombstone_prevents_legacy_fallback_and_stale_callbacks(configured):
    _, collection = configured
    bindings.disconnect_binding("gmail")
    assert bindings.binding_version("gmail") == 1
    assert not _save(0)
    assert _save(1)
    bindings.disconnect_binding("gmail")
    assert bindings.binding_version("gmail") == 3
    assert not _save(2)
    assert bindings.credential_id("gmail", "trial") == ""
    assert bindings.credential_id("gmail", "live") == ""
    assert bindings.connection_metadata("gmail") == {"grantStatus": "not_connected"}
    assert set(collection.docs["gmail"]) == {"_id", "version", "updatedAt", "grantStatus"}


def test_unconfigured_and_reconnect_metadata(configured):
    config, collection = configured
    assert _save(0)
    collection.docs["gmail"]["grantStatus"] = "reconnect"
    assert bindings.credential_id("gmail", "trial") == ""
    assert bindings.connection_metadata("gmail") == {"grantStatus": "reconnect", "account": "account@example.net"}
    config.google_n8n_container_name = ""
    unavailable = {"grantStatus": "unavailable", "account": "account@example.net"}
    assert bindings.connection_metadata("gmail") == unavailable
    assert bindings.connection_snapshot("gmail", "trial") == ("", unavailable)


@pytest.mark.parametrize("missing_setting", ["google_client_id", "google_client_secret"])
def test_missing_oauth_config_keeps_saved_account(configured, missing_setting):
    config, _ = configured
    assert _save(0)
    setattr(config, missing_setting, "")
    unavailable = {"grantStatus": "unavailable", "account": "account@example.net"}
    assert bindings.connection_metadata("gmail") == unavailable
    assert bindings.connection_snapshot("gmail", "trial") == ("managed-gmail", unavailable)


def test_reconnect_matches_current_grant_and_invalidates_pending_callbacks(configured):
    _, collection = configured
    assert _save(0)
    assert _save(1, "replacement")
    before = deepcopy(collection.docs["gmail"])
    assert not bindings.mark_reconnect("gmail", credential_id="managed-gmail", container="n8n1")
    assert not bindings.mark_reconnect("gmail", credential_id="replacement", container="n8n2")
    assert collection.docs["gmail"] == before
    assert bindings.mark_reconnect("gmail", credential_id="replacement", container="n8n1")
    assert collection.docs["gmail"]["n8nCredentialId"] == "replacement"
    assert collection.docs["gmail"]["account"] == "account@example.net"
    assert bindings.binding_version("gmail") == 3
    assert collection.docs["gmail"]["updatedAt"] >= before["updatedAt"]
    assert not _save(2, "pending-callback")
    assert not bindings.mark_reconnect("gmail", credential_id="replacement", container="n8n1")
    assert bindings.binding_version("gmail") == 3
    bindings.disconnect_binding("gmail")
    tombstone = deepcopy(collection.docs["gmail"])
    assert not bindings.mark_reconnect("gmail", credential_id="replacement", container="n8n1")
    assert collection.docs["gmail"] == tombstone
    assert not bindings.mark_reconnect("sheets", credential_id="legacy-sheets", container="n8n1")
    assert "sheets" not in collection.docs


def test_live_disabled_before_resolving_bindings(monkeypatch):
    monkeypatch.setattr(runs.settings, "live_run_enabled", False)
    resolver = Mock(side_effect=AssertionError("credential resolved"))
    monkeypatch.setattr(runs, "credential_id", resolver)
    with pytest.raises(runs.LiveRunNotConfiguredError):
        runs._live_settings()
    resolver.assert_not_called()


def test_connections_evidence_and_metadata_use_same_binding_revision(configured, monkeypatch):
    _, collection = configured
    reads = {"gmail": 0, "sheets": 0}

    def changing_binding(query):
        key = query["_id"]
        reads[key] += 1
        revision = reads[key]
        return {
            "grantStatus": "granted", "container": "n8n1",
            "n8nCredentialId": f"{key}-{revision}", "account": f"{key}-{revision}@example.net",
        }

    monkeypatch.setattr(collection, "find_one", changing_binding)
    monkeypatch.setattr(runs.settings, "spreadsheet", "sheets")
    monkeypatch.setattr(runs.settings, "live_run_enabled", False)
    monkeypatch.setattr(runs.settings, "trial_container_name", "n8n1")
    evidence = {f"verifiedConnections.{key}": connection_evidence(key, "n8n1", f"{key}-1") for key in reads}
    drafts = Mock()
    drafts.find_one.side_effect = lambda query, _: {"_id": "draft"} if all(
        evidence.get(key) == value for key, value in query.items()
    ) else None
    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts)
    monkeypatch.setattr(runs, "runs_collection", Mock(side_effect=AssertionError("unexpected run history lookup")))

    response = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)).get("/api/v1/connections")
    assert response.status_code == 200
    assert response.json() == [
        {"app": key, "status": "connected", "grantStatus": "granted", "account": f"{key}-1@example.net"}
        for key in reads
    ]
    assert reads == {"gmail": 1, "sheets": 1}
