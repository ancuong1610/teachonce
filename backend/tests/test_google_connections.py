from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import logging
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
import requests

from app import google_connections as g
from app.core.config import Settings, settings
from app.main import app

ORIGIN = "http://localhost:5173"


class States:
    def __init__(self):
        self.docs = {}

    def insert_one(self, doc):
        self.docs[doc["_id"]] = deepcopy(doc)

    def find_one(self, query):
        return deepcopy(self.docs.get(query["_id"]))

    def find_one_and_delete(self, query):
        doc = self.docs.get(query["_id"])
        if not doc or doc["browserHash"] != query["browserHash"] or doc["expiresAt"] <= query["expiresAt"]["$gt"]:
            return None
        return self.docs.pop(query["_id"])


@pytest.fixture
def env(monkeypatch):
    for name, value in {
        "google_connections_enabled": True, "google_client_id": "synthetic-client",
        "google_client_secret": SecretStr("synthetic-secret"), "google_n8n_container_name": "synthetic-n8n",
    }.items():
        monkeypatch.setattr(settings, name, value)
    states, provision, save, disconnect = States(), Mock(return_value="unique-new-credential"), Mock(return_value=True), Mock()
    monkeypatch.setattr(g, "states_collection", lambda: states)
    monkeypatch.setattr(g, "binding_version", lambda _: 7)
    monkeypatch.setattr(g, "provision_google_credential", provision)
    monkeypatch.setattr(g, "save_binding", save)
    monkeypatch.setattr(g, "disconnect_binding", disconnect)
    monkeypatch.setattr(g, "_exchange", lambda *a: ({"access_token": "SENSITIVE-ACCESS", "refresh_token": "SENSITIVE-REFRESH"}, "actual@example.test", "stable-subject"))
    return TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)), states, provision, save, disconnect


