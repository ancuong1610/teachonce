"""Current credential bindings; n8n retains the OAuth secrets."""

from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError

from app.connection_evidence import ConnectionApp
from app.core.config import settings


@lru_cache
def bindings_collection():
    client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    return client.teachonce.google_connections


def _current_binding(app: ConnectionApp) -> dict | None:
    # The OAuth UI flag changes enrollment availability, never existing bindings.
    # A store error must propagate instead of reviving a legacy reference.
    if app in ("gmail", "sheets"):
        return bindings_collection().find_one({"_id": app})
    return None


def _resolve_credential(app: ConnectionApp, mode: Literal["trial", "live"], binding: dict | None) -> str:
    prefix = "trial" if mode == "trial" else "live_run"
    if binding is not None:
        container = getattr(settings, f"{prefix}_container_name").strip()
        if binding.get("grantStatus") == "granted" and binding.get("container") == container:
            return binding.get("n8nCredentialId", "")
        return ""
    return getattr(settings, f"{prefix}_{app}_credential_id").strip()


def credential_id(app: ConnectionApp, mode: Literal["trial", "live"]) -> str:
    return _resolve_credential(app, mode, _current_binding(app))


def _metadata_available(app: ConnectionApp) -> bool:
    secret = getattr(settings, "google_client_secret", "")
    if hasattr(secret, "get_secret_value"):
        secret = secret.get_secret_value()
    return bool(app in ("gmail", "sheets") and getattr(settings, "google_connections_enabled", False)
                and getattr(settings, "google_client_id", "") and secret
                and getattr(settings, "google_n8n_container_name", ""))


def _grant_metadata(app: ConnectionApp, binding: dict | None) -> dict[str, str]:
    if not _metadata_available(app):
        metadata = {"grantStatus": "unavailable"}
    elif binding is None:
        metadata = {"grantStatus": "not_connected"}
    else:
        metadata = {"grantStatus": binding["grantStatus"]}
    if binding is not None and binding.get("account"):
        metadata["account"] = binding["account"]
    return metadata


def connection_metadata(app: ConnectionApp) -> dict[str, str]:
    return _grant_metadata(app, _current_binding(app))


def connection_snapshot(app: ConnectionApp, mode: Literal["trial", "live"]) -> tuple[str, dict[str, str]]:
    """Resolve execution evidence and public metadata from one binding revision."""
    binding = _current_binding(app)
    metadata = _grant_metadata(app, binding)
    return _resolve_credential(app, mode, binding), metadata


def binding_version(app: ConnectionApp) -> int:
    binding = bindings_collection().find_one({"_id": app})
    return binding["version"] if binding is not None else 0


def save_binding(
    app: ConnectionApp, *, expected_version: int, credential_id: str,
    container: str, account: str, subject: str,
) -> bool:
    fields = {
        "grantStatus": "granted",
        "n8nCredentialId": credential_id,
        "container": container,
        "account": account,
        "subject": subject,
        "updatedAt": datetime.now(UTC),
    }
    collection = bindings_collection()
    if expected_version == 0:
        try:
            collection.insert_one({"_id": app, "version": 1, **fields})
        except DuplicateKeyError:
            return False
        return True
    result = collection.update_one(
        {"_id": app, "version": expected_version},
        {"$set": fields, "$inc": {"version": 1}},
    )
    return result.matched_count == 1


def disconnect_binding(app: ConnectionApp) -> None:
    """Leave a tombstone so a pending OAuth callback or legacy env ID cannot restore access."""
    collection = bindings_collection()
    updates = {
        "$set": {"grantStatus": "not_connected", "updatedAt": datetime.now(UTC)},
        "$inc": {"version": 1},
        "$unset": {"n8nCredentialId": "", "container": "", "account": "", "subject": ""},
    }
    try:
        collection.update_one({"_id": app}, updates, upsert=True)
    except DuplicateKeyError:
        collection.update_one({"_id": app}, updates)


def mark_reconnect(app: ConnectionApp, *, credential_id: str, container: str) -> bool:
    """Record expiry only for the exact managed grant used by the failed run."""
    result = bindings_collection().update_one(
        {
            "_id": app,
            "grantStatus": "granted",
            "n8nCredentialId": credential_id,
            "container": container,
        },
        {
            "$set": {"grantStatus": "reconnect", "updatedAt": datetime.now(UTC)},
            "$inc": {"version": 1},
        },
    )
    return result.matched_count == 1
