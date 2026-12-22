import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
url = "/api/v1/recordings"


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_dashboard_cors(method):
    headers = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": method}
    response = client.options(url, headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == headers["Origin"]


@pytest.mark.parametrize("origin", ["http://localhost:5174", "http://127.0.0.1:5173", "https://localhost:5173"])
def test_reject_other_dashboard_origins(origin):
    response = client.options(url, headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_reject_other_cors_methods():
    response = client.options(url, headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "DELETE"})
    assert response.status_code == 400
    assert client.put(url).status_code == 405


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


@pytest.mark.parametrize("flag, value", [
    ("maskAllInputs", 1), ("maskAllInputs", False),
    ("collectFonts", 0), ("collectFonts", True),
])
def test_strict_privacy_flags(session, store, flag, value):
    session["privacy"][flag] = value
    assert client.post(url, json=session).status_code == 422
    store.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"approved": False}, {"approved": 1}, {"allowedForAI": 1},
    {"reviewedAt": True}, {"taskDescription": "x" * 1001},
])
def test_reject_invalid_or_denied_review(session, store, changes):
    review = {"approved": True, "allowedForAI": False, "reviewedAt": 3200, **changes}
    assert client.post(url, json={**session, "review": review}).status_code == 422
    store.assert_not_called()


@pytest.mark.parametrize("review", [None, {}, {"approved": True}])
def test_reject_incomplete_review(session, store, review):
    assert client.post(url, json={**session, "review": review}).status_code == 422
    store.assert_not_called()


def test_storage_permission_is_separate_from_ai(session, store):
    session["review"] = {"approved": True, "allowedForAI": False, "reviewedAt": 3200}
    assert client.post(url, json=session).status_code == 201
    store.assert_called_once()


def test_malformed_multipart(store, caplog):
    response = client.post(
        url, content=b"private-image", headers={"Content-Type": "multipart/form-data; boundary=ab"}
    )
    assert response.status_code == 400
    assert "private-image" not in response.text + caplog.text
    assert "Expected boundary character" not in caplog.text
    store.assert_not_called()


def test_reject_large_or_broken_input(monkeypatch, store):
    monkeypatch.setattr("app.main.MAX_BYTES", 32)
    assert client.post(url, content=b"!", headers={"content-type": "application/json"}).status_code == 422
    assert client.post(url, json={"data": "a" * 33}).status_code == 413
    store.assert_not_called()

def test_packet_from_stored_session(session, monkeypatch, caplog):
    from teachonce_ai.backend_packet import adapt_backend_packet

    session["review"] = {"approved": True, "allowedForAI": True, "reviewedAt": 3200}
    session["phases"].append({"id": "second", "at": 2000, "title": "Fill row"})
    session["events"] += [
        {"type": 2, "timestamp": 1101, "data": {"node": {"childNodes": [
            {"id": 8, "tagName": "input", "attributes": {"value": "private-value"}},
            {"id": 9, "tagName": "button", "attributes": {"type": "submit"}},
        ]}}},
        {"type": 3, "timestamp": 1200, "data": {"source": 1}},
        {"type": 3, "timestamp": 1300, "data": {"source": 3}},
        {"type": 3, "timestamp": 1400, "data": {"source": 2, "type": 2, "id": 8}},
        {"type": 3, "timestamp": 2100, "data": {"source": 5, "id": 8, "text": "private-text"}},
        {"type": 3, "timestamp": 2000, "data": {"source": 5, "id": 8, "text": "private"}},
        {"type": 3, "timestamp": 2200, "data": {"source": 2, "type": 2, "id": 9}},
    ]
    db = Mock()
    db.get.return_value.read.return_value = json.dumps(session).encode()
    monkeypatch.setattr("app.main.recordings", lambda: db)
    key = "a" * 32
    response = client.get(f"{url}/{key}/packet")
    assert response.status_code == 200
    db.get.assert_called_once_with(key)
    assert "private" not in response.text + caplog.text
    data = response.json()
    assert data["privacy"] == dict(reviewedByUser=True, credentialsIncluded=False, allowedForAI=True)
    packet = adapt_backend_packet(data)
    assert [a.kind for a in packet.actions] == ["navigate", "click", "type", "submit"]
    assert [a.sequence for a in packet.actions] == [1, 2, 1, 2]
    assert [a["sourceEventIndex"] for a in data["actions"]] == [0, 4, 6, 7]
    assert packet.actions[0].application.name == "mail.google.com"
    assert packet.actions[2].phase_id == "second"
    assert not packet.captures


def test_packet_filters_secrets_and_urls(session):
    from app.packet import build_packet
    from app.recordings import RecordedSession
    from teachonce_ai.backend_packet import adapt_backend_packet

    session["review"] = {"approved": True, "allowedForAI": True, "reviewedAt": 3200}
    session["workflowName"] = "Example password=private"
    session["phases"][0]["title"] = "Bearer private-example"
    session["events"][0]["data"]["href"] = "https://private@example.test/path?token=private"
    data = build_packet(RecordedSession.model_validate(session), "a" * 32)
    assert "private" not in json.dumps(data)
    adapt_backend_packet(data)


def test_phase_cut_keeps_repeated_input(session):
    from app.packet import build_packet
    from app.recordings import RecordedSession
    from teachonce_ai.backend_packet import adapt_backend_packet

    session["review"] = {"approved": True, "allowedForAI": True, "reviewedAt": 3200}
    session["phases"].append({"id": "next", "at": 2000, "title": "Another search"})
    session["events"] = [
        {"type": 3, "timestamp": ms, "data": {"source": 5, "id": 8}}
        for ms in (1500, 2000)
    ]
    packet = adapt_backend_packet(build_packet(RecordedSession.model_validate(session), "a" * 32))
    assert [a.phase_id for a in packet.actions] == ["first", "next"]


def test_corrupted_stored_recording_hides_content(monkeypatch, caplog):
    import logging

    sentinel = "SECRET_STORED_PAYLOAD_98765"
    db = Mock()
    db.get.return_value.read.return_value = f'{{"broken": "{sentinel}"'.encode()
    monkeypatch.setattr("app.main.recordings", lambda: db)
    key = "a" * 32
    with caplog.at_level(logging.DEBUG):
        response = client.get(f"{url}/{key}/packet")
    assert response.status_code == 500
    assert response.json() == {"detail": "Stored recording is invalid"}
    assert sentinel not in response.text
    assert sentinel not in caplog.text


def test_build_packet_value_error_hides_content(session, monkeypatch, caplog):
    import logging

    sentinel = "SECRET_PACKET_ERROR_98765"
    db = Mock()
    db.get.return_value.read.return_value = json.dumps(session).encode()
    monkeypatch.setattr("app.main.recordings", lambda: db)
    monkeypatch.setattr("app.main.build_packet", Mock(side_effect=ValueError(sentinel)))
    key = "a" * 32
    with caplog.at_level(logging.DEBUG):
        response = client.get(f"{url}/{key}/packet")
    assert response.status_code == 500
    assert response.json() == {"detail": "Stored recording is invalid"}
    assert sentinel not in response.text
    assert sentinel not in caplog.text
