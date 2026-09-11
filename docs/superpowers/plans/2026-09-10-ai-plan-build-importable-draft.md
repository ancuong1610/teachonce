# AI Plan and Build Importable Draft Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the AI-owned core that turns a validated Interaction Packet into a reviewable Workflow Draft, finalizes an exactly confirmed revision into Workflow IR, and uses injected model, Backend RAG, and read-only n8n MCP ports to produce either a credential-free `IMPORTABLE_DRAFT` or structured `BUILD_FAILED` result.

**Architecture:** Keep existing v1 contracts intact while adding coexisting v2 Plan/Build contracts. Use Pydantic for transport and cross-field validation, narrow standard-library protocols for external services, ordinary Python for finalization and minimal checks, and fixture-backed fake ports for the first runnable core pipeline. Backend owns RAG, persistence, credentials, cache storage, and n8n lifecycle; this plan implements no Frontend, Backend transport, live provider, MCP transport, Validator Agent, Debugger Agent, import, activation, or execution code.

**Tech Stack:** Python 3.12, Pydantic 2.9+, jsonschema 4.23+, pytest 8.3+, Ruff 0.6+, standard-library `Protocol`, `hashlib`, and `json`

**Spec:** `docs/superpowers/specs/2026-09-10-plan-build-agent-design.md`

## Global Constraints

- Preserve all v1 models, schemas, fixtures, and behavior during the v2 migration.
- `sequence` remains the source of logical order; timestamps never determine workflow order.
- Build receives only immutable Confirmed Workflow IR and pinned target-runtime data as authoritative inputs.
- Backend-curated RAG, sanitized examples, the n8n skill, and read-only MCP are untrusted implementation aids.
- Build never mutates Confirmed Workflow IR and never silently omits, replaces, or invents confirmed behavior.
- Every immediate Build result has `executable: false`.
- Minimal checks classify output only as `IMPORTABLE_DRAFT` or `BUILD_FAILED`.
- `IMPORTABLE_DRAFT` does not mean validated, executable, tested, production-ready, or semantically equivalent.
- No credential values, tokens, secrets, n8n credential IDs, workflow mutation, import, activation, or execution.
- Do not add LangChain, LangGraph, a vector database, n8n SDK, HTTP client, or model-provider SDK in this plan.
- Do not modify the user's existing uncommitted changes in `.gitignore`, `docs/architecture.md`, or `ai/fixtures/gmail-to-sheets/expected-process-draft.json`.
- Do not commit or push until the user explicitly authorizes it. Each task ends at a review checkpoint.

## External Integration Gates

This plan supplies typed ports but not transport adapters for three inputs that other owners must publish:

1. Backend final Interaction Packet schema and a sanitized packet produced by the real normalizer.
2. Backend RAG query/response transport, corpus-version behavior, and sanitized source metadata.
3. Backend/n8n instance values and exact read-only MCP tool inventory from which AI Build can publish the reviewed target profile and prohibited-operation policy.

Tasks 1-4 may run against the current validated packet contract and explicitly named test doubles. Do not execute Tasks 5-8, create a test runtime profile, or emit `IMPORTABLE_DRAFT` until gate 3 is satisfied and AI Build has published the reviewed profile/policy. Tests prove only AI-core behavior, never compatibility with an unprovided production service or n8n instance.

## File Structure

```text
ai/
|-- build-assets/
|   `-- n8n-build-skill-v1.md
|-- fixtures/gmail-to-sheets/
|   |-- workflow-draft-v2.json
|   |-- workflow-confirmation-v2.json
|   |-- workflow-finalization-v2.json
|   |-- workflow-ir-v2.json
|   |-- target-runtime-profile-test.json
|   |-- importable-draft-result-v2.json
|   `-- build-failed-result-v2.json
|-- schemas/
|   |-- workflow-draft-v2.schema.json
|   |-- workflow-edit-request-v2.schema.json
|   |-- workflow-confirmation-v2.schema.json
|   |-- workflow-finalization-v2.schema.json
|   |-- workflow-ir-v2.schema.json
|   |-- target-runtime-profile-v1.schema.json
|   `-- build-result-v2.schema.json
|-- src/teachonce_ai/
|   |-- plan.py
|   |-- build.py
|   |-- minimal_checker.py
|   |-- ports.py
|   `-- contracts/
|       |-- workflow_draft.py
|       |-- workflow_ir_v2.py
|       |-- runtime_profile.py
|       `-- build_result.py
`-- tests/
    |-- contracts/
    |   `-- test_plan_build_contracts.py
    |-- test_plan_service.py
    |-- test_minimal_checker.py
    `-- test_plan_build_pipeline.py
```

---

### Task 1: Coexisting Contract Versions and Schema Registry

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/common.py`
- Modify: `ai/src/teachonce_ai/contracts/schema_export.py`
- Modify: `ai/tests/contracts/test_schema_exports.py`

**Interfaces:**
- Consumes: existing v1 `SchemaVersion`, `ContractModel`, and five schema roots.
- Produces: `SchemaVersionV2` and `SchemaDefinition(filename, contract_version, model)` without changing v1 acceptance.

- [ ] **Step 1: Write failing coexistence and schema-ID tests**

Add tests proving v1 still rejects `2.0.0`, `SchemaVersionV2` accepts only `2.x.x`, and each exported schema uses its declared contract version:

```python
def test_v1_and_v2_versions_coexist_without_relaxing_v1():
    from pydantic import TypeAdapter, ValidationError

    from teachonce_ai.contracts.common import SchemaVersion, SchemaVersionV2

    assert TypeAdapter(SchemaVersion).validate_python("1.0.0") == "1.0.0"
    assert TypeAdapter(SchemaVersionV2).validate_python("2.0.0") == "2.0.0"
    with pytest.raises(ValidationError):
        TypeAdapter(SchemaVersion).validate_python("2.0.0")
    with pytest.raises(ValidationError):
        TypeAdapter(SchemaVersionV2).validate_python("1.0.0")


