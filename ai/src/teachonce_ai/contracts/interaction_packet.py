import re
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, HttpUrl, JsonValue, field_validator, model_validator

from .common import ContractModel, SchemaVersion

_CAPTURE_REF_PATTERN = re.compile(r"^cap_[A-Za-z0-9_-]+$")
_EVENT_REF_PATTERN = re.compile(r"^evt_[A-Za-z0-9_-]+$")


class PhaseStatus(StrEnum):
    ACTIVE = "active"


class ActionKind(StrEnum):
    NAVIGATE = "navigate"
    CLICK = "click"
    TYPE = "type"
    SELECT = "select"
    DOWNLOAD = "download"
    UPLOAD = "upload"
    SUBMIT = "submit"
    WAIT = "wait"


class InputClassification(StrEnum):
    SECRET = "secret"
    SENSITIVE = "sensitive"
    BUSINESS_LITERAL = "business_literal"


class RecordingPhase(ContractModel):
    phase_id: str
    revision: int = Field(ge=1)
    segment_id: str
    replaces_revision: int | None = Field(default=None, ge=1)
    sequence: int = Field(ge=1)
    user_label: str | None = None
    status: PhaseStatus

    @model_validator(mode="after")
    def validate_revision_lineage(self):
        expected_previous = self.revision - 1 if self.revision > 1 else None
        if self.replaces_revision != expected_previous:
            raise ValueError("replacesRevision must equal previous revision")
        return self


class Session(ContractModel):
    session_id: str
    task_name: str
    locale: str
    timezone: str
    started_at: datetime
    finished_at: datetime


class ApplicationContext(ContractModel):
    name: str
    url: HttpUrl
    page_title: str


class ActionTarget(ContractModel):
    role: str | None = None
    accessible_name: str | None = None
    tag_name: str | None = None
    visible_text: str | None = None
    selector_hints: list[str] = Field(default_factory=list)


class ActionInput(ContractModel):
    classification: InputClassification
    display_value: str | None = None
    structured_value: JsonValue | None = None
    token_ref: str | None = None
    capture_policy: str

    @model_validator(mode="after")
    def reject_secret_value(self):
        if self.classification is InputClassification.SECRET and self.display_value is not None:
            raise ValueError("secret input cannot contain displayValue")
        if self.classification is InputClassification.SECRET and self.structured_value is not None:
            raise ValueError("secret input cannot contain structuredValue")
        return self


class ActionResult(ContractModel):
    url_changed: bool
    page_title_changed: bool
    download_ref: str | None = None


class NormalizedAction(ContractModel):
    action_id: str
    phase_id: str
    phase_revision: int = Field(ge=1)
    sequence: int = Field(ge=1)
    observed_at: datetime
    kind: ActionKind
    application: ApplicationContext
    target: ActionTarget | None = None
    input: ActionInput | None = None
    result: ActionResult
    evidence_refs: list[str]
    confidence: float = Field(ge=0, le=1)
    warnings: list[str]


class Capture(ContractModel):
    capture_id: str
    action_id: str
    moment: str
    mime_type: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    access_ref: str
    redaction_status: str

    @field_validator("access_ref")
    @classmethod
    def reject_data_uri(cls, value: str) -> str:
        if value.lstrip().lower().startswith("data:"):
            raise ValueError("accessRef cannot be a data URI")
        return value


class PrivacyStatus(ContractModel):
    reviewed_by_user: bool
    credentials_included: bool
    allowed_for_ai: bool = Field(alias="allowedForAI")


class IntegrityStatus(ContractModel):
    phase_count: int = Field(ge=0)
    action_count: int = Field(ge=0)
    all_phases_closed: bool
    errors: list[str]
    warnings: list[str]


class InteractionPacket(ContractModel):
    schema_version: SchemaVersion
    packet_id: str
    session: Session
    recording_phases: list[RecordingPhase]
    actions: list[NormalizedAction]
    captures: list[Capture]
    user_annotations: list[JsonValue]
    privacy: PrivacyStatus
    integrity: IntegrityStatus

    @model_validator(mode="after")
    def validate_semantics(self):
        if not self.privacy.allowed_for_ai:
            raise ValueError("packet is not approved for AI")
        if self.privacy.credentials_included:
            raise ValueError("packet includes credentials")
        if not self.integrity.all_phases_closed or self.integrity.errors:
            raise ValueError("packet integrity check failed")

        phases = {(phase.phase_id, phase.revision): phase for phase in self.recording_phases}
        if len({phase.phase_id for phase in self.recording_phases}) != len(self.recording_phases):
            raise ValueError("duplicate active phaseId")
        if len({phase.segment_id for phase in self.recording_phases}) != len(self.recording_phases):
            raise ValueError("duplicate segmentId")
        phase_sequences = [phase.sequence for phase in self.recording_phases]
        if phase_sequences != list(range(1, len(phase_sequences) + 1)):
            raise ValueError("phases require contiguous logical sequence")

        actions_by_phase: dict[tuple[str, int], list[int]] = defaultdict(list)
        for action in self.actions:
            phase_key = (action.phase_id, action.phase_revision)
            if phase_key not in phases:
                raise ValueError("action does not reference active phase revision")
            actions_by_phase[phase_key].append(action.sequence)
        for sequences in actions_by_phase.values():
            if sequences != list(range(1, len(sequences) + 1)):
                raise ValueError("phase requires contiguous action sequence")

        action_ids = {action.action_id for action in self.actions}
        if len(action_ids) != len(self.actions):
            raise ValueError("duplicate actionId")
        capture_ids = {capture.capture_id for capture in self.captures}
        if len(capture_ids) != len(self.captures):
            raise ValueError("duplicate captureId")
        if any(capture.action_id not in action_ids for capture in self.captures):
            raise ValueError("capture references unknown actionId")
        for evidence_ref in (
            evidence_ref for action in self.actions for evidence_ref in action.evidence_refs
        ):
            if _CAPTURE_REF_PATTERN.fullmatch(evidence_ref):
                if evidence_ref not in capture_ids:
                    raise ValueError("evidenceRef references unknown captureId")
            elif not _EVENT_REF_PATTERN.fullmatch(evidence_ref):
                raise ValueError("evidenceRef must be a packet capture or Backend event reference")
        if self.integrity.phase_count != len(self.recording_phases):
            raise ValueError("phaseCount does not match payload")
        if self.integrity.action_count != len(self.actions):
            raise ValueError("actionCount does not match payload")
        return self


def validate_interaction_packet(payload: Mapping[str, Any]) -> InteractionPacket:
    return InteractionPacket.model_validate(payload)
