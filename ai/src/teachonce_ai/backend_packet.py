from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from .contracts.common import reject_secret_payload
from .contracts.interaction_packet import InteractionPacket

_REQUIRED_PACKET_FIELDS = {
    "schemaVersion",
    "packetId",
    "session",
    "privacy",
    "goalHint",
    "availableConnections",
    "phases",
    "actions",
    "captures",
}
_ACTION_KINDS = {
    "open_page": "navigate",
    "mouse_interaction": "click",
    "navigate": "navigate",
    "click": "click",
    "type": "type",
    "select": "select",
    "download": "download",
    "upload": "upload",
    "submit": "submit",
    "wait": "wait",
}


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return value


def _list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list")
    return value


def _required(value: Mapping[str, Any], name: str) -> Any:
    if name not in value:
        raise ValueError(f"{name} is required")
    return value[name]


def _string(value: Mapping[str, Any], name: str) -> str:
    result = _required(value, name)
    if not isinstance(result, str) or not result:
        raise ValueError(f"{name} must be a non-empty string")
    return result


def _integer(value: Mapping[str, Any], name: str) -> int:
    result = _required(value, name)
    if not isinstance(result, int) or isinstance(result, bool):
        raise ValueError(f"{name} must be an integer")
    return result


def _contiguous(sequences: list[int], name: str) -> None:
    if sequences != list(range(1, len(sequences) + 1)):
        raise ValueError(f"{name} sequences must be contiguous")


