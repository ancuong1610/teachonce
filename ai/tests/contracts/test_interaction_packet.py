from copy import deepcopy

import pytest
from pydantic import ValidationError

from teachonce_ai.contracts.interaction_packet import validate_interaction_packet


def valid_packet() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "packetId": "pkt_001",
        "session": {
            "sessionId": "ses_001",
            "taskName": "Import daily orders",
            "locale": "en-US",
            "timezone": "Europe/Berlin",
            "startedAt": "2026-09-02T08:00:00Z",
            "finishedAt": "2026-09-02T08:03:00Z",
        },
        "recordingPhases": [
            {
                "phaseId": "phase_001",
                "revision": 2,
                "segmentId": "segment_001_r2",
                "replacesRevision": 1,
                "sequence": 1,
                "userLabel": "Find report email",
                "status": "active",
            }
        ],
        "actions": [
            {
                "actionId": "act_001",
                "phaseId": "phase_001",
                "phaseRevision": 2,
                "sequence": 1,
                "observedAt": "2026-09-02T08:00:05Z",
                "kind": "click",
                "application": {
                    "name": "gmail",
                    "url": "https://mail.google.com/",
                    "pageTitle": "Inbox",
                },
                "target": {
                    "role": "textbox",
                    "accessibleName": "Search mail",
                    "tagName": "input",
                    "selectorHints": ["[aria-label='Search mail']"],
                },
                "input": {
                    "classification": "business_literal",
                    "displayValue": "from:reports@example.com",
                    "capturePolicy": "user_approved",
                },
                "result": {
                    "urlChanged": False,
                    "pageTitleChanged": False,
                    "downloadRef": None,
                },
                "evidenceRefs": ["cap_001"],
                "confidence": 0.98,
                "warnings": [],
            }
        ],
        "captures": [
            {
                "captureId": "cap_001",
                "actionId": "act_001",
                "moment": "after",
                "mimeType": "image/webp",
                "width": 1440,
                "height": 900,
                "accessRef": "evidence/session-001/cap-001",
                "redactionStatus": "approved",
            }
        ],
        "userAnnotations": [],
        "privacy": {
            "reviewedByUser": True,
            "credentialsIncluded": False,
            "allowedForAI": True,
        },
        "integrity": {
            "phaseCount": 1,
            "actionCount": 1,
            "allPhasesClosed": True,
            "errors": [],
            "warnings": [],
        },
    }


def test_accepts_active_phase_revision_and_sequence():
    packet = validate_interaction_packet(valid_packet())
    assert packet.recording_phases[0].revision == 2
    assert packet.actions[0].phase_revision == 2


def test_rejects_action_for_inactive_phase_revision():
    payload = deepcopy(valid_packet())
    payload["actions"][0]["phaseRevision"] = 1
    with pytest.raises(ValidationError, match="active phase revision"):
        validate_interaction_packet(payload)


def test_rejects_non_contiguous_action_sequence():
    payload = deepcopy(valid_packet())
    payload["actions"][0]["sequence"] = 2
    with pytest.raises(ValidationError, match="contiguous action sequence"):
        validate_interaction_packet(payload)


def test_rejects_secret_display_value():
    payload = deepcopy(valid_packet())
    payload["actions"][0]["input"] = {
        "classification": "secret",
        "displayValue": "oauth-token-value",
        "capturePolicy": "never_capture",
    }
    with pytest.raises(ValidationError, match="secret input cannot contain displayValue"):
        validate_interaction_packet(payload)