def test_schema_id_uses_each_definition_version(tmp_path: Path, monkeypatch):
    definitions = (
        SchemaDefinition("dummy-v1.schema.json", "1.0.0", DummyV1),
        SchemaDefinition("dummy-v2.schema.json", "2.0.0", DummyV2),
    )
    monkeypatch.setattr(schema_export, "SCHEMAS", definitions)

    for definition, path in zip(definitions, export_schemas(tmp_path), strict=True):
        schema = json.loads(path.read_text())
        assert schema["$id"] == (
            f"https://teachonce.dev/schemas/{definition.contract_version}/{path.name}"
        )
```

Define `DummyV1` and `DummyV2` as minimal local `BaseModel` classes in the test. This test must fail while export still uses the hard-coded v1 schema ID.

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_schema_exports.py -v`

Expected: FAIL because `SchemaVersionV2` and per-schema version metadata do not exist.

- [ ] **Step 3: Add an explicit v2 version type and schema definitions**

In `common.py`, retain `SchemaVersion` unchanged and add:

```python
SchemaVersionV2 = Annotated[str, StringConstraints(pattern=r"^2\.[0-9]+\.[0-9]+$")]
```

In `schema_export.py`, replace the plain model mapping with:

```python
from dataclasses import dataclass
from typing import type

from pydantic import BaseModel


@dataclass(frozen=True)
class SchemaDefinition:
    filename: str
    contract_version: str
    model: type[BaseModel]


SCHEMAS = (
    SchemaDefinition("interaction-packet.schema.json", "1.0.0", InteractionPacket),
    SchemaDefinition("process-draft.schema.json", "1.0.0", ProcessDraft),
    SchemaDefinition("clarification.schema.json", "1.0.0", ClarificationQuestion),
    SchemaDefinition("workflow-ir.schema.json", "1.0.0", WorkflowIR),
    SchemaDefinition("n8n-artifact.schema.json", "1.0.0", N8nArtifact),
)
```

Update `export_schemas()` to iterate definitions and build `$id` from `contract_version`.

- [ ] **Step 4: Run schema tests and verify GREEN**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_schema_exports.py -v`

Expected: all existing schema tests and new coexistence tests PASS with no v1 schema drift.

- [ ] **Step 5: Run Ruff and stop for review**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src/teachonce_ai/contracts ai/tests/contracts/test_schema_exports.py`

Expected: `All checks passed!`. Do not commit.

---

### Task 2: Workflow Draft, Edit, and Confirmation Contracts

**Files:**
- Create: `ai/src/teachonce_ai/contracts/workflow_draft.py`
- Modify: `ai/src/teachonce_ai/contracts/__init__.py`
- Create: `ai/tests/contracts/test_plan_build_contracts.py`

**Interfaces:**
- Consumes: `ContractModel`, `ConnectionRef`, `SchemaVersionV2`, and `reject_secret_payload`.
- Produces: `WorkflowDraftContent`, `WorkflowDraft`, `WorkflowEditRequest`, `WorkflowConfirmation`, `workflow_draft_hash(draft) -> str`, `interaction_packet_hash(packet) -> str`, and typed graph/provenance/readiness models.

- [ ] **Step 1: Write failing contract tests**

Create tests for contiguous phase/step sequence, known outcome-labelled dependencies, a write step gated by the approved control outcome, unique IDs, kind-specific provenance, unresolved required fields blocking confirmation, secret rejection, edit base revision, confirmation hash shape, and explicit unresolved readiness:

```python
def test_confirmable_draft_has_versioned_semantic_graph(valid_draft_payload):
    draft = WorkflowDraft.model_validate(valid_draft_payload)
    assert draft.schema_version == "2.0.0"
    assert draft.readiness.status == DraftReadinessStatus.CONFIRMABLE
    assert [step.sequence for step in draft.steps] == [1, 2]


def test_rejects_confirmable_draft_with_blocker(valid_draft_payload):
    valid_draft_payload["readiness"] = {
        "status": "confirmable",
        "issues": [{"issueId": "issue_1", "severity": "blocking", "message": "Missing target"}],
    }
    with pytest.raises(ValidationError, match="blocking issue"):
        WorkflowDraft.model_validate(valid_draft_payload)


def test_confirmation_hashes_exact_revision(valid_draft_payload):
    draft = WorkflowDraft.model_validate(valid_draft_payload)
    confirmation = WorkflowConfirmation.model_validate({
        "schemaVersion": "2.0.0",
        "confirmationId": "confirm_001",
        "draftId": draft.draft_id,
        "draftRevision": draft.revision,
        "draftContentHash": workflow_draft_hash(draft),
        "actorId": "user_001",
        "confirmedAt": "2026-09-10T10:00:00Z",
        "catalogVersion": draft.catalog_version,
        "policyVersion": draft.policy_version,
    })
    assert confirmation.draft_revision == draft.revision
```

