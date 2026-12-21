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


def test_rejects_duplicate_active_phase_id():
    payload = deepcopy(valid_packet())
    replacement = deepcopy(payload["recordingPhases"][0])
    replacement.update(
        revision=3,
        segmentId="segment_001_r3",
        replacesRevision=2,
        sequence=2,
    )
    payload["recordingPhases"].append(replacement)
    payload["integrity"]["phaseCount"] = 2
    with pytest.raises(ValidationError, match="duplicate active phaseId"):
        validate_interaction_packet(payload)


def test_rejects_non_sequential_replaces_revision():
    payload = deepcopy(valid_packet())
    payload["recordingPhases"][0]["replacesRevision"] = 7
    with pytest.raises(ValidationError, match="replacesRevision must equal previous revision"):
        validate_interaction_packet(payload)


def test_rejects_duplicate_segment_id():
    payload = deepcopy(valid_packet())
    phase = deepcopy(payload["recordingPhases"][0])
    phase.update(
        phaseId="phase_002",
        revision=1,
        replacesRevision=None,
        sequence=2,
    )
    payload["recordingPhases"].append(phase)
    payload["integrity"]["phaseCount"] = 2
    with pytest.raises(ValidationError, match="duplicate segmentId"):
        validate_interaction_packet(payload)


def test_rejects_base64_data_uri_access_ref():
    payload = deepcopy(valid_packet())
    payload["captures"][0]["accessRef"] = "data:image/webp;base64,UklGRg=="
    with pytest.raises(ValidationError, match="accessRef cannot be a data URI"):
        validate_interaction_packet(payload)


def test_accepts_local_capture_and_backend_event_evidence_refs():
    payload = deepcopy(valid_packet())
    payload["actions"][0]["evidenceRefs"] = ["cap_001", "evt_backend-104"]
    assert validate_interaction_packet(payload).actions[0].evidence_refs == [
        "cap_001",
        "evt_backend-104",
    ]


def test_rejects_duplicate_capture_id():
    payload = deepcopy(valid_packet())
    payload["captures"].append(deepcopy(payload["captures"][0]))
    with pytest.raises(ValidationError, match="duplicate captureId"):
        validate_interaction_packet(payload)


def test_rejects_unresolved_local_capture_evidence_ref():
    payload = deepcopy(valid_packet())
    payload["actions"][0]["evidenceRefs"] = ["cap_missing"]
    with pytest.raises(ValidationError, match="unknown captureId"):
        validate_interaction_packet(payload)


@pytest.mark.parametrize("evidence_ref", ["action_001", "evt_", "evt_bad.ref", "cap_"])
def test_rejects_unsupported_or_malformed_evidence_ref(evidence_ref):
    payload = deepcopy(valid_packet())
    payload["actions"][0]["evidenceRefs"] = [evidence_ref]
    with pytest.raises(ValidationError, match="evidenceRef"):
        validate_interaction_packet(payload)


def test_rejects_raw_rrweb_payload():
    payload = deepcopy(valid_packet())
    payload["rrweb"] = []
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        validate_interaction_packet(payload)
