"""Local-owner service authorization; never a TeachOnce account login."""
import hashlib
from ipaddress import ip_address
import logging
import secrets
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Literal
from urllib.parse import urlencode, urlsplit

from authlib.integrations.requests_client import OAuth2Session
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from app.connection_bindings import binding_version, disconnect_binding, save_binding
from app.core.config import settings
from app.google_runtime import provision_google_credential

router = APIRouter(prefix="/api/v1/connections")
GoogleApp = Literal["gmail", "sheets"]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPES = {
    "gmail": "https://www.googleapis.com/auth/gmail.modify",
    "sheets": "https://www.googleapis.com/auth/spreadsheets",
}
COOKIE_PATH = "/api/v1/connections"


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    accountHint: str | None = Field(default=None, max_length=320)


class OAuthAccessFilter(logging.Filter):
    """Uvicorn's ordinary access log must not retain callback codes/state."""
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            values = list(record.args)
            if isinstance(values[2], str) and values[2].startswith(COOKIE_PATH + "/google/callback"):
                values[2] = values[2].split("?", 1)[0]
                record.args = tuple(values)
        return True


def configured() -> bool:
    return bool(settings.google_connections_enabled and settings.google_client_id.strip()
                and settings.google_client_secret.get_secret_value()
                and settings.google_n8n_container_name.strip())


@lru_cache
def states_collection():
    collection = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000).teachonce.google_oauth_states
    collection.create_index("expiresAt", expireAfterSeconds=0)
    return collection


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _cookie(app: str, state: str) -> str:
    # Separate pending flows: an older callback cannot erase a newer flow's cookie.
    return "teachonce_google_" + app + "_" + (_digest(state) if state else "")


def _client(app: str, *, token=None):
    return OAuth2Session(
        settings.google_client_id, settings.google_client_secret.get_secret_value(),
        scope=["openid", "email", SCOPES[app]], redirect_uri=settings.google_callback_url,
        code_challenge_method="S256", token_endpoint_auth_method="client_secret_post", token=token,
    )


def require_local_connection_access(request: Request) -> None:
    """Origin is not authentication: this first implementation is loopback-only."""
    try:
        peer = ip_address(request.client.host) if request.client else None
        host = urlsplit("http://" + request.headers.get("host", ""))
        _ = host.port  # Reject malformed authority/port values, not just the hostname.
        hostname = host.hostname
        local_host = hostname == "localhost" or bool(hostname and ip_address(hostname).is_loopback)
        local_peer = bool(peer and (peer.is_loopback or getattr(peer, "ipv4_mapped", None) and peer.ipv4_mapped.is_loopback))
        forwarded = any(name.lower() == "forwarded" or name.lower().startswith("x-forwarded-") for name in request.headers)
        valid = local_host and local_peer and not host.username and not host.password and not host.path and not host.query and not host.fragment and not forwarded
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(403, {"code": "connections_local_only"})
    origin = request.headers.get("origin")
    if origin is not None and origin != settings.google_dashboard_origin:
        raise HTTPException(403, {"code": "connection_origin_denied"})


def _mutation(request: Request, *, require_configuration: bool = True) -> None:
    # This is a local trusted-owner API, not a hosted multi-user service.
    if request.headers.get("origin") != settings.google_dashboard_origin:
        raise HTTPException(403, {"code": "connection_origin_denied"})
    if require_configuration and not configured():
        raise HTTPException(503, {"code": "connections_unavailable"})


def _result(app: str, result: str, state: str):
    response = RedirectResponse(settings.google_dashboard_origin + "/library?" + urlencode({"connect": app, "result": result}), status_code=303)
    response.headers["cache-control"] = "no-store"
    response.headers["referrer-policy"] = "no-referrer"
    response.delete_cookie(_cookie(app, state), path=COOKIE_PATH, httponly=True, samesite="lax")
    return response


