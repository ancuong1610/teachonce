# AI Contract Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish executable, versioned contracts and a reference Gmail-to-Google-Sheets fixture so Frontend, Backend, and AI can develop against the same data boundaries.

**Architecture:** Define strict Pydantic models as the AI-side source of truth, export JSON Schema Draft 2020-12 files for language-neutral consumers, and validate semantic invariants that JSON Schema cannot express. Keep this plan limited to contracts and fixtures; process-understanding prompts, Workflow IR generation, deterministic n8n compilation, and runtime integration each receive a later implementation plan.

**Tech Stack:** Python 3.12, Pydantic 2.9+, jsonschema 4.23+, pytest 8.3+, Ruff 0.6+

**Spec:** `docs/superpowers/specs/2026-09-03-ai-workflow-generation-design.md`

## Global Constraints

- `sequence` is the only source of truth for logical ordering.
- `observedAt` is evidence metadata and must never determine ordering.
- `phaseId` is stable; re-recording increments `revision` and creates a new immutable `segmentId`.
- Backend-to-AI input contains normalized observable actions, not raw rrweb or inferred business actions.
- Screenshots are referenced by expiring object references and are never embedded as Base64.
- Secrets never appear in packets, fixtures, prompts, IR, artifacts, or logs.
- AI contracts use logical connection references, never n8n credential IDs.
- Contract versions start at `1.0.0`; breaking schema changes require a major version increment.
- The reference fixture uses Gmail, a CSV attachment, `order_id` deduplication, approval, and an `Orders` Google Sheet.
- This plan does not add LangGraph, model-provider code, n8n API calls, or workflow activation.

---

## File Structure

```text
ai/
|-- pyproject.toml
|-- README.md
|-- src/teachonce_ai/
|   |-- __init__.py
|   `-- contracts/
|       |-- __init__.py
|       |-- common.py
|       |-- interaction_packet.py
|       |-- process_draft.py
|       |-- clarification.py
|       |-- workflow_ir.py
|       |-- n8n_artifact.py
|       `-- schema_export.py
|-- schemas/
|   |-- interaction-packet.schema.json
|   |-- process-draft.schema.json
|   |-- clarification.schema.json
|   |-- workflow-ir.schema.json
|   `-- n8n-artifact.schema.json
|-- fixtures/gmail-to-sheets/
|   |-- interaction-packet.json
|   |-- expected-process-draft.json
|   |-- expected-clarification.json
|   |-- confirmed-answers.json
|   |-- expected-workflow-ir.json
|   `-- expected-n8n-artifact.json
|-- capability-catalog/
|   `-- mvp-capabilities.json
`-- tests/contracts/
    |-- test_interaction_packet.py
    |-- test_process_contracts.py
    |-- test_workflow_contracts.py
    |-- test_schema_exports.py
    `-- test_golden_fixture.py
```

`common.py` owns shared strict-model configuration and versioned references. Each contract module owns one boundary only. `schema_export.py` is the sole mechanism for generating committed JSON Schemas. Cross-contract fixture assertions live in `test_golden_fixture.py`, not in individual models.

---

### Task 1: Python Contract Package and Interaction Packet

**Files:**
- Create: `ai/pyproject.toml`
- Create: `ai/src/teachonce_ai/__init__.py`
- Create: `ai/src/teachonce_ai/contracts/__init__.py`
- Create: `ai/src/teachonce_ai/contracts/common.py`
- Create: `ai/src/teachonce_ai/contracts/interaction_packet.py`
- Create: `ai/tests/contracts/test_interaction_packet.py`

**Interfaces:**
- Consumes: Structured Interaction Packet rules from spec Sections 8 and 9.
- Produces: `InteractionPacket.model_validate(payload) -> InteractionPacket` and `validate_interaction_packet(payload: Mapping[str, Any]) -> InteractionPacket`.

- [ ] **Step 1: Create the package manifest**

```toml
[build-system]
requires = ["hatchling>=1.25"]
build-backend = "hatchling.build"

[project]
name = "teachonce-ai"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "pydantic>=2.9,<3",
  "jsonschema>=4.23,<5",
]

[project.optional-dependencies]
test = [
  "pytest>=8.3,<9",
  "ruff>=0.6,<1",
]

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]

[tool.ruff]
target-version = "py312"
line-length = 100

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "SIM"]
```

- [ ] **Step 2: Install the package in editable test mode**

Run: `python3.12 -m pip install -e './ai[test]'`

Expected: installation exits with status 0 and installs `teachonce-ai`.

- [ ] **Step 3: Write failing interaction-order and revision tests**

```python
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
        "recordingPhases": [{
            "phaseId": "phase_001",
            "revision": 2,
            "segmentId": "segment_001_r2",
            "replacesRevision": 1,
            "sequence": 1,
            "userLabel": "Find report email",
            "status": "active",
        }],
        "actions": [{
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
        }],
        "captures": [{
            "captureId": "cap_001",
            "actionId": "act_001",
            "moment": "after",
            "mimeType": "image/webp",
            "width": 1440,
            "height": 900,
            "accessRef": "evidence/session-001/cap-001",
            "redactionStatus": "approved",
        }],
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
```

- [ ] **Step 4: Run the test to verify it fails**

Run: `pytest ai/tests/contracts/test_interaction_packet.py -v`

Expected: collection fails because `teachonce_ai.contracts.interaction_packet` does not exist.

- [ ] **Step 5: Implement strict shared models and packet validation**

Use aliases so JSON remains camelCase while Python remains snake_case:

```python
# ai/src/teachonce_ai/contracts/common.py
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