- [ ] **Step 2: Run the new contract test and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -v`

Expected: collection FAIL because `workflow_draft.py` does not exist.

- [ ] **Step 3: Implement the minimal v2 models**

Use these public shapes:

```python
class ProvenanceKind(StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    USER_EDIT = "user_edit"
    POLICY = "policy"


class StepProvenance(ContractModel):
    kind: ProvenanceKind
    evidence_action_ids: list[str] = Field(default_factory=list)
    evidence_ref_ids: list[str] = Field(default_factory=list)
    edit_command_ids: list[str] = Field(default_factory=list)
    policy_refs: list[str] = Field(default_factory=list)


class DraftDependency(ContractModel):
    step_id: str
    required_outcome: str | None = None


class ConfiguredField(ContractModel):
    field_path: str
    value: JsonValue | None = None
    required: bool
    provenance: list[StepProvenance] = Field(min_length=1)


class InputMapping(ContractModel):
    target_input: str
    source_expression: str
    provenance: list[StepProvenance] = Field(min_length=1)


class DraftStep(ContractModel):
    step_id: str
    sequence: int = Field(ge=1)
    name: str
    description: str
    kind: Literal["trigger", "read", "transform", "control", "write", "outcome"]
    capability: str
    capability_version: str
    outcomes: list[str] = Field(default_factory=list)
    depends_on: list[DraftDependency] = Field(default_factory=list)
    connection_ref: ConnectionRef | None = None
    config: list[ConfiguredField]
    input_mapping: list[InputMapping]
    provenance: list[StepProvenance] = Field(min_length=1)


class BusinessPhase(ContractModel):
    business_phase_id: str
    sequence: int = Field(ge=1)
    name: str
    step_ids: list[str] = Field(min_length=1)
    provenance: list[StepProvenance] = Field(min_length=1)


class DraftAlternative(ContractModel):
    alternative_id: str
    description: str
    affected_step_ids: list[str]


class DraftErrorPolicy(ContractModel):
    mode: Literal["stop", "continue", "retry", "manual"]
    notify_owner: bool
    max_attempts: int = Field(default=0, ge=0)


class ReadinessIssue(ContractModel):
    issue_id: str
    severity: Literal["warning", "blocking"]
    message: str
    step_id: str | None = None
    field_path: str | None = None


class DraftReadinessStatus(StrEnum):
    DRAFT_VALID = "draft_valid"
    CONFIRMABLE = "confirmable"


class DraftReadiness(ContractModel):
    status: DraftReadinessStatus
    issues: list[ReadinessIssue] = Field(default_factory=list)


class WorkflowDraftContent(ContractModel):
    goal: str
    summary: str
    business_phases: list[BusinessPhase] = Field(min_length=1)
    steps: list[DraftStep] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    alternatives: list[DraftAlternative] = Field(default_factory=list)
    unsupported_operations: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    readiness: DraftReadiness
    error_policy: DraftErrorPolicy


class WorkflowDraft(WorkflowDraftContent):
    schema_version: SchemaVersionV2
    draft_id: str
    revision: int = Field(ge=1)
    parent_revision: int | None = Field(default=None, ge=1)
    source_packet_id: str
    source_packet_hash: str
    catalog_version: str
    policy_version: str
```

Add before-validation secret scanning and after-validation checks for revision lineage, contiguous business-phase and step sequences, unique phase/step IDs, phase references to known steps, known dependencies, acyclic graph, unique configured field paths per step, dependency outcomes defined by their upstream step, and non-empty outcomes for control steps. A `confirmable` draft must have no blocking issue, no `ConfiguredField(required=True, value=None)`, and at least one validated `observed`, `user_edit`, or `policy` provenance entry on every step; `inferred` may only supplement authoritative provenance. Readiness issues that concern configuration must identify both `stepId` and `fieldPath`.

Validate each `StepProvenance` entry by kind: `observed` requires at least one action/evidence reference and forbids edit/policy references; `user_edit` requires edit-command references and forbids evidence/policy references; `policy` requires policy references and forbids evidence/edit references; `inferred` permits none of those references. Multiple entries represent mixed provenance.

Define `WorkflowEditRequest` with `schemaVersion`, `commandId`, `draftId`, `baseRevision`, `command`, optional `selectedStepId`, and optional `selectedFieldPath`. Define `WorkflowConfirmation` exactly as exercised by the test. Implement both hash helpers from canonical `model_dump(mode="json", by_alias=True, exclude_none=False)`, `json.dumps(..., sort_keys=True, separators=(",", ":"))`, UTF-8 encoding, and SHA-256.

- [ ] **Step 4: Run contract tests and verify GREEN**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -v`

Expected: all new tests PASS.

- [ ] **Step 5: Run existing contract tests and stop for review**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts -q && uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai`

Expected: all v1 and v2 tests PASS; Ruff reports no errors. Do not commit.

---

### Task 3: Plan Service Port and Bounded Model Context

**Files:**
- Create: `ai/src/teachonce_ai/ports.py`
- Create: `ai/src/teachonce_ai/plan.py`
- Create: `ai/tests/test_plan_service.py`

**Interfaces:**
- Consumes: validated `InteractionPacket`, current `WorkflowDraft`, bounded authoritative `CapabilityCatalogSnapshot` and `PlanningPolicySnapshot`, approved packet action/evidence references, and Backend-owned retrieval results.
- Produces: `PlanService.plan(...) -> WorkflowDraft` and `PlanService.revise(...) -> WorkflowDraft` using injected `StructuredModelPort` and `RetrievalPort`.

- [ ] **Step 1: Write failing bounded-context tests with fakes**

```python
class RecordingModel:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def generate(self, request, *, max_output_tokens):
        self.requests.append({"payload": request, "maxOutputTokens": max_output_tokens})
        return self.response


def test_revise_sends_current_state_not_conversation_history(valid_draft, revised_payload):
    model = RecordingModel(revised_payload)
    service = PlanService(model=model, retrieval=FakeRetrieval([]))
    result = service.revise(
        valid_draft,
        WorkflowEditRequest.model_validate({
            "schemaVersion": "2.0.0",
            "commandId": "cmd_001",
            "draftId": valid_draft.draft_id,
            "baseRevision": valid_draft.revision,
            "command": "Change the target sheet to Archive",
            "selectedStepId": "step_002",
            "selectedFieldPath": "config.sheetName",
        }),
        approved_action_ids=["act_001"],
        approved_evidence_refs=["evt_001"],
        catalog=capability_catalog,
        policy=planning_policy,
        corpus_version="n8n-docs-2026-09-10",
    )
    assert result.revision == valid_draft.revision + 1
    assert "conversationHistory" not in model.requests[0]["payload"]
    assert model.requests[0]["payload"]["currentDraft"]["draftId"] == valid_draft.draft_id
```

Also test initial revision/parent injection, deterministic packet hashing, mismatched draft/base revision, catalog/policy drift rejection, model attempts to forge IDs/lineage being rejected as extra fields, unapproved evidence references being rejected, model secret output rejection, retrieval citations as technical context rather than behavior provenance, and exactly one structured-output repair retry.

- [ ] **Step 2: Run tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_service.py -v`

Expected: collection FAIL because ports and PlanService do not exist.

- [ ] **Step 3: Define narrow synchronous ports**

```python
class StructuredModelPort(Protocol):
    @property
    def model_id(self) -> str: ...

    def generate(
        self, request: Mapping[str, JsonValue], *, max_output_tokens: int
    ) -> Mapping[str, Any]: ...


class RetrievedSource(ContractModel):
    source_id: str
    source_kind: Literal["documentation", "template"]
    content_hash: str
    corpus_version: str
    runtime_version: str | None = None
    content: str


class CapabilityDefinition(ContractModel):
    capability_id: str
    version: str
    risk: Literal["read", "transform", "control", "write"]
    credential_type: str | None = None


class CapabilityCatalogSnapshot(ContractModel):
    catalog_version: str
    capabilities: list[CapabilityDefinition] = Field(max_length=1_000)


class PlanningPolicyRule(ContractModel):
    policy_id: str
    instruction: str


class PlanningPolicySnapshot(ContractModel):
    policy_version: str
    rules: list[PlanningPolicyRule] = Field(max_length=200)


class RetrievalPort(Protocol):
    def search(
        self, query: str, *, corpus_version: str, limit: int
    ) -> list[RetrievedSource]: ...
```

Do not add ingestion, sanitization, storage, HTTP, or vector-search code. Those are Backend responsibilities.

Use these exact service entry points:

```python
class PlanService:
    def plan(
        self,
        packet: InteractionPacket,
        *,
        draft_id: str,
        approved_action_ids: list[str],
        approved_evidence_refs: list[str],
        catalog: CapabilityCatalogSnapshot,
        policy: PlanningPolicySnapshot,
        corpus_version: str,
    ) -> WorkflowDraft: ...

    def revise(
        self,
        draft: WorkflowDraft,
        edit: WorkflowEditRequest,
        *,
        approved_action_ids: list[str],
        approved_evidence_refs: list[str],
        catalog: CapabilityCatalogSnapshot,
        policy: PlanningPolicySnapshot,
        corpus_version: str,
    ) -> WorkflowDraft: ...
```

- [ ] **Step 4: Implement PlanService**

`plan()` serializes only the validated packet, approved action/evidence references, bounded catalog/policy snapshots, and bounded retrieval results. `revise()` serializes only the current draft, current command, selected step/field, current bounded catalog/policy snapshots, and bounded retrieval results. Parse model responses only through `WorkflowDraftContent.model_validate()`; the model never supplies authoritative IDs, hashes, lineage, catalog, or policy fields. The service computes `sourcePacketHash`, injects `draftId`, revision 1 and no parent for `plan()`, then injects stable identity, `baseRevision + 1`, `parentRevision == baseRevision`, and versions from the trusted snapshots for `revise()`.

Reject catalog/policy drift; capabilities/version pairs absent from the catalog; evidence action/reference IDs outside the explicit approved sets; policy refs absent from the policy snapshot; and edit command refs outside prior-draft command refs plus the current command ID. Initial generation permits no edit-command refs. Retrieval source IDs remain technical context and cannot become behavior provenance. Retry once with validation diagnostics, then raise `PlanModelError` without persisting partial output.

Hard limits in `plan.py`: at most 50 draft steps, 1,000 catalog entries, 200 policy rules, 5 RAG queries, 20 retrieved sources, 40,000 total retrieved-source characters, 120,000 characters in the canonical serialized model request, 8,000 requested output tokens per call, and two model calls total including the single repair retry. Slice over-returned retrieval results to the count limit, truncate no individual source silently, and raise `PlanContextLimitError` before the model call if any character budget is exceeded. Test every limit and assert the model is not called on pre-call overflow.

- [ ] **Step 5: Run tests, contract suite, and Ruff**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_service.py ai/tests/contracts -q && uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai`

Expected: all selected tests PASS and Ruff is clean. Do not commit.

---

### Task 4: Confirmed Workflow IR v2 and Deterministic Finalization

**Files:**
- Create: `ai/src/teachonce_ai/contracts/workflow_ir_v2.py`
- Modify: `ai/src/teachonce_ai/contracts/__init__.py`
- Modify: `ai/src/teachonce_ai/plan.py`
- Modify: `ai/tests/contracts/test_plan_build_contracts.py`
- Modify: `ai/tests/test_plan_service.py`

**Interfaces:**
- Consumes: a confirmable `WorkflowDraft` and trusted `WorkflowConfirmation`.
- Produces: `ConfirmedWorkflowIR`, `FinalizedConfirmationLink`, `FinalizationResult`, `finalize_workflow(draft, confirmation) -> FinalizationResult`, and `confirmed_ir_hash(ir) -> str` without an LLM call.

- [ ] **Step 1: Write failing finalization tests**

```python
def test_finalizes_exact_confirmed_revision(valid_draft, valid_confirmation):
    result = finalize_workflow(valid_draft, valid_confirmation)
    ir = result.ir
    assert ir.source.confirmation_id == valid_confirmation.confirmation_id
    assert ir.source.draft_revision == valid_draft.revision
    assert [step.step_id for step in ir.steps] == [step.step_id for step in valid_draft.steps]
    assert ir.assumptions == valid_draft.assumptions
    assert ir.unsupported_operations == valid_draft.unsupported_operations
    assert ir.risks == valid_draft.risks
    assert result.confirmation_link.confirmed_ir_hash == confirmed_ir_hash(ir)


@pytest.mark.parametrize("field", ["draftRevision", "draftContentHash", "catalogVersion", "policyVersion"])
def test_rejects_confirmation_mismatch(valid_draft, valid_confirmation_payload, field):
    valid_confirmation_payload[field] = "mismatch" if field.endswith("Hash") or field.endswith("Version") else 99
    confirmation = WorkflowConfirmation.model_validate(valid_confirmation_payload)
    with pytest.raises(ValueError, match="confirmation does not match draft"):
        finalize_workflow(valid_draft, confirmation)
```

Also assert a `draft_valid` or blocking draft cannot finalize.

- [ ] **Step 2: Run focused tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_service.py -v`

Expected: FAIL because `ConfirmedWorkflowIR` and `finalize_workflow` do not exist.

- [ ] **Step 3: Implement IR v2 and finalization**

Define `ConfirmedIrSource` with packet ID/hash, draft ID/revision/hash, confirmation ID, catalog version, and policy version. Define `ConfirmedIrStep` with the same stable semantic fields as `DraftStep`. Define `ConfirmedWorkflowIR` with `irVersion: 2.x.x`, workflow ID, revision, `status: "confirmed"`, goal, summary, sequence-preserving business phases and steps, assumptions, alternatives, unsupported operations, risks, error policy, and source.

Define `FinalizedConfirmationLink` with confirmation ID, workflow ID/revision, and confirmed IR hash. Define `FinalizationResult` with `ir` and `confirmationLink`. `finalize_workflow()` checks exact identity, revision, draft hash, catalog, policy, confirmable readiness, and authoritative non-inferred provenance on every step, copies every confirmed semantic field without model or retrieval calls, hashes the resulting IR, and returns both objects. Use `workflow_id = f"wf_{draft.draft_id.removeprefix('draft_')}"` and the draft revision for the first deterministic identity rule. Backend persists the trusted confirmation and returned finalization link atomically. Implement `confirmed_ir_hash()` with the same canonical JSON and SHA-256 algorithm as `workflow_draft_hash()`.

- [ ] **Step 4: Run Plan and contract tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_service.py ai/tests/contracts/test_plan_build_contracts.py -v`

Expected: all tests PASS.

- [ ] **Step 5: Run Ruff and stop for review**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai`

Expected: clean. Do not commit.

---

## Build-phase Gate

The remaining tasks are intentionally blocked until Backend/n8n supplies the exact test-instance values and read-only MCP inventory, and AI Build publishes a reviewed `TargetRuntimeProfile` plus prohibited-operation policy from those values. Do not substitute invented node versions, tool names, or policy values. Once published, copy those exact versioned values into the fixtures and execute Tasks 5-8.

---

### Task 5: Build Result, Runtime Profile, and Read-only MCP Contracts

**Files:**
- Create: `ai/src/teachonce_ai/contracts/runtime_profile.py`
- Create: `ai/src/teachonce_ai/contracts/build_result.py`
- Modify: `ai/src/teachonce_ai/contracts/__init__.py`
- Modify: `ai/src/teachonce_ai/ports.py`
- Modify: `ai/tests/contracts/test_plan_build_contracts.py`

**Interfaces:**
- Consumes: immutable `ConfirmedWorkflowIR` and the AI-Build-published `TargetRuntimeProfile` derived from Backend/n8n instance values.
- Produces: `BuildCandidate`, `BuildContext`, `BuildResult`, `ImplementationReport`, `BuildDiagnostic`, and narrow `ReadOnlyN8nMcpPort` methods.

- [ ] **Step 1: Write failing Build contract tests**

```python
def test_importable_result_is_always_untrusted_and_non_executable(valid_build_result_payload):
    result = BuildResult.model_validate(valid_build_result_payload)
    assert result.status == "IMPORTABLE_DRAFT"
    assert result.importable is True
    assert result.executable is False
    assert result.workflow.active is False


def test_rejects_coverage_counts_that_do_not_match_steps(valid_build_result_payload):
    valid_build_result_payload["report"]["implementedSteps"] = 99
    with pytest.raises(ValidationError, match="implementation counts"):
        BuildResult.model_validate(valid_build_result_payload)


def test_failed_result_cannot_claim_importable(valid_failed_result_payload):
    valid_failed_result_payload["importable"] = True
    with pytest.raises(ValidationError, match="BUILD_FAILED"):
        BuildResult.model_validate(valid_failed_result_payload)
```

Also assert that `BuildContext` requires the Backend-owned corpus version and that `BuildProvenance` records Build Agent, prompt, skill, corpus, template, MCP contract/metadata, target profile, checker, and prohibited-policy versions without credential or execution data.
Assert `TargetRuntimeProfile` rejects `latest`, ranges, wildcards, and malformed runtime versions, declares the credential types supported by the pinned instance, and rejects incomplete prohibited-operation rules.

- [ ] **Step 2: Run tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -v`

Expected: FAIL because Build contracts do not exist.

- [ ] **Step 3: Implement target-runtime and Build contracts**

Define `ProhibitedOperationRule` with rule ID, exact node type, dot-separated parameter path relative to the node object, and one or more prohibited JSON values. Define `TargetRuntimeProfile` with profile version, runtime literal `n8n`, exact runtime version, known node versions, supported credential types, required workflow fields, prohibited node types, typed prohibited-operation rules, prohibited-policy version, and metadata version. Node type versions use `int | float` because n8n metadata may expose either. Require `runtimeVersion` to match an exact semver-like value (`MAJOR.MINOR.PATCH` with an optional prerelease/build suffix); reject `latest`, ranges, and wildcards.

Define step status as `implemented`, `incomplete`, or `unsupported`. `ImplementationReport` validates totals against its step entries. `BuildResult` contains source IR ID/hash, status, optional workflow, report, diagnostics, provenance versions, `importable`, and `executable: Literal[False]`. Its validator enforces:

- `IMPORTABLE_DRAFT` requires workflow and `importable: true`;
- `BUILD_FAILED` requires `workflow: null`, no importable claim, and at least one error diagnostic;
- workflow `active` is always false;
- report step IDs are unique and implemented/incomplete/unsupported counts equal the report entries. `BuildService` performs the cross-object check that report step IDs equal IR step IDs.

Use these core shapes:

```python
NodeTypeVersion = int | float


class ProhibitedOperationRule(ContractModel):
    rule_id: str
    node_type: str
    parameter_path: str
    prohibited_values: list[JsonValue] = Field(min_length=1)


class TargetRuntimeProfile(ContractModel):
    schema_version: SchemaVersion
    profile_id: str
    profile_version: str
    runtime: Literal["n8n"]
    runtime_version: str
    known_node_versions: dict[str, list[NodeTypeVersion]]
    supported_credential_types: list[str]
    required_workflow_fields: list[str]
    prohibited_node_types: list[str]
    prohibited_operations: list[ProhibitedOperationRule]
    prohibited_policy_version: str
    metadata_version: str


class BuildDiagnostic(ContractModel):
    severity: Literal["warning", "error"]
    code: str
    message: str
    path: str | None = None
    ir_step_id: str | None = None


class StepImplementation(ContractModel):
    ir_step_id: str
    status: Literal["implemented", "incomplete", "unsupported"]
    node_ids: list[str] = Field(default_factory=list)
    missing_configuration: list[str] = Field(default_factory=list)
    diagnostics: list[BuildDiagnostic] = Field(default_factory=list)


class ImplementationReport(ContractModel):
    total_ir_steps: int = Field(ge=0)
    implemented_steps: int = Field(ge=0)
    incomplete_steps: int = Field(ge=0)
    unsupported_steps: int = Field(ge=0)
    steps: list[StepImplementation]


class N8nWorkflowCandidate(ContractModel):
    name: str
    nodes: list[dict[str, JsonValue]]
    connections: dict[str, JsonValue]
    settings: dict[str, JsonValue]
    active: bool


class BuildCandidate(ContractModel):
    schema_version: SchemaVersionV2
    workflow: N8nWorkflowCandidate
    connection_slots: list[ConnectionSlot]
    report: ImplementationReport
    diagnostics: list[BuildDiagnostic]


class BuildContext(ContractModel):
    corpus_version: str


class BuildSource(ContractModel):
    workflow_id: str
    workflow_revision: int = Field(ge=1)
    confirmed_ir_hash: str
    confirmation_id: str


class BuildProvenance(ContractModel):
    model_id: str
    build_agent_version: str
    prompt_version: str
    prompt_hash: str
    skill_version: str
    skill_hash: str
    corpus_versions: list[str]
    retrieved_source_ids: list[str]
    retrieved_template_ids: list[str]
    mcp_tool_contract_version: str
    mcp_metadata_version: str
    target_profile_version: str
    checker_version: str
    prohibited_policy_version: str
    prohibited_policy_hash: str


class BuildResult(ContractModel):
    schema_version: SchemaVersionV2
    build_id: str
    source: BuildSource
    status: Literal["IMPORTABLE_DRAFT", "BUILD_FAILED"]
    workflow: N8nWorkflowCandidate | None
    connection_slots: list[ConnectionSlot]
    report: ImplementationReport
    diagnostics: list[BuildDiagnostic]
    provenance: BuildProvenance
    importable: bool
    executable: Literal[False]
```

- [ ] **Step 4: Add read-only MCP methods without a generic tool escape hatch**

```python
class ReadOnlyN8nMcpPort(Protocol):
    @property
    def metadata_version(self) -> str: ...

    def search_nodes(self, query: str, *, runtime_version: str) -> list[NodeSummary]: ...
    def get_node_schema(
        self, node_type: str, *, runtime_version: str
    ) -> NodeSchema | None: ...
    def get_operation_parameters(
        self, node_type: str, operation: str, *, runtime_version: str
    ) -> Mapping[str, JsonValue]: ...
    def validate_candidate(
        self, workflow: Mapping[str, Any], *, runtime_version: str
    ) -> list[BuildDiagnostic]: ...
```

Define `NodeSummary` with `nodeType`, `displayName`, and compatible `typeVersions`. Define `NodeSchema` with `nodeType`, `typeVersion`, required parameter names, operation names, and metadata version. Add `sourceKind: "documentation" | "template"` to `RetrievedSource` so template identifiers can be recorded separately in provenance. Neither model contains credentials, execution data, or generic tool payloads.

Do not define `call_tool(name, payload)`, mutation methods, credential methods, import, activation, or execution methods.

- [ ] **Step 5: Run contracts and Ruff**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -v && uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai`

Expected: PASS. Do not commit.

---

### Task 6: Minimal Importability and Safety Checker

**Files:**
- Create: `ai/src/teachonce_ai/minimal_checker.py`
- Create: `ai/tests/test_minimal_checker.py`

**Interfaces:**
- Consumes: an untrusted workflow mapping extracted from a contract-valid `BuildCandidate` and trusted `TargetRuntimeProfile`.
- Produces: `check_workflow(workflow, profile) -> list[BuildDiagnostic]`; no error diagnostic means the n8n JSON meets only immediate minimal checks.

- [ ] **Step 1: Write one parameterized failing checker test**

```python
@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        (lambda value: value.update({"active": True}), "WORKFLOW_ACTIVE"),
        (lambda value: value["nodes"].append(value["nodes"][0].copy()), "DUPLICATE_NODE_ID"),
        (lambda value: value["connections"].update({"missing": {"main": []}}), "UNKNOWN_CONNECTION_SOURCE"),
        (lambda value: value["nodes"][0].update({"credentials": {"id": "42"}}), "CREDENTIAL_PRESENT"),
        (lambda value: value["nodes"][0].update({"type": "n8n-nodes-base.code"}), "PROHIBITED_NODE"),
        (lambda value: value["nodes"][0].update({"parameters": {"operation": "delete"}}), "PROHIBITED_OPERATION"),
        (lambda value: value["nodes"][0].update({"typeVersion": 999}), "INCOMPATIBLE_NODE_VERSION"),
    ],
)
def test_rejects_unsafe_candidate(valid_candidate_dict, test_profile, mutation, code):
    mutation(valid_candidate_dict["workflow"])
    diagnostics = check_workflow(valid_candidate_dict["workflow"], test_profile)
    assert code in {item.code for item in diagnostics}
```

Add focused tests for missing required workflow fields, malformed node/connection arrays, duplicate node names, dangling targets, secret-like values, unknown node metadata as a warning rather than a failure, and a valid inactive partial skeleton returning no error diagnostics. Invalid JSON and non-object model output belong to the structured model adapter/protocol boundary; Task 7 tests that such failures become `BUILD_FAILED` before this checker runs.

- [ ] **Step 2: Run tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_minimal_checker.py -v`

Expected: collection FAIL because `minimal_checker.py` does not exist.

- [ ] **Step 3: Implement only the approved minimal checks**

Treat n8n connection sources and targets as node names using the pinned test format:

```python
def connection_targets(connections):
    for source_name, outputs in connections.items():
        for groups in outputs.values():
            for group in groups:
                for target in group:
                    yield source_name, target.get("node")
```

Accept `Mapping[str, Any]` rather than `BuildCandidate` so malformed workflow shape can produce diagnostics instead of failing Pydantic first. Validate required fields, inactive status, unique IDs and names, source and target existence, known node versions, secret-shaped content, credential keys, and prohibited node types/operations. For each operation rule matching a node type, resolve the exact dot-separated parameter path through mappings only and emit `PROHIBITED_OPERATION` when the resolved JSON value equals a listed prohibited value; missing paths do not match. Return stable diagnostic codes and JSON paths. Do not inspect semantic equivalence, complete source maps, mappings, approval paths, or executability.

- [ ] **Step 4: Run checker tests and verify GREEN**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_minimal_checker.py -v`

Expected: all checker tests PASS.

- [ ] **Step 5: Run the full current suite and stop for review**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q && uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai`

Expected: all tests PASS and Ruff is clean. Do not commit.

---

### Task 7: Build Agent Orchestration and Versioned n8n Skill

**Files:**
- Create: `ai/build-assets/n8n-build-skill-v1.md`
- Create: `ai/src/teachonce_ai/build.py`
- Create: `ai/tests/test_plan_build_pipeline.py`

**Interfaces:**
- Consumes: `ConfirmedWorkflowIR`, `TargetRuntimeProfile`, immutable `BuildContext`, `StructuredModelPort`, Backend-owned `RetrievalPort`, and `ReadOnlyN8nMcpPort`.
- Produces: `BuildService.build(confirmed_ir, profile, context, build_id=...) -> BuildResult` with no automatic repair loop.

- [ ] **Step 1: Write failing orchestration tests with recording fakes**

```python
def test_build_uses_bounded_read_only_context_and_returns_importable_draft(
    confirmed_ir, test_profile, valid_candidate_payload
):
    model = RecordingModel(valid_candidate_payload)
    retrieval = RecordingRetrieval(sources=[approved_source])
    mcp = RecordingMcp(node_schemas=known_schemas)
    service = BuildService(model=model, retrieval=retrieval, mcp=mcp, skill_text=SKILL_TEXT)

    result = service.build(confirmed_ir, test_profile, build_context, build_id="build_001")

    assert result.status == "IMPORTABLE_DRAFT"
    assert result.executable is False
    assert mcp.called_methods <= {"search_nodes", "get_node_schema", "get_operation_parameters", "validate_candidate"}
    assert model.requests[0]["payload"]["confirmedIrHash"] == result.source.confirmed_ir_hash
    assert model.requests[0]["maxOutputTokens"] == 16_000
```

Also test partial coverage without placeholder nodes, invalid JSON/non-object adapter failure, malformed implementation report becoming protocol `BUILD_FAILED`, unsafe candidate becoming `BUILD_FAILED`, no candidate on model/tool failure, no second model call after minimal-check failure, complete provenance, every global request/tool budget, and a deterministic cache key that changes when any `BuildContext`, model, profile, MCP metadata, or confirmed-IR input changes.

- [ ] **Step 2: Run pipeline tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py -v`

Expected: collection FAIL because BuildService and skill do not exist.

- [ ] **Step 3: Write the versioned skill**

Start the skill with YAML frontmatter containing exactly `version: n8n-build-skill-v1`; `BuildService` parses this value and rejects missing or duplicate version declarations. The skill must instruct Build to:

1. Treat Confirmed IR as immutable authority.
2. Retrieve only version-compatible Backend RAG sources.
3. Use only the four typed read-only MCP operations.
4. Build inactive credential-free n8n JSON.
5. Classify every IR step and disclose missing configuration.
6. Represent unsupported behavior only in the implementation report and diagnostics; emit no placeholder node until a later reviewed profile defines and checks a safe representation.
7. Never use Code, Execute Command, or HTTP Request as fallback.
8. Return one schema-constrained `BuildCandidate`; never import or execute.

- [ ] **Step 4: Implement BuildService without live transports**

For each IR step, issue one bounded RAG query using `context.corpus_version` and one MCP node search, cap retrieved sources per step, deduplicate sources by content hash, and fetch schemas for the bounded node summaries returned by MCP search. Pass IR, profile, immutable Build context, skill text, sources, and node metadata to one model generation call. Parse `BuildCandidate`, verify its report step IDs equal the IR step IDs, verify unsupported steps have no node IDs, and optionally request non-mutating MCP diagnostics for the emitted workflow. On model, tool, candidate-contract, or report-protocol failure, synthesize a `BUILD_FAILED` report that classifies every IR step as incomplete and includes the concrete error diagnostic; do not return unsafe candidate JSON. Run `check_workflow()`; local error diagnostics return `BUILD_FAILED`; otherwise return `IMPORTABLE_DRAFT` with `executable: false`. MCP diagnostics are retained but cannot override a local failure.

Hard limits in `build.py`: at most 50 IR steps, 3 RAG results per step and 30 total, 5 MCP node summaries per step and 50 total, 30 node-schema calls, 30 operation-parameter calls, 60,000 total retrieved-source characters, 100,000 total serialized MCP-metadata characters, 220,000 characters in the canonical serialized model request, one model generation call requesting at most 16,000 output tokens, and one optional MCP validation call. Deduplicate before total-count checks. On any overflow, stop further retrieval/tool/model calls and return `BUILD_FAILED` with `CONTEXT_LIMIT_EXCEEDED`; never truncate an individual source or metadata object silently.

Define version constants beside the actual implementations: `BUILD_AGENT_VERSION` and `BUILD_PROMPT_VERSION` in `build.py`, `MCP_TOOL_CONTRACT_VERSION` in `ports.py`, and `MINIMAL_CHECKER_VERSION` in `minimal_checker.py`. Keep the prompt template as one module constant and compute its SHA-256 hash at runtime. Parse the skill version from its loaded frontmatter and compute the skill-text SHA-256 hash. Take model ID and MCP metadata version from the injected ports, take corpus version from `BuildContext` and reject retrieved sources with another corpus version, and take profile/prohibited-policy versions from the validated profile. Compute `prohibitedPolicyHash` from canonical JSON containing the profile's prohibited node types and typed operation rules. Do not accept caller overrides for any derived version/hash.

Populate `BuildProvenance` only from those actual values plus retrieved source/template IDs. Expose `build_cache_key(ir, profile, context, *, model_id, mcp_metadata_version, skill_text) -> str`; it derives the same agent, prompt, skill, MCP-contract, checker, and policy identities before hashing canonical JSON. Add tests that false caller-supplied provenance is impossible and modifying prompt/skill/profile/policy/version constants changes provenance and the cache key. Do not implement cache storage.

- [ ] **Step 5: Run pipeline and safety tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py ai/tests/test_minimal_checker.py -v`

Expected: PASS, including partial skeleton and prohibited-node cases.

- [ ] **Step 6: Run full tests and Ruff**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q && uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai`

Expected: all tests PASS and Ruff is clean. Do not commit.

---

### Task 8: v2 Schemas, Golden Fixtures, and Consumer Documentation

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/schema_export.py`
- Create: `ai/schemas/workflow-draft-v2.schema.json`
- Create: `ai/schemas/workflow-edit-request-v2.schema.json`
- Create: `ai/schemas/workflow-confirmation-v2.schema.json`
- Create: `ai/schemas/workflow-finalization-v2.schema.json`
- Create: `ai/schemas/workflow-ir-v2.schema.json`
- Create: `ai/schemas/target-runtime-profile-v1.schema.json`
- Create: `ai/schemas/build-result-v2.schema.json`
- Create: `ai/fixtures/gmail-to-sheets/workflow-draft-v2.json`
- Create: `ai/fixtures/gmail-to-sheets/workflow-confirmation-v2.json`
- Create: `ai/fixtures/gmail-to-sheets/workflow-finalization-v2.json`
- Create: `ai/fixtures/gmail-to-sheets/workflow-ir-v2.json`
- Create: `ai/fixtures/gmail-to-sheets/target-runtime-profile-test.json`
- Create: `ai/fixtures/gmail-to-sheets/importable-draft-result-v2.json`
- Create: `ai/fixtures/gmail-to-sheets/build-failed-result-v2.json`
- Modify: `ai/tests/contracts/test_schema_exports.py`
- Modify: `ai/tests/contracts/test_golden_fixture.py`
- Modify: `ai/README.md`

**Interfaces:**
- Consumes: all v2 root contracts and fixture semantics established by Tasks 1-7.
- Produces: deterministic Draft 2020-12 schemas and one linked packet-to-importable-draft fixture chain.

- [ ] **Step 1: Add v2 roots to the schema registry and write failing drift tests**

Register each new filename with its exact version and model. Extend `SCHEMA_FILENAMES` and consumer validation tests. Verify v1 files remain byte-identical.

- [ ] **Step 2: Run schema tests and verify RED**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_schema_exports.py -v`

Expected: FAIL because v2 committed schemas and fixtures do not yet exist.

- [ ] **Step 3: Create the linked Gmail-to-Sheets v2 fixtures**

Reuse stable packet/action/evidence semantics without modifying `expected-process-draft.json`. Populate `target-runtime-profile-test.json` only from the exact AI-Build-published profile created after the Build-phase gate; stop rather than inventing node versions or policy values. The v2 IR must keep the explicit existing-Sheet-key read step. The importable result must contain credential-free inactive n8n JSON, classify each IR step, and contain no nodes for unsupported steps; unsupported steps remain explicit in the report and `executable` is false. The failed result must contain no importable workflow and at least one error diagnostic.

- [ ] **Step 4: Add cross-contract assertions**

```python
def test_v2_source_chain_and_importable_draft_claims():
    draft = WorkflowDraft.model_validate(load_json("workflow-draft-v2.json"))
    confirmation = WorkflowConfirmation.model_validate(load_json("workflow-confirmation-v2.json"))
    finalization = FinalizationResult.model_validate(load_json("workflow-finalization-v2.json"))
    ir = ConfirmedWorkflowIR.model_validate(load_json("workflow-ir-v2.json"))
    result = BuildResult.model_validate(load_json("importable-draft-result-v2.json"))

    assert confirmation.draft_content_hash == workflow_draft_hash(draft)
    assert finalization.ir == ir
    assert finalization.confirmation_link.confirmation_id == confirmation.confirmation_id
    assert finalization.confirmation_link.confirmed_ir_hash == confirmed_ir_hash(ir)
    assert ir.source.confirmation_id == confirmation.confirmation_id
    assert result.source.confirmed_ir_hash == confirmed_ir_hash(ir)
    assert result.status == "IMPORTABLE_DRAFT"
    assert result.importable is True
    assert result.executable is False
    assert {item.ir_step_id for item in result.report.steps} == {step.step_id for step in ir.steps}
```

Also assert the v2 contracts contain no Gmail-specific field names outside fixture config dictionaries.

- [ ] **Step 5: Generate schemas**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.contracts.schema_export`

Expected: seven new sorted schemas appear and existing v1 schema contents do not change.

- [ ] **Step 6: Update `ai/README.md`**

Document Backend RAG ownership, v1/v2 coexistence, Plan and Build inputs, `IMPORTABLE_DRAFT` limitations, `BUILD_FAILED` diagnostics, external gates, and the fact that fake ports do not prove live provider, MCP, Backend RAG, import, or runtime compatibility.

- [ ] **Step 7: Run the complete evidence command**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.contracts.schema_export
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  pytest ai/tests -v
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  ruff check ai
git diff --exit-code -- ai/schemas
```

Expected: all tests PASS, Ruff is clean, and schema generation leaves no schema diff.

- [ ] **Step 8: Inspect the worktree and stop for review**

Run: `git status --short && git diff --check`

Expected: only intended AI files and approved uncommitted documentation are new or modified. The known user-owned trailing whitespace in `ai/fixtures/gmail-to-sheets/expected-process-draft.json` may keep repository-wide `git diff --check` non-zero; do not alter it without permission. Do not commit or push.

---

## Completion Gate

This AI-owned plan is complete only when:

- v1 and v2 contracts coexist without changing v1 validation;
- exact draft confirmation and deterministic IR finalization are tested;
- Plan requests exclude full chat history;
- Backend RAG is represented only by a bounded consumer port;
- MCP exposes no generic or mutating operation;
- every Build result is non-executable and credential-free;
- partial implementation remains explicit per IR step;
- minimal checks reject malformed, active, secret-bearing, prohibited, dangling, duplicate, and known-incompatible candidates;
- passing candidates are labelled only `IMPORTABLE_DRAFT`;
- failing candidates return `BUILD_FAILED` diagnostics;
- generated schemas are deterministic and golden fixtures link across all new boundaries;
- no live integration, semantic-equivalence, import, test, or production-readiness claim is made without the external owner gates and later plans.

## Follow-up Owner Plans

1. Backend: final packet producer, immutable revision/confirmation persistence, curated RAG service, cache storage, and transport APIs.
2. Frontend: semantic preview, prompt/manual edit controls, semantic diff, stale conflict, undo, and confirmation UX.
3. Integration: selected live model adapter and Backend RAG transport adapter.
4. n8n integration: exact read-only MCP adapter after its tool inventory is approved.
5. Future validation/debugging: advisory Validator Agent, corroboration gates, and concrete-failure Debugger Agent.
6. Backend runtime: credential binding, inactive import, safe testing, approval, activation, and execution.
