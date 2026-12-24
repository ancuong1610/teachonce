from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pymongo.errors import DuplicateKeyError

from app import connection_bindings as bindings, runs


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


def test_feature_disabled_never_reads_bindings(configured, monkeypatch):
    config, _ = configured
    config.google_connections_enabled = False
    database = Mock(side_effect=AssertionError("database accessed"))
    monkeypatch.setattr(bindings, "bindings_collection", database)
    assert bindings.credential_id("gmail", "trial") == "legacy-gmail"
    assert bindings.credential_id("gmail", "live") == "legacy-live-gmail"
    assert bindings.connection_metadata("gmail") == {"grantStatus": "unavailable"}
    database.assert_not_called()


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
    assert bindings.connection_metadata("gmail") == {"grantStatus": "unavailable"}


def test_live_disabled_before_resolving_bindings(monkeypatch):
    monkeypatch.setattr(runs.settings, "live_run_enabled", False)
    resolver = Mock(side_effect=AssertionError("credential resolved"))
    monkeypatch.setattr(runs, "credential_id", resolver)
    with pytest.raises(runs.LiveRunNotConfiguredError):
        runs._live_settings()
    resolver.assert_not_called()