SchemaVersion = Annotated[str, StringConstraints(pattern=r"^1\.[0-9]+\.[0-9]+$")]


class ContractModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=lambda name: "".join(
            [name.split("_")[0], *[part.title() for part in name.split("_")[1:]]]
        ),
        populate_by_name=True,
        extra="forbid",
    )
```

Implement `interaction_packet.py` with these exact public enums and models:

```python
from collections import defaultdict
from datetime import datetime
from enum import StrEnum
from typing import Any, Mapping

from pydantic import Field, HttpUrl, JsonValue, model_validator

from .common import ContractModel, SchemaVersion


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
    token_ref: str | None = None
    capture_policy: str

    @model_validator(mode="after")
    def reject_secret_value(self):
        if self.classification is InputClassification.SECRET and self.display_value is not None:
            raise ValueError("secret input cannot contain displayValue")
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


class PrivacyStatus(ContractModel):
    reviewed_by_user: bool
    credentials_included: bool
    allowed_for_ai: bool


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
        if not self.privacy.reviewed_by_user or not self.privacy.allowed_for_ai:
            raise ValueError("packet is not approved for AI")
        if self.privacy.credentials_included:
            raise ValueError("packet includes credentials")
        if not self.integrity.all_phases_closed or self.integrity.errors:
            raise ValueError("packet integrity check failed")

        phases = {(phase.phase_id, phase.revision): phase for phase in self.recording_phases}
        if len(phases) != len(self.recording_phases):
            raise ValueError("duplicate active phase revision")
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
        if any(capture.action_id not in action_ids for capture in self.captures):
            raise ValueError("capture references unknown actionId")
        if self.integrity.phase_count != len(self.recording_phases):
            raise ValueError("phaseCount does not match payload")
        if self.integrity.action_count != len(self.actions):
            raise ValueError("actionCount does not match payload")
        return self


def validate_interaction_packet(payload: Mapping[str, Any]) -> InteractionPacket:
    return InteractionPacket.model_validate(payload)
```

Export the public names from `contracts/__init__.py` and set `__version__ = "0.1.0"` in the package root.

- [ ] **Step 6: Run tests and lint**

Run: `pytest ai/tests/contracts/test_interaction_packet.py -v && ruff check ai`

Expected: 4 tests pass and Ruff reports no errors. If Ruff flags mutable list defaults, replace each with `Field(default_factory=list)` without changing JSON behavior.

- [ ] **Step 7: Commit the packet contract**

```bash
git add ai/pyproject.toml ai/src ai/tests/contracts/test_interaction_packet.py
git commit -m "feat: define interaction packet contract"
```

---

### Task 2: Process Draft and Clarification Contracts

**Files:**
- Create: `ai/src/teachonce_ai/contracts/process_draft.py`
- Create: `ai/src/teachonce_ai/contracts/clarification.py`
- Create: `ai/tests/contracts/test_process_contracts.py`

**Interfaces:**
- Consumes: `ContractModel` and evidence IDs from `InteractionPacket`.
- Produces: `ProcessDraft`, `ClarificationQuestion`, and `ClarificationAnswer` models.

- [ ] **Step 1: Write failing process-contract tests**

```python
import pytest
from pydantic import ValidationError

from teachonce_ai.contracts.clarification import ClarificationQuestion
from teachonce_ai.contracts.process_draft import ProcessDraft


def test_behavior_inference_requires_evidence():
    with pytest.raises(ValidationError):
        ProcessDraft.model_validate({
            "schemaVersion": "1.0.0",
            "draftId": "draft_001",
            "revision": 1,
            "sourcePacket": {"packetId": "pkt_001", "schemaVersion": "1.0.0"},
            "goal": {
                "statement": "Append report rows",
                "confidence": 0.8,
                "evidenceActionIds": [],
            },
            "businessPhases": [],
            "observedEntities": [],
            "assumptions": [],
            "unknowns": [],
            "unsupportedActions": [],
            "riskFlags": [],
        })


def test_required_question_must_affect_behavior():
    with pytest.raises(ValidationError):
        ClarificationQuestion.model_validate({
            "schemaVersion": "1.0.0",
            "questionId": "q_001",
            "key": "gmail_trigger_filter",
            "prompt": "Which emails start the workflow?",
            "reason": "The recording shows one search only.",
            "affects": [],
            "answerType": "text",
            "required": True,
            "suggestedAnswer": "from:reports@example.com",
            "evidenceActionIds": ["act_001"],
        })
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest ai/tests/contracts/test_process_contracts.py -v`

Expected: collection fails because the two contract modules do not exist.

- [ ] **Step 3: Implement Process Draft models**

Create these strict models in `process_draft.py`:

```python
from pydantic import Field, model_validator