def begin(client, app="gmail", **kwargs):
    response = client.post(f"/api/v1/connections/{app}/start", headers={"origin": ORIGIN}, **kwargs)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    query = parse_qs(urlsplit(response.json()["authorizeUrl"]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [settings.google_callback_url]
    assert "HttpOnly" in response.headers["set-cookie"] and "SameSite=lax" in response.headers["set-cookie"]
    return query


def finish(client, state, **kwargs):
    return client.get("/api/v1/connections/google/callback", params={"state": state, **kwargs}, follow_redirects=False)


def test_cookie_bound_pkce_callback_saves_only_identity_and_reference(env):
    client, states, provision, save, _ = env
    query = begin(client, json={"accountHint": "hint@example.test"})
    assert query["login_hint"] == ["hint@example.test"]
    assert "hint@example.test" not in str(states.docs)
    response = finish(client, query["state"][0], code="PRIVATE-CODE")
    assert response.status_code == 303
    assert response.headers["location"] == ORIGIN + "/library?connect=gmail&result=connected"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "SENSITIVE" not in str(save.call_args)
    assert save.call_args.kwargs["account"] == "actual@example.test"
    assert save.call_args.kwargs["expected_version"] == 7
    provision.assert_called_once()
    assert not states.docs
    assert finish(client, query["state"][0], code="replay").status_code == 400


@pytest.mark.parametrize("cause", ["missing cookie", "expired", "different state"])
def test_invalid_callback_never_exchanges_or_provisions(env, monkeypatch, cause):
    client, states, provision, _, _ = env
    query = begin(client)
    exchange = Mock(side_effect=AssertionError("must not exchange"))
    monkeypatch.setattr(g, "_exchange", exchange)
    state = query["state"][0]
    if cause == "missing cookie":
        client.cookies.clear()
    elif cause == "expired":
        next(iter(states.docs.values()))["expiresAt"] = datetime.now(UTC) - timedelta(seconds=1)
    else:
        state = "wrong-state"
    assert finish(client, state, code="PRIVATE-CODE").status_code == 400
    exchange.assert_not_called()
    provision.assert_not_called()


def test_cancel_is_one_use_and_has_no_token_or_code_in_redirect(env):
    client, _, provision, save, _ = env
    state = begin(client, app="sheets")["state"][0]
    result = finish(client, state, error="access_denied", error_description="PRIVATE-CONTENT")
    assert result.headers["location"] == ORIGIN + "/library?connect=sheets&result=cancelled"
    provision.assert_not_called()
    save.assert_not_called()
    assert finish(client, state, code="replay").status_code == 400


def test_an_older_cancel_does_not_delete_a_new_pending_flow_cookie(env):
    client, _, provision, _, _ = env
    old = begin(client)["state"][0]
    new = begin(client)["state"][0]
    assert finish(client, old, error="access_denied").headers["location"].endswith("result=cancelled")
    assert g._cookie("gmail", new) in client.cookies
    assert finish(client, new, code="new-code").headers["location"].endswith("result=connected")
    provision.assert_called_once()


@pytest.mark.parametrize("stage", ["exchange", "provision", "save-race"])
def test_failure_never_exposes_provider_secrets_or_claims_connected(env, monkeypatch, caplog, stage):
    client, _, provision, save, _ = env
    caplog.set_level(logging.ERROR)
    if stage == "exchange":
        monkeypatch.setattr(g, "_exchange", Mock(side_effect=RuntimeError("SECRET-TOKEN")))
    elif stage == "provision":
        provision.side_effect = RuntimeError("SECRET-TOKEN")
    else:
        save.return_value = False
    state = begin(client)["state"][0]
    response = finish(client, state, code="PRIVATE-CODE")
    assert response.headers["location"].endswith("result=failed")
    assert "SECRET-TOKEN" not in response.text + str(response.headers) + caplog.text


def test_mutations_require_exact_origin_and_feature_configuration(env, monkeypatch):
    client, _, provision, _, disconnect = env
    for method, path in [(client.post, "/gmail/start"), (client.delete, "/gmail")]:
        for origin in [None, "https://evil.example"]:
            assert method("/api/v1/connections" + path, headers={"origin": origin} if origin else {}).status_code == 403
    monkeypatch.setattr(settings, "google_connections_enabled", False)
    assert client.post("/api/v1/connections/gmail/start", headers={"origin": ORIGIN}).status_code == 503
    disconnect.assert_not_called()
    provision.assert_not_called()
    assert client.get("/api/v1/connections/gmail/start").status_code == 405


def test_disconnect_and_cors_contract(env):
    client, _, _, _, disconnect = env
    preflight = client.options("/api/v1/connections/gmail", headers={"origin": ORIGIN, "access-control-request-method": "DELETE"})
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-credentials"] == "true"
    response = client.delete("/api/v1/connections/gmail", headers={"origin": ORIGIN})
    assert response.status_code == 204 and response.content == b""
    disconnect.assert_called_once_with("gmail")


@pytest.mark.parametrize("peer,host,extra", [
    ("192.0.2.10", "localhost:8000", {}),
    ("172.18.0.1", "localhost:8000", {}),
    ("127.0.0.1", "192.0.2.10:8000", {}),
    ("127.0.0.1", "attacker.example", {}),
    ("127.0.0.1", "localhost:8000", {"x-forwarded-for": "127.0.0.1"}),
])
def test_nonlocal_or_forwarded_requests_cannot_read_or_change_connections(env, peer, host, extra):
    _, states, provision, save, disconnect = env
    client = TestClient(app, base_url="http://localhost:8000", client=(peer, 50000))
    headers = {"origin": ORIGIN, "host": host, **extra}
    for method, path in [(client.get, ""), (client.post, "/gmail/start"), (client.delete, "/gmail"), (client.get, "/google/callback?state=guess")]:
        assert method("/api/v1/connections" + path, headers=headers).status_code == 403
    assert not states.docs
    provision.assert_not_called()
    save.assert_not_called()
    disconnect.assert_not_called()


def test_dashboard_can_read_local_guard_error_without_trusting_gateway(env):
    client = TestClient(app, base_url="http://localhost:8000", client=("172.18.0.1", 50000))
    response = client.get("/api/v1/connections", headers={"origin": ORIGIN})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "connections_local_only"
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"


def test_extension_origin_cannot_read_account_metadata(env):
    client, _, _, _, _ = env
    response = client.get("/api/v1/connections", headers={"origin": "chrome-extension://" + "a" * 32})
    assert response.status_code == 403


def test_disconnect_stays_available_when_enrollment_is_disabled(env, monkeypatch):
    client, _, _, _, disconnect = env
    monkeypatch.setattr(settings, "google_connections_enabled", False)
    monkeypatch.setattr(settings, "google_client_secret", SecretStr(""))
    assert client.delete("/api/v1/connections/gmail", headers={"origin": "https://evil.example"}).status_code == 403
    disconnect.assert_not_called()
    response = client.delete("/api/v1/connections/gmail", headers={"origin": ORIGIN})
    assert response.status_code == 204
    disconnect.assert_called_once_with("gmail")


@pytest.mark.parametrize("enabled", [False, True])
def test_wildcard_dashboard_cors_is_rejected_even_when_oauth_is_off(enabled):
    with pytest.raises(ValueError):
        Settings(_env_file=None, TEACHONCE_GOOGLE_CONNECTIONS_ENABLED=enabled, TEACHONCE_GOOGLE_DASHBOARD_ORIGIN="*")


@pytest.mark.parametrize("invalid", ["scope", "refresh", "identity"])
def test_exchange_rejects_partial_grants_or_unverified_identity(monkeypatch, invalid):
    token = {"access_token": "fake", "refresh_token": "fake-refresh", "scope": "openid email " + g.SCOPES["gmail"]}
    info = {"email": "demo@example.test", "email_verified": True, "sub": "stable-subject"}
    if invalid == "scope":
        token["scope"] = "openid email"
    if invalid == "refresh":
        token.pop("refresh_token")
    if invalid == "identity":
        info["email_verified"] = False
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.fetch_token.return_value = token
    client.get.return_value.json.return_value = info
    monkeypatch.setattr(g, "_client", lambda _: client)
    with pytest.raises(ValueError):
        g._exchange("gmail", "private-code", "verifier")


def test_access_log_filter_and_default_off():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 1, '%s %s %s %s %s', ("client", "GET", "/api/v1/connections/google/callback?code=PRIVATE&state=SECRET", "1.1", 303), None)
    g.OAuthAccessFilter().filter(record)
    assert "PRIVATE" not in record.getMessage() and "SECRET" not in record.getMessage()
    config = Settings(_env_file=None)
    assert config.google_connections_enabled is False and config.live_run_enabled is False


def test_real_authlib_exchange_uses_pkce_and_verified_userinfo_without_network(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "demo-client")
    monkeypatch.setattr(settings, "google_client_secret", SecretStr("demo-secret"))
    seen = []

    def send(self, request, **kwargs):
        seen.append(request)
        response = requests.Response()
        response.status_code, response.url, response.request = 200, request.url, request
        if request.url == g.TOKEN_URL:
            form = parse_qs(request.body)
            assert form["code_verifier"] == ["v" * 64]
            assert form["client_secret"] == ["demo-secret"]
            assert form["redirect_uri"] == [settings.google_callback_url]
            payload = {"access_token": "invented-access", "refresh_token": "invented-refresh",
                       "token_type": "Bearer", "expires_in": 3600,
                       "scope": "openid https://www.googleapis.com/auth/userinfo.email " + g.SCOPES["gmail"]}
        else:
            assert request.url == g.USERINFO_URL
            assert request.headers["Authorization"] == "Bearer invented-access"
            payload = {"email": "real-response@example.test", "email_verified": True, "sub": "google-subject"}
        response._content = json.dumps(payload).encode()
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    token, account, subject = g._exchange("gmail", "invented-code", "v" * 64)
    assert token["refresh_token"] == "invented-refresh"
    assert account == "real-response@example.test" and subject == "google-subject"
    assert len(seen) == 2
