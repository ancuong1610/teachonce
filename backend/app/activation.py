"""Local owner consent for the exact live Sheets workflow and managed grants."""

import hashlib
import json
import secrets
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app.connection_bindings import bindings_collection
from app.core.config import settings
from app.drafts import StrictRequest
from app.google_connections import require_local_connection_access

ACTIVATION_DRIFT = {
    "code": "activation_drift",
    "message": "Your account or sheet changed since you turned this on. Check them and turn it on again.",
}
ACTIVATION_REQUIRED = {"code": "activation_required", "message": "Review the accounts and sheet and turn on this workflow first."}
ACTIVATION_EXPIRED = {"code": "activation_expired", "message": "This confirmation expired. Open it again to review the current accounts and sheet."}
NOT_APPLICABLE = {"code": "activation_not_applicable", "message": "This workflow does not use Google Sheets."}
SNAPSHOT_LIFETIME_MS = 10 * 60 * 1000
router = APIRouter(prefix="/api/v1")


class ActivateRequest(StrictRequest):
    revision: int = Field(ge=1, le=2**63 - 1)
    snapshotToken: str = Field(min_length=1, max_length=128)
    confirmed: Literal[True]


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _drift() -> HTTPException:
    return HTTPException(409, ACTIVATION_DRIFT)


def _context(draft: dict):
    """Capture setup and account display together from each managed grant."""
    from app import runs

    def unavailable():
        if draft.get("activation") or draft.get("activationSnapshot"):
            raise _drift()
        raise HTTPException(503, runs.SETUP_ERROR_DETAIL)

    if settings.spreadsheet != "sheets":
        raise HTTPException(409, NOT_APPLICABLE)
    container = settings.live_run_container_name.strip()
    spreadsheet_id = settings.live_run_spreadsheet_id.strip()
    sheet_name = settings.live_run_sheet_name.strip()
    label_id = settings.live_run_label_id.strip()
    if not all((container, spreadsheet_id, sheet_name, label_id)):
        unavailable()
    try:
        runs.validate_container_name(container)
    except runs.TrialSafetyError:
        unavailable()

    accounts, grants = [], {}
    collection = bindings_collection()
    for app in ("gmail", "sheets"):
        binding = collection.find_one({"_id": app})
        if binding is None:
            # A real run requires a verified Gmail identity from Apps; manual Sheets fallback remains permitted.
            reference = "" if app == "gmail" else getattr(settings, f"live_run_{app}_credential_id").strip()
            account = None
            grant = {"n8nCredentialId": reference, "version": 0}
        else:
            reference = binding.get("n8nCredentialId")
            account = binding.get("account")
            if (binding.get("grantStatus") != "granted" or binding.get("container") != container
                    or not account or not binding.get("subject") or not isinstance(binding.get("version"), int)):
                reference = None
            grant = {"n8nCredentialId": reference, "version": binding.get("version"),
                     "subject": binding.get("subject")}
        if not reference:
            raise HTTPException(409, {"code": "connection_needed", "app": app,
                                      "message": f"Connect {app} before turning on this workflow."})
        grants[app] = grant
        accounts.append({"app": app, "account": account})
    setup = runs.LiveRunSettings(
        container=container,
        gmail_credential_id=grants["gmail"]["n8nCredentialId"],
        label_id=label_id,
        timeout_seconds=settings.live_run_timeout_seconds,
        spreadsheet="sheets",
        sheets_credential_id=grants["sheets"]["n8nCredentialId"],
        spreadsheet_id=spreadsheet_id,
        sheet_name=sheet_name,
    )
    fingerprint = _digest(json.dumps({
        "draftId": draft["draftId"], "revision": draft["revision"], "state": draft["state"],
        "container": container, "spreadsheetId": spreadsheet_id, "sheetName": sheet_name,
        "labelId": label_id, "grants": grants,
    }, sort_keys=True, separators=(",", ":")))
    summary = {
        "accounts": accounts,
        "target": {
            "app": "sheets", "spreadsheetId": spreadsheet_id, "sheetName": sheet_name,
            "title": None,
            "url": f"https://docs.google.com/spreadsheets/d/{quote(spreadsheet_id, safe='')}/edit",
        },

    }
    return setup, fingerprint, summary


def _effects(draft: dict) -> dict:
    from app import runs

    try:
        restored = runs.restore_ai_draft(runs._import_drafting(), draft["state"])
    except (runs.DraftProviderError, runs.ProviderNotConfiguredError):
        raise HTTPException(409, {"code": runs.OUTDATED_CODE, "message": "Record the workflow again."}) from None
    capabilities = {step.capability for step in restored.workflow_draft.steps}
    supported = {
        "gmail.search_messages": "read", "google_sheets.append_rows": "append",
        "gmail.mark_processed": "label", "gmail.send_message": "send",
    }
    if not capabilities <= set(supported) | {"workflow.manual_start", "n8n.map_fields"}:
        raise HTTPException(409, NOT_APPLICABLE)
    effects = [effect for capability, effect in supported.items() if capability in capabilities]
    recipient = runs.extract_confirmed_send_to(restored)
    if "send" in effects and not recipient:
        raise HTTPException(409, {"code": runs.OUTDATED_CODE, "message": "Confirm the summary email recipient again."})
    return {"effects": effects, "recipient": recipient, "labelName": None}