from .common import ContractModel, SchemaVersion


class PacketRef(ContractModel):
    packet_id: str
    schema_version: SchemaVersion


class EvidenceInference(ContractModel):
    statement: str
    confidence: float = Field(ge=0, le=1)
    evidence_action_ids: list[str] = Field(min_length=1)


class SourcePhaseRef(ContractModel):
    phase_id: str
    revision: int = Field(ge=1)


class BusinessPhase(ContractModel):
    business_phase_id: str
    name: str
    sequence: int = Field(ge=1)
    source_phase_refs: list[SourcePhaseRef] = Field(min_length=1)
    evidence_action_ids: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)


class Unknown(ContractModel):
    key: str
    reason: str
    blocking: bool
    evidence_action_ids: list[str]


class ProcessDraft(ContractModel):
    schema_version: SchemaVersion
    draft_id: str
    revision: int = Field(ge=1)
    source_packet: PacketRef
    goal: EvidenceInference
    business_phases: list[BusinessPhase]
    observed_entities: list[dict]
    assumptions: list[dict]
    unknowns: list[Unknown]
    unsupported_actions: list[dict]
    risk_flags: list[dict]

    @model_validator(mode="after")
    def validate_phase_order(self):
        sequences = [phase.sequence for phase in self.business_phases]
        if sequences != list(range(1, len(sequences) + 1)):
            raise ValueError("business phases require contiguous logical sequence")
        return self
```

- [ ] **Step 4: Implement clarification models**

```python
from enum import StrEnum

from pydantic import Field, JsonValue, model_validator

from .common import ContractModel, SchemaVersion