@router.post("/{app}/start")
def start(app: GoogleApp, request: Request, response: Response, body: StartRequest | None = None):
    _mutation(request)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    browser = state + "." + verifier
    hint = body.accountHint.strip() if body and body.accountHint else ""
    if hint and ("@" not in hint or any(c.isspace() or ord(c) < 32 for c in hint)):
        raise HTTPException(422, {"code": "invalid_account_hint"})
    try:
        with _client(app) as client:
            options = {"access_type": "offline", "prompt": "consent select_account"}
            if hint:
                options["login_hint"] = hint
            url, _ = client.create_authorization_url(AUTH_URL, state=state, code_verifier=verifier, **options)
        states_collection().insert_one({
            "_id": _digest(state), "app": app, "browserHash": _digest(browser),
            "version": binding_version(app), "expiresAt": datetime.now(UTC) + timedelta(minutes=10),
        })
    except PyMongoError:
        raise HTTPException(503, {"code": "connection_storage_unavailable"}) from None
    response.set_cookie(_cookie(app, state), browser, max_age=600, httponly=True, samesite="lax", path=COOKIE_PATH)
    response.headers["cache-control"] = "no-store"
    return {"authorizeUrl": url}


def _exchange(app: str, code: str, verifier: str):
    # Fixed Google endpoints, no arbitrary provider URL or redirect-following.
    with _client(app) as client:
        token = client.fetch_token(TOKEN_URL, code=code, code_verifier=verifier, timeout=15, allow_redirects=False)
        granted = set(str(token.get("scope", "")).split())
        if "email" in granted:
            granted.add("https://www.googleapis.com/auth/userinfo.email")
        if not {"openid", "https://www.googleapis.com/auth/userinfo.email", SCOPES[app]} <= granted:
            raise ValueError("Missing required grant")
        if not all(isinstance(token.get(k), str) and token[k] for k in ("access_token", "refresh_token")):
            raise ValueError("Offline grant missing")
        info_response = client.get(USERINFO_URL, timeout=15, allow_redirects=False)
        info_response.raise_for_status()
        info = info_response.json()
        account, subject = info.get("email"), info.get("sub")
        if (info.get("email_verified") is not True or not isinstance(account, str) or "@" not in account
                or len(account) > 320 or any(c.isspace() or ord(c) < 32 for c in account)
                or not isinstance(subject, str) or not 1 <= len(subject) <= 255):
            raise ValueError("Unverified Google identity")
        # Identity comes from Google, never from accountHint or an unverified JWT.
        return dict(token), account, subject


@router.get("/google/callback")
def callback(request: Request):
    if not configured():
        raise HTTPException(503, {"code": "connections_unavailable"})
    state = request.query_params.get("state", "")
    if not state or len(state) > 256:
        raise HTTPException(400, {"code": "invalid_oauth_state"})
    app = "gmail"
    try:
        collection = states_collection()
        pending = collection.find_one({"_id": _digest(state)})
        app = pending.get("app") if pending else None
        browser = request.cookies.get(_cookie(app, state)) if app in SCOPES else None
        if not browser or not browser.startswith(state + ".") or len(browser) > 256:
            raise HTTPException(400, {"code": "invalid_oauth_state"})
        pending = collection.find_one_and_delete({
            "_id": _digest(state), "browserHash": _digest(browser), "expiresAt": {"$gt": datetime.now(UTC)},
        })
        if not pending:
            raise HTTPException(400, {"code": "invalid_oauth_state"})
        error = request.query_params.get("error")
        if error:
            return _result(app, "cancelled" if error == "access_denied" else "failed", state)
        code = request.query_params.get("code", "")
        if not code or len(code) > 4096:
            return _result(app, "failed", state)
        token, account, subject = _exchange(app, code, browser.split(".", 1)[1])
        credential = provision_google_credential(
            app, token, container=settings.google_n8n_container_name,
            client_id=settings.google_client_id, client_secret=settings.google_client_secret.get_secret_value(),
        )
        saved = save_binding(app, expected_version=pending["version"], credential_id=credential,
                             container=settings.google_n8n_container_name, account=account, subject=subject)
        return _result(app, "connected" if saved else "failed", state)
    except HTTPException:
        raise
    except Exception:
        # Provider/CLI exceptions can contain codes or tokens. Never log/rethrow them.
        return _result(app if app in SCOPES else "gmail", "failed", state)


@router.delete("/{app}", status_code=204)
def disconnect(app: GoogleApp, request: Request, response: Response):
    _mutation(request, require_configuration=False)
    try:
        disconnect_binding(app)
    except PyMongoError:
        raise HTTPException(503, {"code": "connection_storage_unavailable"}) from None
    response.headers["cache-control"] = "no-store"
    prefix = _cookie(app, "")
    for name in request.cookies:
        suffix = name.removeprefix(prefix)
        if name.startswith(prefix) and len(suffix) == 64 and all(c in "0123456789abcdef" for c in suffix):
            response.delete_cookie(name, path=COOKIE_PATH, httponly=True, samesite="lax")
