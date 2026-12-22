import json
from copy import deepcopy
from pathlib import Path

import pytest

import teachonce_ai.backend_packet as backend_packet
from teachonce_ai.backend_packet import adapt_backend_packet

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures/backend/interaction-packet.json"
GMAIL_TO_SHEETS_FIXTURE_PATH = (
    Path(__file__).parents[1] / "fixtures/backend/gmail-to-sheets-interaction-packet.json"
)


def load_backend_fixture(*, allowed_for_ai: bool = True) -> dict:
    payload = json.loads(FIXTURE_PATH.read_text())
    payload["privacy"]["allowedForAI"] = allowed_for_ai
    return payload


def test_adapts_backend_packet_for_planning():
    packet = adapt_backend_packet(load_backend_fixture())

    assert packet.packet_id == "ai-packet-gmail-be99af2e-bda6-4320-950b-78554e8b5283"
    assert packet.privacy.allowed_for_ai is True
    assert packet.privacy.reviewed_by_user is False
    assert packet.session.finished_at.isoformat() == "2026-09-12T02:12:38.766000+00:00"
    assert packet.recording_phases[0].segment_id == "segment-phase-001-1"
    assert packet.recording_phases[0].revision == 1
    assert len(packet.recording_phases) == 1
    assert [action.action_id for action in packet.actions] == [
        "action-001",
        "action-002",
        "action-003",
        "action-004",
        "action-005",
        "action-006",
    ]
    assert [action.kind for action in packet.actions] == [
        "navigate",
        "click",
        "click",
        "click",
        "click",
        "click",
    ]
    assert [action.sequence for action in packet.actions] == [1, 2, 3, 4, 5, 6]
    assert [action.confidence for action in packet.actions] == [0.95, 0.65, 0.65, 0.65, 0.65, 0.65]
    assert str(packet.actions[0].application.url) == "https://www.youtube.com/"


def test_preserves_typed_action_input_for_planning():
    payload = load_backend_fixture()
    payload["actions"][0]["input"] = {
        "classification": "business_literal",
        "displayValue": "column mapping",
        "structuredValue": {"vendor_name": "Vendor"},
        "tokenRef": None,
        "capturePolicy": "user_approved",
    }

    packet = adapt_backend_packet(payload)

    assert packet.actions[0].input.structured_value == {"vendor_name": "Vendor"}


def test_rejects_typed_secret_action_input():
    payload = load_backend_fixture()
    payload["actions"][0]["input"] = {
        "classification": "secret",
        "displayValue": None,
        "structuredValue": {"apiKey": "secret-value"},
        "tokenRef": "token-001",
        "capturePolicy": "redacted",
    }

    with pytest.raises(ValueError, match="secret"):
        adapt_backend_packet(payload)


def test_rejects_packet_when_allowed_for_ai_is_false():
    payload = load_backend_fixture(allowed_for_ai=False)

    with pytest.raises(ValueError, match="not allowed for AI"):
        adapt_backend_packet(payload)


def test_preserves_task_description_user_annotations_unchanged():
    payload = load_backend_fixture()
    annotations = [{"kind": "task_description", "text": "Log invoice emails every morning."}]
    payload["goalHint"]["userAnnotations"] = annotations

    packet = adapt_backend_packet(payload)

    assert packet.user_annotations == annotations


def test_adapts_gmail_to_sheets_backend_mock_for_manual_review():
    payload = json.loads(GMAIL_TO_SHEETS_FIXTURE_PATH.read_text())
    payload["privacy"]["allowedForAI"] = True
    packet = adapt_backend_packet(payload)

    assert packet.session.task_name == (
        "Append unique rows from daily-orders.csv to the Orders sheet after approval."
    )
    assert [phase.user_label for phase in packet.recording_phases] == [
        "Find email",
        "Download attachment",
        "Inspect CSV",
        "Open target Sheet",
        "Append rows",
    ]
    assert [action.target.visible_text for action in packet.actions] == [
        "Daily orders email",
        "daily-orders.csv attachment",
        "CSV preview",
        "Orders sheet",
        "Append rows",
    ]
    assert packet.user_annotations == [
        "Skip duplicate order_id values.",
        "Require approval after preview and before appending rows.",
        "The future Gmail trigger filter is unresolved and requires manual review.",
    ]


def test_rejects_credentials_without_exposing_values():
    payload = load_backend_fixture()
    payload["privacy"]["credentialsIncluded"] = True

    with pytest.raises(ValueError, match="credentials") as error:
        adapt_backend_packet(payload)

    assert "secret-value" not in str(error.value)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda payload: payload["privacy"].update(credentialsIncluded=True),
            "credentials",
        ),
        (lambda payload: payload["phases"][0].update(sequence=2), "phase sequences"),
    ],
)
def test_rejected_packet_stops_before_canonical_validation(monkeypatch, mutate, message):
    payload = load_backend_fixture()
    mutate(payload)
    validated = False

    def reject_validation(_):
        nonlocal validated
        validated = True
        raise AssertionError("canonical validation must not run")

    monkeypatch.setattr(backend_packet.InteractionPacket, "model_validate", reject_validation)

    with pytest.raises(ValueError, match=message):
        adapt_backend_packet(payload)

    assert validated is False


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda payload: payload.pop("packetId"), "packetId is required"),
        (lambda payload: payload["actions"][0].update(phaseId="unknown"), "unknown phaseId"),
        (lambda payload: payload["actions"][1].update(actionId="action-001"), "duplicate actionId"),
        (
            lambda payload: payload["actions"][1].update(sequence=3),
            "action sequences must be contiguous",
        ),
        (
            lambda payload: payload["phases"][0].update(sequence=2),
            "phase sequences must be contiguous",
        ),
        (
            lambda payload: payload["phases"].append(deepcopy(payload["phases"][0])),
            "duplicate phaseId",
        ),
        (lambda payload: payload["phases"][0]["actionIds"].pop(), "phase actionIds"),
        (
            lambda payload: payload["availableConnections"][0].pop("provider"),
            "provider is required",
        ),
    ],
)
def test_rejects_invalid_backend_structure(mutate, message):
    payload = deepcopy(load_backend_fixture())
    mutate(payload)

    with pytest.raises(ValueError, match=message):
        adapt_backend_packet(payload)