class AnswerType(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    BOOLEAN = "boolean"
    SINGLE_SELECT = "single_select"
    MULTI_SELECT = "multi_select"
    CONNECTION = "connection"


class ClarificationQuestion(ContractModel):
    schema_version: SchemaVersion
    question_id: str
    key: str
    prompt: str
    reason: str
    affects: list[str] = Field(min_length=1)
    answer_type: AnswerType
    required: bool
    suggested_answer: JsonValue | None = None
    options: list[JsonValue] = Field(default_factory=list)
    evidence_action_ids: list[str]

    @model_validator(mode="after")
    def require_select_options(self):
        if self.answer_type in {AnswerType.SINGLE_SELECT, AnswerType.MULTI_SELECT}:
            if not self.options:
                raise ValueError("select question requires options")
        return self


class ClarificationAnswer(ContractModel):
    question_id: str
    value: JsonValue
    answered_by: str
    answered_at: str
```

- [ ] **Step 5: Run process-contract tests and lint**

Run: `pytest ai/tests/contracts/test_process_contracts.py -v && ruff check ai`

Expected: 2 tests pass and Ruff reports no errors.

- [ ] **Step 6: Commit process contracts**

```bash
git add ai/src/teachonce_ai/contracts ai/tests/contracts/test_process_contracts.py
git commit -m "feat: define process review contracts"
```

---

### Task 3: Workflow IR Contract and Semantic Validation

**Files:**
- Create: `ai/src/teachonce_ai/contracts/workflow_ir.py`
- Create: `ai/tests/contracts/test_workflow_contracts.py`

**Interfaces:**
- Consumes: confirmed clarification IDs and logical connection references.
- Produces: `WorkflowIR.model_validate(payload) -> WorkflowIR` with graph, capability, and approval invariants.

- [ ] **Step 1: Write failing Workflow IR tests**

```python
from copy import deepcopy

import pytest
from pydantic import ValidationError

from teachonce_ai.contracts.workflow_ir import WorkflowIR


def valid_ir() -> dict:
    return {
        "irVersion": "1.0.0",
        "workflowId": "wf_001",
        "revision": 1,
        "status": "confirmed",
        "name": "Import daily report",
        "goal": "Append unique rows to the Orders sheet",
        "trigger": {
            "capability": "gmail.email_received",
            "connectionRef": "conn_gmail_test",
            "config": {"filter": "from:reports@example.com has:attachment filename:csv"},
        },
        "steps": [
            {
                "stepId": "step_001",
                "capability": "gmail.get_attachment",
                "dependsOn": [],
                "config": {"selection": "first_csv"},
                "inputMapping": {},
                "evidenceActionIds": ["act_004"],
            },
            {
                "stepId": "step_002",
                "capability": "approval.request",
                "dependsOn": ["step_001"],
                "config": {"preview": True},
                "inputMapping": {},
                "evidenceActionIds": [],
            },
            {
                "stepId": "step_003",
                "capability": "google_sheets.append_rows",
                "dependsOn": ["step_002"],
                "connectionRef": "conn_sheets_test",
                "config": {"spreadsheetRef": "sheet_daily_orders", "sheetName": "Orders"},
                "inputMapping": {"rows": "$step_001.rows"},
                "evidenceActionIds": ["act_014"],
            },
        ],
        "errorPolicy": {"default": "stop_and_notify_owner"},
        "source": {
            "packetId": "pkt_001",
            "draftId": "draft_001",
            "confirmedQuestionIds": ["q_001"],
        },
    }


def test_accepts_write_after_approval():
    assert WorkflowIR.model_validate(valid_ir()).status == "confirmed"


def test_rejects_unknown_dependency():
    payload = deepcopy(valid_ir())
    payload["steps"][2]["dependsOn"] = ["step_missing"]
    with pytest.raises(ValidationError, match="unknown dependency"):
        WorkflowIR.model_validate(payload)


def test_rejects_write_without_approval_ancestor():
    payload = deepcopy(valid_ir())
    payload["steps"][2]["dependsOn"] = ["step_001"]
    with pytest.raises(ValidationError, match="approval ancestor"):
        WorkflowIR.model_validate(payload)


def test_rejects_n8n_credential_id():
    payload = deepcopy(valid_ir())
    payload["trigger"]["connectionRef"] = "n8n-credential-id:42"
    with pytest.raises(ValidationError, match="logical connection reference"):
        WorkflowIR.model_validate(payload)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest ai/tests/contracts/test_workflow_contracts.py -v`

Expected: collection fails because `workflow_ir.py` does not exist.

- [ ] **Step 3: Implement Workflow IR models and graph validation**

```python
from typing import Any

from pydantic import Field, field_validator, model_validator

from .common import ContractModel, SchemaVersion

WRITE_CAPABILITIES = {"google_sheets.append_rows"}
APPROVAL_CAPABILITY = "approval.request"


class Trigger(ContractModel):
    capability: str
    connection_ref: str
    config: dict[str, Any]

    @field_validator("connection_ref")
    @classmethod
    def require_logical_ref(cls, value: str) -> str:
        if not value.startswith("conn_"):
            raise ValueError("connectionRef must be a logical connection reference")
        return value


class WorkflowStep(ContractModel):
    step_id: str
    capability: str
    depends_on: list[str]
    connection_ref: str | None = None
    config: dict[str, Any]
    input_mapping: dict[str, str]
    evidence_action_ids: list[str]


class ErrorPolicy(ContractModel):
    default: str


class WorkflowSource(ContractModel):
    packet_id: str
    draft_id: str
    confirmed_question_ids: list[str]


class WorkflowIR(ContractModel):
    ir_version: SchemaVersion
    workflow_id: str
    revision: int = Field(ge=1)
    status: str
    name: str
    goal: str
    trigger: Trigger
    steps: list[WorkflowStep] = Field(min_length=1)
    error_policy: ErrorPolicy
    source: WorkflowSource

    @model_validator(mode="after")
    def validate_graph_and_safety(self):
        if self.status != "confirmed":
            raise ValueError("Workflow IR must be confirmed before validation")
        step_by_id = {step.step_id: step for step in self.steps}
        if len(step_by_id) != len(self.steps):
            raise ValueError("duplicate stepId")
        for step in self.steps:
            for dependency in step.depends_on:
                if dependency not in step_by_id:
                    raise ValueError("step references unknown dependency")

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(step_id: str) -> None:
            if step_id in visiting:
                raise ValueError("workflow graph contains cycle")
            if step_id in visited:
                return
            visiting.add(step_id)
            for dependency in step_by_id[step_id].depends_on:
                visit(dependency)
            visiting.remove(step_id)
            visited.add(step_id)

        for step_id in step_by_id:
            visit(step_id)

        def ancestors(step_id: str) -> set[str]:
            result: set[str] = set()
            for dependency in step_by_id[step_id].depends_on:
                result.add(dependency)
                result.update(ancestors(dependency))
            return result

        for step in self.steps:
            if step.capability in WRITE_CAPABILITIES:
                ancestor_capabilities = {
                    step_by_id[item].capability for item in ancestors(step.step_id)
                }
                if APPROVAL_CAPABILITY not in ancestor_capabilities:
                    raise ValueError("write step requires an approval ancestor")
            if step.connection_ref is not None and not step.connection_ref.startswith("conn_"):
                raise ValueError("connectionRef must be a logical connection reference")
        return self
```

- [ ] **Step 4: Run Workflow IR tests and lint**

Run: `pytest ai/tests/contracts/test_workflow_contracts.py -v && ruff check ai`

Expected: 4 tests pass and Ruff reports no errors.

- [ ] **Step 5: Commit Workflow IR contract**

```bash
git add ai/src/teachonce_ai/contracts/workflow_ir.py ai/tests/contracts/test_workflow_contracts.py
git commit -m "feat: define safe workflow IR contract"
```

---

### Task 4: n8n Artifact and Capability Catalog Contracts

**Files:**
- Create: `ai/src/teachonce_ai/contracts/n8n_artifact.py`
- Create: `ai/capability-catalog/mvp-capabilities.json`
- Modify: `ai/tests/contracts/test_workflow_contracts.py`

**Interfaces:**
- Consumes: validated Workflow IR identity and logical connection references.
- Produces: `N8nArtifact`, `ConnectionSlot`, `CompilationMetadata`, and the `mvp-gmail-sheets-v1` capability profile.

- [ ] **Step 1: Add failing artifact tests**

```python
from teachonce_ai.contracts.n8n_artifact import N8nArtifact


def test_artifact_requires_logical_connection_slots():
    artifact = N8nArtifact.model_validate({
        "artifactVersion": "1.0.0",
        "workflowIrRef": {"workflowId": "wf_001", "revision": 1},
        "target": {
            "runtime": "n8n",
            "compatibilityProfile": "mvp-gmail-sheets-v1",
        },
        "workflow": {"name": "Import daily report", "nodes": [], "connections": {}, "settings": {}},
        "connectionSlots": [{
            "slot": "gmail_source",
            "connectionRef": "conn_gmail_test",
            "requiredCredentialType": "gmailOAuth2",
        }],
        "validation": {
            "schemaValid": True,
            "graphValid": True,
            "capabilitiesValid": True,
            "bindingsRequired": ["gmail_source"],
            "warnings": [],
        },
        "compilation": {
            "compilerVersion": "0.1.0",
            "catalogVersion": "0.1.0",
            "compiledAt": "2026-09-02T09:00:00Z",
        },
    })
    assert artifact.connection_slots[0].connection_ref == "conn_gmail_test"
```

- [ ] **Step 2: Run the artifact test to verify it fails**

Run: `pytest ai/tests/contracts/test_workflow_contracts.py::test_artifact_requires_logical_connection_slots -v`

Expected: collection fails because `n8n_artifact.py` does not exist.

- [ ] **Step 3: Implement the artifact envelope**

```python
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from .common import ContractModel, SchemaVersion


class WorkflowIrRef(ContractModel):
    workflow_id: str
    revision: int = Field(ge=1)


class ArtifactTarget(ContractModel):
    runtime: str
    compatibility_profile: str


class N8nWorkflow(ContractModel):
    name: str
    nodes: list[dict[str, Any]]
    connections: dict[str, Any]
    settings: dict[str, Any]


class ConnectionSlot(ContractModel):
    slot: str
    connection_ref: str
    required_credential_type: str

    @field_validator("connection_ref")
    @classmethod
    def require_logical_ref(cls, value: str) -> str:
        if not value.startswith("conn_"):
            raise ValueError("connectionRef must be a logical connection reference")
        return value


class ArtifactValidation(ContractModel):
    schema_valid: bool
    graph_valid: bool
    capabilities_valid: bool
    bindings_required: list[str]
    warnings: list[str]


class CompilationMetadata(ContractModel):
    compiler_version: str
    catalog_version: str
    compiled_at: datetime


class N8nArtifact(ContractModel):
    artifact_version: SchemaVersion
    workflow_ir_ref: WorkflowIrRef
    target: ArtifactTarget
    workflow: N8nWorkflow
    connection_slots: list[ConnectionSlot]
    validation: ArtifactValidation
    compilation: CompilationMetadata
```

- [ ] **Step 4: Create the minimal capability catalog**

Create `mvp-capabilities.json` with exactly these capability IDs and risk classes:

```json
{
  "catalogVersion": "0.1.0",
  "compatibilityProfiles": {
    "mvp-gmail-sheets-v1": {
      "runtime": "n8n",
      "status": "requires_runtime_version_binding"
    }
  },
  "capabilities": [
    {"id": "gmail.email_received", "version": "1.0.0", "risk": "read", "credentialType": "gmailOAuth2"},
    {"id": "gmail.get_attachment", "version": "1.0.0", "risk": "read", "credentialType": "gmailOAuth2"},
    {"id": "table.parse", "version": "1.0.0", "risk": "transform", "credentialType": null},
    {"id": "table.remove_duplicates", "version": "1.0.0", "risk": "transform", "credentialType": null},
    {"id": "approval.request", "version": "1.0.0", "risk": "control", "credentialType": null},
    {"id": "google_sheets.append_rows", "version": "1.0.0", "risk": "write", "credentialType": "googleSheetsOAuth2"}
  ]
}
```

The status is an explicit gate, not a missing value: the later compiler plan must change it to `active` while adding immutable n8n and node versions in the same commit. Contract-foundation tests must reject compilation attempts while this profile remains gated.

- [ ] **Step 5: Run artifact tests and lint**

Run: `pytest ai/tests/contracts/test_workflow_contracts.py -v && ruff check ai`

Expected: all workflow-contract tests pass and Ruff reports no errors.

- [ ] **Step 6: Commit artifact and catalog contracts**

```bash
git add ai/src/teachonce_ai/contracts/n8n_artifact.py ai/capability-catalog ai/tests/contracts/test_workflow_contracts.py
git commit -m "feat: define n8n artifact boundary"
```

---

### Task 5: JSON Schema Export and Drift Test

**Files:**
- Create: `ai/src/teachonce_ai/contracts/schema_export.py`
- Create: `ai/tests/contracts/test_schema_exports.py`
- Create: `ai/schemas/interaction-packet.schema.json`
- Create: `ai/schemas/process-draft.schema.json`
- Create: `ai/schemas/clarification.schema.json`
- Create: `ai/schemas/workflow-ir.schema.json`
- Create: `ai/schemas/n8n-artifact.schema.json`

**Interfaces:**
- Consumes: five Pydantic root models.
- Produces: `export_schemas(output_dir: Path) -> list[Path]` and deterministic committed JSON Schema files.

- [ ] **Step 1: Write a failing schema drift test**

```python
from pathlib import Path

from teachonce_ai.contracts.schema_export import export_schemas


def test_committed_schemas_match_models(tmp_path: Path):
    generated = export_schemas(tmp_path)
    repository_schemas = Path(__file__).parents[2] / "schemas"
    assert {path.name for path in generated} == {
        "interaction-packet.schema.json",
        "process-draft.schema.json",
        "clarification.schema.json",
        "workflow-ir.schema.json",
        "n8n-artifact.schema.json",
    }
    for generated_path in generated:
        assert generated_path.read_text() == (
            repository_schemas / generated_path.name
        ).read_text()
```

- [ ] **Step 2: Run the drift test to verify it fails**

Run: `pytest ai/tests/contracts/test_schema_exports.py -v`

Expected: collection fails because `schema_export.py` does not exist.

- [ ] **Step 3: Implement deterministic schema export**

```python
import json
from pathlib import Path

from .clarification import ClarificationQuestion
from .interaction_packet import InteractionPacket
from .n8n_artifact import N8nArtifact
from .process_draft import ProcessDraft
from .workflow_ir import WorkflowIR

SCHEMAS = {
    "interaction-packet.schema.json": InteractionPacket,
    "process-draft.schema.json": ProcessDraft,
    "clarification.schema.json": ClarificationQuestion,
    "workflow-ir.schema.json": WorkflowIR,
    "n8n-artifact.schema.json": N8nArtifact,
}


def export_schemas(output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for filename, model in SCHEMAS.items():
        schema = model.model_json_schema(mode="validation")
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://teachonce.dev/schemas/1.0.0/{filename}"
        path = output_dir / filename
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
        paths.append(path)
    return paths


if __name__ == "__main__":
    export_schemas(Path(__file__).parents[3] / "schemas")
```

- [ ] **Step 4: Generate the committed schemas**

Run: `python -m teachonce_ai.contracts.schema_export`

Expected: five JSON files appear in `ai/schemas/`, each with Draft 2020-12 `$schema` and a versioned `$id`.

- [ ] **Step 5: Run drift tests, all contract tests, and lint**

Run: `pytest ai/tests/contracts -v && ruff check ai`

Expected: all tests pass and Ruff reports no errors.

- [ ] **Step 6: Commit generated schemas and exporter**

```bash
git add ai/src/teachonce_ai/contracts/schema_export.py ai/schemas ai/tests/contracts/test_schema_exports.py
git commit -m "feat: publish versioned AI contract schemas"
```

---

### Task 6: Golden Gmail-to-Sheets Fixtures and Cross-Contract Checks

**Files:**
- Create: `ai/fixtures/gmail-to-sheets/interaction-packet.json`
- Create: `ai/fixtures/gmail-to-sheets/expected-process-draft.json`
- Create: `ai/fixtures/gmail-to-sheets/expected-clarification.json`
- Create: `ai/fixtures/gmail-to-sheets/confirmed-answers.json`
- Create: `ai/fixtures/gmail-to-sheets/expected-workflow-ir.json`
- Create: `ai/fixtures/gmail-to-sheets/expected-n8n-artifact.json`
- Create: `ai/tests/contracts/test_golden_fixture.py`

**Interfaces:**
- Consumes: all five contract models and `mvp-capabilities.json`.
- Produces: one contract-compatible fixture chain with stable IDs across every boundary.

- [ ] **Step 1: Define the exact reference fixture semantics**

Use these values in every fixture file:

| Field | Exact value |
|---|---|
| Gmail filter | `from:reports@example.com subject:"Daily Orders" has:attachment filename:csv` |
| Attachment | `daily-orders.csv` |
| CSV columns | `order_id,customer_name,amount` |
| Duplicate key | `order_id` |
| Duplicate behavior | Skip duplicate rows within the file and rows already present in the Sheet |
| Spreadsheet ref | `sheet_daily_orders` |
| Sheet name | `Orders` |
| Approval | Required after preview and before append |
| Error behavior | Stop and notify workflow owner through TeachOnce runtime state |
| Connections | `conn_gmail_test`, `conn_sheets_test` |

Use six phases in this logical order: find email, open email, download attachment, inspect CSV, open target Sheet, append rows. Give each phase revision 1 except `phase_001`, which uses revision 2 and `replacesRevision: 1` to exercise replacement semantics. Use action sequences beginning at 1 within every phase. Deliberately use non-monotonic `observedAt` values across phases so tests prove ordering comes from `sequence`.

- [ ] **Step 2: Write failing fixture-validation tests**

```python
import json
from pathlib import Path

from teachonce_ai.contracts.clarification import ClarificationAnswer, ClarificationQuestion
from teachonce_ai.contracts.interaction_packet import InteractionPacket
from teachonce_ai.contracts.n8n_artifact import N8nArtifact
from teachonce_ai.contracts.process_draft import ProcessDraft
from teachonce_ai.contracts.workflow_ir import WorkflowIR

FIXTURE_DIR = Path(__file__).parents[2] / "fixtures" / "gmail-to-sheets"


def load_json(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text())


def test_all_golden_artifacts_match_contracts():
    InteractionPacket.model_validate(load_json("interaction-packet.json"))
    ProcessDraft.model_validate(load_json("expected-process-draft.json"))
    ClarificationQuestion.model_validate(load_json("expected-clarification.json"))
    answers = load_json("confirmed-answers.json")
    assert [ClarificationAnswer.model_validate(item) for item in answers]
    WorkflowIR.model_validate(load_json("expected-workflow-ir.json"))
    N8nArtifact.model_validate(load_json("expected-n8n-artifact.json"))


def test_evidence_and_question_references_resolve():
    packet = load_json("interaction-packet.json")
    draft = load_json("expected-process-draft.json")
    question = load_json("expected-clarification.json")
    action_ids = {action["actionId"] for action in packet["actions"]}
    assert set(draft["goal"]["evidenceActionIds"]) <= action_ids
    assert set(question["evidenceActionIds"]) <= action_ids
    assert question["key"] in {item["key"] for item in draft["unknowns"]}


def test_workflow_source_chain_resolves():
    draft = load_json("expected-process-draft.json")
    question = load_json("expected-clarification.json")
    answers = load_json("confirmed-answers.json")
    workflow_ir = load_json("expected-workflow-ir.json")
    artifact = load_json("expected-n8n-artifact.json")
    assert workflow_ir["source"]["draftId"] == draft["draftId"]
    assert question["questionId"] in {item["questionId"] for item in answers}
    assert question["questionId"] in workflow_ir["source"]["confirmedQuestionIds"]
    assert artifact["workflowIrRef"] == {
        "workflowId": workflow_ir["workflowId"],
        "revision": workflow_ir["revision"],
    }


def test_ir_uses_only_catalog_capabilities():
    catalog = json.loads(
        (FIXTURE_DIR.parents[1] / "capability-catalog" / "mvp-capabilities.json").read_text()
    )
    workflow_ir = load_json("expected-workflow-ir.json")
    allowed = {item["id"] for item in catalog["capabilities"]}
    used = {workflow_ir["trigger"]["capability"]}
    used.update(step["capability"] for step in workflow_ir["steps"])
    assert used <= allowed


def test_unbound_profile_keeps_artifact_non_importable():
    catalog = json.loads(
        (FIXTURE_DIR.parents[1] / "capability-catalog" / "mvp-capabilities.json").read_text()
    )
    artifact = load_json("expected-n8n-artifact.json")
    profile = catalog["compatibilityProfiles"][artifact["target"]["compatibilityProfile"]]
    assert profile["status"] == "requires_runtime_version_binding"
    assert not any([
        artifact["validation"]["schemaValid"],
        artifact["validation"]["graphValid"],
        artifact["validation"]["capabilitiesValid"],
    ])
    assert "COMPATIBILITY_PROFILE_NOT_BOUND" in artifact["validation"]["warnings"]


def test_phase_order_ignores_observation_time():
    packet = InteractionPacket.model_validate(load_json("interaction-packet.json"))
    assert [phase.sequence for phase in packet.recording_phases] == [1, 2, 3, 4, 5, 6]
    observed = [action.observed_at for action in packet.actions]
    assert observed != sorted(observed)
```

- [ ] **Step 3: Run the fixture tests to verify they fail**

Run: `pytest ai/tests/contracts/test_golden_fixture.py -v`

Expected: tests fail because the six fixture files do not exist.

- [ ] **Step 4: Create the six fixture files**

Use the IDs below without variation so cross-file references stay stable:

```text
packet: pkt_gmail_sheets_001
session: ses_gmail_sheets_001
phases: phase_001 through phase_006
actions: act_001 through act_012
captures: cap_001 through cap_006
draft: draft_gmail_sheets_001 revision 1
question: q_gmail_trigger_filter_001
workflow: wf_gmail_sheets_001 revision 1
compiler: 0.1.0
catalog: 0.1.0
profile: mvp-gmail-sheets-v1
```

The expected Process Draft must contain one blocking unknown with key `gmail_trigger_filter`; the clarification file resolves that key; confirmed answers must identify `q_gmail_trigger_filter_001`; Workflow IR must include all six catalog capabilities, with `approval.request` as an ancestor of `google_sheets.append_rows`. The n8n Artifact remains non-importable in this foundation plan: set all three validation booleans to `false`, set `bindingsRequired` to both connection slots, and add warning `COMPATIBILITY_PROFILE_NOT_BOUND`. The later compiler plan replaces this fixture in the same commit that activates the pinned compatibility profile.

- [ ] **Step 5: Run fixture and full contract tests**

Run: `pytest ai/tests/contracts -v && ruff check ai`

Expected: all tests pass and Ruff reports no errors.

- [ ] **Step 6: Commit golden fixtures**

```bash
git add ai/fixtures ai/tests/contracts/test_golden_fixture.py
git commit -m "test: add Gmail to Sheets contract fixtures"
```

---

### Task 7: Contract Documentation and Consumer Verification

**Files:**
- Create: `ai/README.md`
- Modify: `.gitignore`
- Modify: `ai/tests/contracts/test_schema_exports.py`

**Interfaces:**
- Consumes: all contract files, fixtures, and validation commands.
- Produces: documented consumer rules and one reproducible verification command for CI and local development.

- [ ] **Step 1: Add a failing JSON Schema consumer test**

```python
import json
from pathlib import Path

from jsonschema import Draft202012Validator


def test_backend_fixture_validates_with_exported_json_schema():
    ai_root = Path(__file__).parents[2]
    schema = json.loads((ai_root / "schemas" / "interaction-packet.schema.json").read_text())
    fixture = json.loads(
        (ai_root / "fixtures" / "gmail-to-sheets" / "interaction-packet.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(fixture)
```

- [ ] **Step 2: Run the JSON Schema consumer test**

Run: `pytest ai/tests/contracts/test_schema_exports.py::test_backend_fixture_validates_with_exported_json_schema -v`

Expected: PASS if generated schemas preserve aliases; FAIL indicates schema export or fixture keys must be corrected before documentation.

- [ ] **Step 3: Document contract usage**

Create `ai/README.md` with these sections and commands:

````markdown
# TeachOnce AI Contracts

This directory contains the versioned contracts shared by Backend, Frontend, and AI.

## Contract boundaries

- Backend sends `Structured Interaction Packet v1`.
- AI returns `Process Draft v1`, `Clarification Question v1`, `Workflow IR v1`, and `n8n Artifact v1`.
- JSON Schema validates transport shape. Python models additionally validate cross-field semantics.

## Ordering

Use `sequence` for logical order. Treat `observedAt` only as evidence metadata. An action must reference the active `phaseId` and `phaseRevision`.

## Privacy

Do not send raw rrweb, Base64 screenshots, credentials, or unapproved input values to AI. Evidence uses authorized object references.

## Verify

```bash
python3.12 -m pip install -e './ai[test]'
python -m teachonce_ai.contracts.schema_export
pytest ai/tests/contracts -v
ruff check ai
git diff --exit-code -- ai/schemas
```

## Changing a contract

Update the Pydantic model, regenerate JSON Schema, update the golden fixtures, and run the full verification command. Compatible additions increment the minor version. Breaking changes increment the major version and require coordinated consumer migration.
````

- [ ] **Step 4: Ignore visual companion state**

Add this exact repository-root ignore rule:

```gitignore
.superpowers/
```

- [ ] **Step 5: Run final foundation verification**

Run: `python -m teachonce_ai.contracts.schema_export && pytest ai/tests/contracts -v && ruff check ai && git diff --exit-code -- ai/schemas && git diff --check`

Expected: schema generation creates no diff, all tests pass, Ruff reports no errors, and Git reports no whitespace errors.

- [ ] **Step 6: Confirm only intended files changed**

Run: `git status --short`

Expected: only `ai/`, `.gitignore`, and this plan's already tracked documentation context appear; no credentials, screenshots, `.env`, or `.superpowers/` files appear.

- [ ] **Step 7: Commit documentation and ignore rule**

```bash
git add ai/README.md ai/tests/contracts/test_schema_exports.py .gitignore
git commit -m "docs: document shared AI contracts"
```

---

## Completion Gate

Run the complete evidence command from repository root:

```bash
python -m teachonce_ai.contracts.schema_export \
  && pytest ai/tests/contracts -v \
  && ruff check ai \
  && git diff --exit-code -- ai/schemas \
  && git diff --check
```

The contract-foundation milestone is complete only when:

- all five committed schemas match generated output;
- all six golden fixture files validate;
- all evidence, question, draft, IR, and artifact references resolve;
- phase revision and sequence tests pass;
- secret-bearing values are rejected;
- write steps without an approval ancestor are rejected;
- the compatibility profile remains explicitly gated until concrete n8n versions are pinned;
- Frontend and Backend reviewers approve the exported schemas and fixture packet.

## Follow-up Plans

After this plan is merged, create and execute these plans in order:

1. Process Understanding: provider abstraction, evidence selection, Process Draft generation, clarification logic, and golden evaluations.
2. Workflow IR and Compiler: confirmed answers, capability typing, pinned n8n profile, deterministic adapters, and importable artifact fixture.
3. Runtime Integration: Backend asynchronous job lifecycle, credential binding, n8n import, test execution, approval, and three-run E2E verification.
