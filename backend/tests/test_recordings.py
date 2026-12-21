import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
url = "/api/v1/recordings"


@pytest.fixture
def store(monkeypatch):
    save = Mock()
    monkeypatch.setattr("app.main.save_recording", save)
    return save


@pytest.fixture
def session():
    return {
        "id": "test1", "version": "1.0", "workflowName": "Check invoices",
        "href": "https://mail.google.com/#private", "startedAt": 1000, "endedAt": 3000,
        "privacy": {"maskAllInputs": True, "maskTextClass": "rr-mask",
                    "blockClass": "rr-block", "ignoreClass": "rr-ignore", "collectFonts": False},
        "phases": [{"id": "first", "at": 999, "title": "Check inbox"}],
        "events": [{"type": 4, "timestamp": 1100, "data": {"href": "https://mail.google.com/"}}],
        "captures": [{"id": "shot", "phaseId": "first", "at": 2000, "thumb": "private-image"}],
    }


def test_extension_upload(session, store, caplog):
    origin = "chrome-extension://" + "a" * 32
    headers = {"Origin": origin, "Access-Control-Request-Method": "POST",
               "Access-Control-Request-Headers": "content-type"}
    assert client.options(url, headers=headers).headers["access-control-allow-origin"] == origin
    assert client.options(url, headers={**headers, "Origin": "https://example.test"}).status_code == 400
    session["captures"][0]["thumb"] += "A" * 4_000_000
    response = client.post(url, json=session, headers={"Origin": origin})
    assert response.status_code == 201
    assert set(response.json()) == {"recordingId"}
    key, raw = store.call_args.args
    assert key == response.json()["recordingId"]
    assert json.loads(raw) == session
    assert "private-image" not in caplog.text


def test_file(session, store):
    raw = json.dumps(session).encode()
    response = client.post(url, files={"file": ("session.json", raw, "application/json")})
    assert response.status_code == 201
    store.assert_called_once_with(response.json()["recordingId"], raw)


@pytest.mark.parametrize("changes", [
    {"version": "2"}, {"endedAt": 1}, {"privacy": {}}, {"events": [False]},
    {"phases": []}, {"events": [{"type": 3, "timestamp": True, "data": {}}]},
])
def test_invalid(session, store, caplog, changes):
    response = client.post(url, json={**session, **changes})
    assert response.status_code == 422
    assert "private-image" not in response.text + caplog.text
    store.assert_not_called()


def test_reject_large_or_broken_input(monkeypatch, store):
    monkeypatch.setattr("app.main.MAX_BYTES", 32)
    assert client.post(url, content=b"!", headers={"content-type": "application/json"}).status_code == 422
    assert client.post(url, json={"data": "a" * 33}).status_code == 413
    store.assert_not_called()