def ledger_account(setup) -> str | None:
    """The verified Google account behind the run's Gmail credential, if there is one.

    A manually configured credential has no verified identity, and its id can
    rotate, so it cannot key the record of written emails.
    """
    binding = bindings_collection().find_one({"_id": "gmail"})
    if not binding or binding.get("n8nCredentialId") != setup.gmail_credential_id:
        return None
    subject = binding.get("subject")
    return f"google:{subject}" if subject else None


def ensure_activation(draft: dict, *, expected_fingerprint: str | None = None):
    """Return the setup only if current consent covers all captured references."""
    setup, fingerprint, _ = _context(draft)
    if not draft.get("activation") and expected_fingerprint is None:
        raise HTTPException(409, ACTIVATION_REQUIRED)
    if draft.get("activation") != {"fingerprint": fingerprint} or (
        expected_fingerprint is not None and expected_fingerprint != fingerprint
    ):
        raise _drift()
    return setup, fingerprint


def _approved(draft_id: str, revision: int):
    from app import runs

    runs._validate_id(draft_id, "draft")
    collection = runs.drafts_collection()
    draft = runs._get_draft_or_404(collection, draft_id)
    runs._require_approved(draft, revision)
    reason = runs._outdated_reason(draft["state"])
    if reason:
        raise HTTPException(409, {"code": runs.OUTDATED_CODE, "message": reason})
    return collection, draft


def _current_query(draft: dict) -> dict:
    return {key: draft[key] for key in ("draftId", "revision", "status", "state")}


def _public(draft_id: str, revision: int, activated: bool) -> dict:
    return {"draftId": draft_id, "revision": revision, "activated": activated,
            "liveEnabled": settings.live_run_enabled}


@router.get("/drafts/{draft_id}/activation")
def get_activation(draft_id: str, request: Request, response: Response,
                   revision: Annotated[int, Query(ge=1, le=2**63 - 1)]):
    from app import runs

    require_local_connection_access(request)
    response.headers["cache-control"] = "no-store"
    try:
        collection, draft = _approved(draft_id, revision)
        _, fingerprint, summary = _context(draft)
        summary.update(_effects(draft))
        token = secrets.token_urlsafe(32)
        expires_at = runs._now_ms() + SNAPSHOT_LIFETIME_MS
        snapshot = {"tokenHash": _digest(token), "fingerprint": fingerprint, "expiresAt": expires_at}
        updated = collection.find_one_and_update(
            _current_query(draft), {"$set": {"activationSnapshot": snapshot}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            raise _drift()
        current = collection.find_one({**_current_query(updated), "activationSnapshot": snapshot})
        if current is None:
            raise _drift()
        _, current_fingerprint, _ = _context(current)
        if current_fingerprint != fingerprint:
            raise _drift()
        return {
            **_public(draft_id, revision, current.get("activation") == {"fingerprint": fingerprint}),
            "snapshotToken": token,
            "expiresAt": datetime.fromtimestamp(expires_at / 1000, UTC).isoformat(),
            "summary": summary,
        }
    except PyMongoError:
        raise HTTPException(503, runs.STORAGE_ERROR) from None


@router.post("/drafts/{draft_id}/activate")
def activate(draft_id: str, body: ActivateRequest, request: Request, response: Response):
    from app import runs

    require_local_connection_access(request)
    if request.headers.get("origin") != settings.google_dashboard_origin:
        raise HTTPException(403, {"code": "connection_origin_denied"})
    response.headers["cache-control"] = "no-store"
    try:
        collection, draft = _approved(draft_id, body.revision)
        snapshot = draft.get("activationSnapshot") or {}
        if snapshot.get("tokenHash") != _digest(body.snapshotToken):
            raise HTTPException(409, ACTIVATION_EXPIRED)
        if snapshot.get("expiresAt", 0) <= runs._now_ms():
            raise HTTPException(409, ACTIVATION_EXPIRED)
        _, fingerprint, _ = _context(draft)
        _effects(draft)
        if snapshot.get("fingerprint") != fingerprint:
            raise _drift()
        updated = collection.find_one_and_update(
            {**_current_query(draft), "activationSnapshot": snapshot,
             "activationSnapshot.expiresAt": {"$gt": runs._now_ms()}},
            {"$set": {"activation": {"fingerprint": fingerprint}, "activationSnapshot": None}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            raise _drift()
        # Cross-collection grant changes cannot share the draft CAS. Recheck and
        # refuse if they happened while consent was being saved. Future runs also recheck.
        current = collection.find_one(_current_query(updated))
        if current is None:
            raise _drift()
        ensure_activation(current, expected_fingerprint=fingerprint)
        return _public(draft_id, body.revision, True)
    except PyMongoError:
        raise HTTPException(503, runs.STORAGE_ERROR) from None
