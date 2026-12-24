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


def _managed(app: ConnectionApp) -> bool:
    return app in ("gmail", "sheets") and getattr(settings, "google_connections_enabled", False)


def credential_id(app: ConnectionApp, mode: Literal["trial", "live"]) -> str:
    prefix = "trial" if mode == "trial" else "live_run"
    # The OAuth UI flag changes enrollment availability, never existing bindings.
    # A store error must propagate instead of reviving a legacy reference.
    if app in ("gmail", "sheets"):
        binding = bindings_collection().find_one({"_id": app})
        if binding is not None:
            container = getattr(settings, f"{prefix}_container_name").strip()
            if binding.get("grantStatus") == "granted" and binding.get("container") == container:
                return binding.get("n8nCredentialId", "")
            return ""
    return getattr(settings, f"{prefix}_{app}_credential_id").strip()


def connection_metadata(app: ConnectionApp) -> dict[str, str]:
    secret = getattr(settings, "google_client_secret", "")
    if hasattr(secret, "get_secret_value"):
        secret = secret.get_secret_value()
    if not (_managed(app) and getattr(settings, "google_client_id", "") and secret
            and getattr(settings, "google_n8n_container_name", "")):
        return {"grantStatus": "unavailable"}
    binding = bindings_collection().find_one({"_id": app})
    if binding is None:
        return {"grantStatus": "not_connected"}
    metadata = {"grantStatus": binding["grantStatus"]}
    if binding.get("account"):
        metadata["account"] = binding["account"]
    return metadata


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