def adapt_backend_packet(payload: Mapping[str, Any]) -> InteractionPacket:
    """Convert the backend recording payload to the canonical planning packet."""
    payload = _mapping(payload, "backend packet")
    missing_fields = _REQUIRED_PACKET_FIELDS - set(payload)
    if missing_fields:
        raise ValueError(f"{sorted(missing_fields)[0]} is required")
    if set(payload) - _REQUIRED_PACKET_FIELDS:
        raise ValueError("backend packet fields are invalid")
    reject_secret_payload(payload)

    privacy = _mapping(_required(payload, "privacy"), "privacy")
    if _required(privacy, "credentialsIncluded") is not False:
        raise ValueError("backend packet includes credentials")
    reviewed_by_user = privacy.get("reviewedByUser", False)
    if not isinstance(reviewed_by_user, bool):
        raise ValueError("reviewedByUser must be a boolean")
    allowed_for_ai = _required(privacy, "allowedForAI")
    if not isinstance(allowed_for_ai, bool):
        raise ValueError("allowedForAI must be a boolean")
    if not allowed_for_ai:
        raise ValueError("backend packet is not allowed for AI")

    session = _mapping(_required(payload, "session"), "session")
    goal_hint = _mapping(_required(payload, "goalHint"), "goalHint")
    _string(goal_hint, "summary")
    user_annotations = _list(_required(goal_hint, "userAnnotations"), "userAnnotations")

    connection_ids: set[str] = set()
    for connection in _list(_required(payload, "availableConnections"), "availableConnections"):
        connection = _mapping(connection, "availableConnections entry")
        connection_id = _string(connection, "connectionId")
        _string(connection, "provider")
        _string(connection, "capability")
        if connection_id in connection_ids:
            raise ValueError("duplicate availableConnections connectionId")
        connection_ids.add(connection_id)

    phases = _list(_required(payload, "phases"), "phases")
    phase_ids: set[str] = set()
    phase_action_ids: dict[str, list[str]] = {}
    recording_phases = []
    phase_sequences = []
    for phase in phases:
        phase = _mapping(phase, "phase")
        phase_id = _string(phase, "phaseId")
        if phase_id in phase_ids:
            raise ValueError("duplicate phaseId")
        phase_ids.add(phase_id)
        sequence = _integer(phase, "sequence")
        phase_sequences.append(sequence)
        action_ids = _list(_required(phase, "actionIds"), "actionIds")
        if not all(isinstance(action_id, str) and action_id for action_id in action_ids):
            raise ValueError("actionIds must contain non-empty strings")
        phase_action_ids[phase_id] = action_ids
        recording_phases.append(
            {
                "phaseId": phase_id,
                "revision": 1,
                "segmentId": f"segment-{phase_id}-1",
                "replacesRevision": None,
                "sequence": sequence,
                "userLabel": _string(phase, "label"),
                "status": "active",
            }
        )
    _contiguous(phase_sequences, "phase")

    actions = _list(_required(payload, "actions"), "actions")
    action_ids: set[str] = set()
    action_ids_by_phase = {phase_id: [] for phase_id in phase_ids}
    action_sequences_by_phase = {phase_id: [] for phase_id in phase_ids}
    normalized_actions = []
    for action in actions:
        action = _mapping(action, "action")
        action_id = _string(action, "actionId")
        if action_id in action_ids:
            raise ValueError("duplicate actionId")
        action_ids.add(action_id)
        phase_id = _string(action, "phaseId")
        if phase_id not in phase_ids:
            raise ValueError("action references unknown phaseId")
        action_ids_by_phase[phase_id].append(action_id)
        sequence = _integer(action, "sequence")
        action_sequences_by_phase[phase_id].append(sequence)
        kind = _ACTION_KINDS.get(_string(action, "kind"))
        if kind is None:
            raise ValueError("action kind is unsupported")
        application = _string(action, "application")
        timestamp_ms = _integer(action, "timestampMs")
        try:
            observed_at = datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            raise ValueError("timestampMs must be a valid timestamp") from None
        target = _string(action, "target")
        action_input = _required(action, "input")
        if action_input is not None:
            _mapping(action_input, "input")
        result = _mapping(_required(action, "result"), "result")
        download_ref = _required(result, "downloadRef")
        evidence_refs = _list(_required(action, "evidenceRefs"), "evidenceRefs")
        if not all(isinstance(reference, str) for reference in evidence_refs):
            raise ValueError("evidenceRefs must contain strings")
        confidence = _required(action, "confidence")
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            raise ValueError("confidence must be a number")
        normalized_actions.append(
            {
                "actionId": action_id,
                "phaseId": phase_id,
                "phaseRevision": 1,
                "sequence": sequence,
                "observedAt": observed_at,
                "kind": kind,
                "application": {
                    "name": application,
                    "url": application if "://" in application else f"https://{application}/",
                    "pageTitle": application,
                },
                "target": {"visibleText": target},
                "input": action_input,
                "result": {
                    "urlChanged": False,
                    "pageTitleChanged": False,
                    "downloadRef": download_ref,
                },
                "evidenceRefs": evidence_refs,
                "confidence": confidence,
                "warnings": [],
            }
        )
    for phase_id, expected_action_ids in phase_action_ids.items():
        if action_ids_by_phase[phase_id] != expected_action_ids:
            raise ValueError("phase actionIds do not match actions")
        _contiguous(action_sequences_by_phase[phase_id], "action")

    canonical = {
        "schemaVersion": _string(payload, "schemaVersion"),
        "packetId": _string(payload, "packetId"),
        "session": {
            "sessionId": _string(session, "sessionId"),
            "taskName": _string(session, "taskName"),
            "locale": _string(session, "locale"),
            "timezone": _string(session, "timezone"),
            "startedAt": _string(session, "startedAt"),
            "finishedAt": _string(session, "endedAt"),
        },
        "recordingPhases": recording_phases,
        "actions": normalized_actions,
        "captures": _list(_required(payload, "captures"), "captures"),
        "userAnnotations": user_annotations,
        "privacy": {
            "reviewedByUser": reviewed_by_user,
            "credentialsIncluded": False,
            "allowedForAI": allowed_for_ai,
        },
        "integrity": {
            "phaseCount": len(recording_phases),
            "actionCount": len(normalized_actions),
            "allPhasesClosed": True,
            "errors": [],
            "warnings": [],
        },
    }
    try:
        return InteractionPacket.model_validate(canonical)
    except ValidationError:
        raise ValueError("backend packet cannot be adapted") from None
