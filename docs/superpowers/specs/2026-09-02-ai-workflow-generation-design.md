# AI Workflow Generation Design

**Date:** 2026-09-02  
**Status:** Architecture approved; written specification awaiting review  
**Scope:** First end-to-end Gmail-to-Google-Sheets workflow on test accounts

## 1. Purpose

TeachOnce lets a non-technical user demonstrate a browser task and receive a safe, editable n8n workflow. This design defines the AI subsystem and its contracts with the recorder, Backend, Frontend, and n8n runtime.

The first milestone must process the same pipeline that production will use:

```text
rrweb + selected screenshots + user-defined phases
  -> Recording Package
  -> Structured Interaction Packet
  -> Process Draft and clarification
  -> confirmed Workflow IR
  -> n8n Artifact
  -> Backend credential binding and import
  -> execution on test accounts
```

AI development may start with fixture packets, but fixtures must conform to the Backend-to-AI schema. There is no mock-only AI input format.

## 2. Goals

- Infer a plain-language process from normalized browser observations and selected visual evidence.
- Preserve traceability from every inferred business step to recording evidence or an explicit user answer.
- Ask only questions whose answers change workflow behavior.
- Generate a provider-neutral, editable Workflow IR before generating n8n JSON.
- Compile confirmed IR deterministically into an allowlisted n8n workflow.
- Run the Gmail-to-Google-Sheets path on test accounts with an approval before writes.
- Keep credentials and secret values outside model context and generated artifacts.

## 3. Non-goals

- Supporting arbitrary websites, desktop applications, connectors, or n8n nodes.
- Letting a model generate arbitrary HTTP requests, code, or n8n expressions.
- Activating workflows autonomously.
- Building a full multi-agent LangGraph system before the vertical slice works.
- Sending raw rrweb sessions or every screenshot to a model.
- Solving production multi-tenancy, billing, or broad workflow optimization.

## 4. Selected Approach

The selected architecture is a contract-first staged pipeline with LLM reasoning and a deterministic compiler.

Two alternatives were rejected for the first milestone:

- A single multimodal prompt that emits n8n JSON is fast to demonstrate but difficult to validate, edit, reproduce, or debug.
- A full LangGraph multi-agent system adds orchestration and failure modes before the core contracts and evaluations are stable.

The initial implementation uses an explicit state machine. LangGraph may replace the orchestration layer later without changing the contracts.

## 5. Ownership and System Boundaries

| Area | Owner | Responsibility |
|---|---|---|
| Browser recording | Frontend/Extension | Record phase clips, rrweb events, selected captures, page context, and privacy decisions |
| Recording ingestion | Backend | Validate, join, normalize, persist evidence, and produce the Structured Interaction Packet |
| Process understanding | AI | Infer goal and business phases, identify uncertainty, and generate clarification questions |
| Workflow generation | AI | Produce and validate Workflow IR, then compile it into an n8n Artifact |
| Credential manager | Backend | Store secrets and resolve logical connection references to n8n credential IDs |
| Runtime integration | Backend | Import, activate, deactivate, receive execution events, and persist runtime state |
| User review | Frontend | Display and edit the Process Draft, collect answers, and request approvals |
| Workflow execution | n8n | Execute the bound workflow |

Backend normalization describes only observable actions. Business intent remains an AI responsibility.

## 6. End-to-End Architecture

### 6.1 Frontend and Extension

The user records a task as short phase clips, similar to clips on a video-editing timeline. A phase can be retried, replaced, reordered, or deleted without recording the complete task again.

The recorder captures:

- rrweb events;
- selected before/after screenshots;
- tab, URL, page-title, and viewport context;
- accessibility metadata for interacted elements;
- explicit phase boundaries and logical sequence;
- privacy classifications and user approval.

### 6.2 Backend Data Preparation

Backend validates the Recording Package, joins events and captures, and converts low-level data into normalized observable actions such as `navigate`, `click`, `type`, `select`, `download`, `upload`, `submit`, and `wait`.

Backend does not infer actions such as `find_email`, `read_attachment`, or `append_rows`. Those are business interpretations produced by AI.

### 6.3 AI Process Understanding

AI validates the packet, selects only relevant visual evidence, generates a Process Draft, and identifies behavior-changing unknowns. The user reviews the draft and answers structured clarification questions.

### 6.4 AI Workflow Generation

After confirmation, AI creates a capability-based Workflow IR. Deterministic validators reject invalid graphs, mappings, policies, and unsupported capabilities. A deterministic compiler maps valid capabilities to pinned n8n node definitions.

### 6.5 Backend and n8n Runtime

Backend resolves logical connection slots without exposing credentials to AI, validates the bound artifact, imports it into n8n, and manages runtime state. New workflows execute against test accounts and require approval before a write.

## 7. Contract A: Recording Package

The Recording Package is the Frontend-to-Backend contract. It may contain approved raw rrweb events and captures because Backend needs them for normalization and audit.

Required concepts are:

- session identity and browser metadata;
- ordered phase clips and active revisions;
- raw rrweb events;
- capture metadata and payload references;
- privacy review status;
- integrity counts, warnings, and errors.

The existing `raw-phased-recording-package.json` example is the starting point for this contract, not the Backend-to-AI contract.

## 8. Ordering and Phase Revision Rules

Logical ordering and observation time are separate concerns.

- `sequence` is the only source of truth for logical ordering.
- `observedAt` is evidence and audit metadata only.
- No component may sort phases, actions, or workflow steps by `observedAt`.
- Phase sequence is unique among active phases in a session.
- Action sequence is unique within its active phase revision.

Phase identity follows these rules:

- `phaseId` identifies a stable logical slot in the demonstrated process.
- `revision` is a positive integer incremented on every re-record or replacement.
- `segmentId` identifies one immutable recording attempt.
- `replacesRevision` records the previous revision when one exists.
- Exactly one revision per `phaseId` is active in a packet.
- Actions reference both `phaseId` and `phaseRevision`.
- Previous revisions remain available for audit but are not sent to reasoning unless explicitly requested.

Example:

```json
{
  "phaseId": "phase_001",
  "revision": 2,
  "segmentId": "segment_001_r2",
  "replacesRevision": 1,
  "sequence": 1,
  "status": "active"
}
```

## 9. Contract B: Structured Interaction Packet

The Structured Interaction Packet is the only recording input accepted by the AI subsystem.

```json
{
  "schemaVersion": "1.0.0",
  "packetId": "pkt_001",
  "session": {
    "sessionId": "ses_001",
    "taskName": "Import daily orders",
    "locale": "vi-VN",
    "timezone": "Europe/Berlin",
    "startedAt": "2026-09-02T08:00:00Z",
    "finishedAt": "2026-09-02T08:03:00Z"
  },
  "recordingPhases": [
    {
      "phaseId": "phase_001",
      "revision": 2,
      "segmentId": "segment_001_r2",
      "replacesRevision": 1,
      "sequence": 1,
      "userLabel": "Find report email",
      "status": "active"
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
        "pageTitle": "Inbox"
      },
      "target": {
        "role": "textbox",
        "accessibleName": "Search mail",
        "tagName": "input",
        "selectorHints": ["[aria-label='Search mail']"]
      },
      "input": {
        "classification": "business_literal",
        "displayValue": "from:reports@example.com",
        "capturePolicy": "user_approved"
      },
      "result": {
        "urlChanged": false,
        "pageTitleChanged": false,
        "downloadRef": null
      },
      "evidenceRefs": ["cap_001", "evt_104"],
      "confidence": 0.98,
      "warnings": []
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
      "accessRef": "signed-object-reference",
      "redactionStatus": "approved"
    }
  ],
  "userAnnotations": [],
  "privacy": {
    "reviewedByUser": true,
    "credentialsIncluded": false,
    "allowedForAI": true
  },
  "integrity": {
    "phaseCount": 1,
    "actionCount": 1,
    "allPhasesClosed": true,
    "errors": [],
    "warnings": []
  }
}
```

### 9.1 Packet Invariants

- `packetId`, `phaseId`, `segmentId`, `actionId`, and capture IDs are stable and unique in their scopes.
- Actions are already ordered by `sequence`.
- Target metadata prioritizes role, accessible name, sanitized visible text, and element state. Selectors are secondary evidence.
- Screenshots use expiring object references rather than Base64 data.
- Raw rrweb data is retained separately by Backend and is not included in model input.
- A packet is rejected if privacy review is incomplete, a phase is open, an active revision is ambiguous, sequence values are invalid, or required evidence references are broken.

### 9.2 Input Privacy Classifications

Using `maskAllInputs: true` for every input removes business values required to build the workflow. Inputs therefore use three policies:

| Classification | Behavior |
|---|---|
| `secret` | Never captured or transmitted |
| `sensitive` | Redacted or tokenized; AI requests an approved replacement only when required |
| `business_literal` | Preserved only after the user sees and approves it |

## 10. Contract C1: Process Draft

The Process Draft is a user-editable interpretation, not an executable workflow.

```json
{
  "schemaVersion": "1.0.0",
  "draftId": "draft_001",
  "revision": 1,
  "sourcePacket": {
    "packetId": "pkt_001",
    "schemaVersion": "1.0.0"
  },
  "goal": {
    "statement": "Add rows from a Gmail report attachment to Google Sheets",
    "confidence": 0.82,
    "evidenceActionIds": ["act_001", "act_007", "act_014"]
  },
  "businessPhases": [
    {
      "businessPhaseId": "bp_001",
      "name": "Find report email",
      "sequence": 1,
      "sourcePhaseRefs": [
        {"phaseId": "phase_001", "revision": 2}
      ],
      "evidenceActionIds": ["act_001", "act_002"],
      "confidence": 0.91
    }
  ],
  "observedEntities": [],
  "assumptions": [],
  "unknowns": [
    {
      "key": "gmail_trigger_filter",
      "reason": "One observed search does not define the future trigger rule.",
      "blocking": true,
      "evidenceActionIds": ["act_001"]
    }
  ],
  "unsupportedActions": [],
  "riskFlags": []
}
```

Every behavior-relevant inference includes evidence references. Low-confidence behavior is converted to a clarification question rather than silently accepted.

## 11. Contract C2: Clarification Questions

Questions are structured so Frontend can render validated controls.

```json
{
  "questionId": "q_001",
  "key": "gmail_trigger_filter",
  "prompt": "Which emails should start this workflow?",
  "reason": "The recording shows one manual search but not the future trigger rule.",
  "affects": ["trigger.config.filter"],
  "answerType": "text",
  "required": true,
  "suggestedAnswer": "from:reports@example.com has:attachment",
  "evidenceActionIds": ["act_001"]
}
```

The Gmail-to-Google-Sheets workflow requires confirmed values for:

- Gmail trigger and filter;
- attachment selection and supported file type;
- target spreadsheet and sheet;
- column mapping;
- duplicate key and duplicate behavior;
- approval before writing;
- error and notification behavior;
- logical connection references.

AI never asks for passwords, access tokens, or raw credentials.

## 12. Contract C3: Workflow IR

Workflow IR is generated only after the user confirms the goal, phases, and all required answers.

```json
{
  "irVersion": "1.0.0",
  "workflowId": "wf_001",
  "revision": 1,
  "status": "confirmed",
  "name": "Import daily report",
  "goal": "Append unique report rows to the team sheet",
  "trigger": {
    "capability": "gmail.email_received",
    "connectionRef": "conn_gmail_test",
    "config": {
      "filter": "from:reports@example.com has:attachment"
    }
  },
  "steps": [
    {
      "stepId": "step_001",
      "capability": "gmail.get_attachment",
      "dependsOn": [],
      "config": {"selection": "first_supported_spreadsheet"},
      "evidenceActionIds": ["act_004"]
    },
    {
      "stepId": "step_002",
      "capability": "table.parse",
      "dependsOn": ["step_001"],
      "inputMapping": {"file": "$step_001.attachment"}
    },
    {
      "stepId": "step_003",
      "capability": "table.remove_duplicates",
      "dependsOn": ["step_002"],
      "config": {"keyColumns": ["order_id"]}
    },
    {
      "stepId": "step_004",
      "capability": "approval.request",
      "dependsOn": ["step_003"],
      "config": {"preview": true}
    },
    {
      "stepId": "step_005",
      "capability": "google_sheets.append_rows",
      "dependsOn": ["step_004"],
      "connectionRef": "conn_sheets_test",
      "config": {
        "spreadsheetRef": "sheet_daily_orders",
        "sheetName": "Orders"
      },
      "inputMapping": {"rows": "$step_003.uniqueRows"}
    }
  ],
  "errorPolicy": {
    "default": "stop_and_notify_owner"
  },
  "source": {
    "packetId": "pkt_001",
    "draftId": "draft_001",
    "confirmedQuestionIds": ["q_001"]
  }
}
```

### 12.1 IR Invariants

- Capabilities come from the versioned capability catalog.
- Execution order is defined by `dependsOn`, not array position or timestamps.
- Input and output mappings are type-checked.
- A confirmed IR has no blocking unknowns.
- Risky side effects have required policy and approval steps.
- Chat editing creates a new IR revision and repeats validation and compilation.
- IR contains logical connection references, never credentials.

## 13. Capability Catalog

The first catalog contains only capabilities needed by the golden path:

- `gmail.email_received`;
- `gmail.get_attachment`;
- `table.parse`;
- `table.remove_duplicates`;
- `approval.request`;
- `google_sheets.append_rows`;
- one approved owner-notification capability if the golden scenario requires it.

Each catalog entry defines:

- capability version;
- input and output schemas;
- required configuration;
- risk classification;
- required credential type;
- supported n8n version;
- n8n node `type` and `typeVersion`;
- deterministic compiler adapter;
- allowed expression templates.

An unsupported capability produces a structured explanation and supported alternatives. It never falls back to arbitrary code or HTTP nodes.

## 14. Contract D: n8n Artifact

The AI compiler produces an artifact envelope for Backend.

```json
{
  "artifactVersion": "1.0.0",
  "workflowIrRef": {
    "workflowId": "wf_001",
    "revision": 1
  },
  "target": {
    "runtime": "n8n",
    "compatibilityProfile": "mvp-gmail-sheets-v1"
  },
  "workflow": {
    "name": "Import daily report",
    "nodes": [],
    "connections": {},
    "settings": {}
  },
  "connectionSlots": [
    {
      "slot": "gmail_source",
      "connectionRef": "conn_gmail_test",
      "requiredCredentialType": "gmailOAuth2"
    }
  ],
  "validation": {
    "schemaValid": true,
    "graphValid": true,
    "capabilitiesValid": true,
    "bindingsRequired": ["gmail_source", "sheets_target"],
    "warnings": []
  },
  "compilation": {
    "compilerVersion": "0.1.0",
    "catalogVersion": "0.1.0",
    "compiledAt": "2026-09-02T09:00:00Z"
  }
}
```

Backend resolves each `connectionRef` to an encrypted n8n credential ID, injects the binding, validates the result, and imports it. Binding does not alter workflow semantics.

`compatibilityProfile` resolves to one immutable set of n8n runtime, node, and adapter versions in the capability catalog. The compiler rejects a profile until the team has assigned all concrete versions; it never interprets `latest` as a valid version.

## 15. Deterministic Compiler

The compiler maps one validated capability at a time to pinned n8n nodes and connections. It is normal application code, not an LLM call.

Compilation gates are:

1. IR schema validation.
2. Capability allowlist validation.
3. Graph cycle, orphan, and dependency validation.
4. Typed input/output mapping validation.
5. Side-effect policy validation.
6. n8n node-version and parameter validation.
7. Secret, arbitrary-code, and unapproved-URL scanning.
8. Determinism verification for the same IR and catalog versions.
9. Import validation after Backend credential binding.

## 16. Model Abstraction

The AI core exposes one provider-neutral understanding operation:

```text
understand(interactionPacket, selectedEvidence, outputSchema)
  -> ProcessDraft + ClarificationQuestion[]
```

Provider adapters perform only these tasks:

- fetch approved selected screenshots;
- convert text and images to provider input;
- request schema-constrained structured output;
- normalize token usage, latency, and errors.

Provider adapters do not contain business rules or n8n generation logic. The team benchmarks cloud and self-hosted candidates against the same golden fixtures and chooses based on correctness before latency and cost.

One structured-output repair retry is allowed. A second invalid response fails the analysis with a structured error; partial output never advances to workflow generation.

## 17. State Model

```text
PACKET_RECEIVED
  -> DRAFT_READY
  -> WAITING_FOR_CLARIFICATION
  -> CONFIRMED
  -> IR_VALIDATED
  -> COMPILED
  -> IMPORT_REQUESTED
  -> TESTED
```

Terminal failure states include `PACKET_REJECTED`, `MODEL_FAILED`, `IR_REJECTED`, `COMPILATION_FAILED`, `BINDING_FAILED`, `IMPORT_FAILED`, and `EXECUTION_FAILED`.

Each state transition records the packet ID, workflow ID when available, artifact revision, model/provider version, compiler version, catalog version, correlation ID, and actor.

## 18. Error Ownership

| Error class | Owner | Behavior |
|---|---|---|
| Recording or redaction | Frontend | Require corrected or re-recorded phase |
| Packet validation or evidence reference | Backend | Reject before invoking AI |
| Model output or semantic uncertainty | AI | Retry once for invalid structure or ask the user for uncertainty |
| IR graph, mapping, or policy | AI | Reject IR and return field-level diagnostics |
| Compilation or node-version mismatch | AI | Fix compiler/catalog; do not prompt-repair deterministic failures |
| Credential binding | Backend | Request a valid connection or fix credential mapping |
| n8n import/runtime/network | Backend | Return structured diagnostics and preserve execution state |

AI repairs IR only for semantic mapping problems. Credential, network, and runtime failures are not repaired through prompts.

## 19. Security and Privacy

- AI receives normalized actions and selected approved screenshots only.
- Credentials are never included in packets, prompts, IR, artifacts, or logs.
- Screenshot references expire and can be refreshed only through authorized Backend access.
- Prompt, packet, and screenshot contents are treated as untrusted input.
- Recorded page text cannot override system policy, schemas, or the capability catalog.
- Every write requires an explicit approval step in the first milestone.
- Test accounts and a dedicated test spreadsheet are mandatory.
- Artifact and logs are scanned for secret-like values before persistence.
- Retention and deletion apply to recording evidence and derived AI artifacts.

## 20. Testing Strategy

### 20.1 Schema Fixtures

Test valid and invalid packets, phase replacement, reordered phases, duplicate sequences, missing captures, expired evidence references, and incomplete privacy approval.

### 20.2 Understanding Golden Tests

For each recording fixture, assert the required goal concepts, business phases, evidence links, unsupported actions, risk flags, and mandatory unknowns. Natural-language wording is not snapshot-tested.

### 20.3 IR Semantic Tests

Assert capabilities, dependencies, typed mappings, approval placement, connection requirements, and error policy.

### 20.4 Compiler Tests

Unit-test each capability adapter. Snapshot the complete Gmail-to-Google-Sheets graph for a fixed IR, catalog version, and compiler version.

### 20.5 Security Tests

Cover prompt injection in page text, secret-like inputs, missing approvals, unsupported URLs, arbitrary Code/HTTP nodes, and attempts to put credentials in generated fields.

### 20.6 Integration and End-to-End Tests

Backend binds test credentials and imports the artifact into the pinned n8n test instance. The E2E test receives a message in a test Gmail account, parses the approved attachment type, previews the proposed rows, obtains approval, and writes the expected rows to the test Sheet.

## 21. Acceptance Criteria

- Every packet, Process Draft, question set, IR, and artifact passes its versioned schema.
- Every mandatory behavior-changing unknown is asked rather than assumed.
- Every write is preceded by approval.
- The same confirmed IR and catalog compile to the same graph and parameters.
- The complete golden path imports and executes successfully three consecutive times from reset fixtures.
- The final Sheet contents match the expected fixture output.
- No secret appears in model input, IR, artifact, or logs.
- Every generated business step traces to recording evidence or a confirmed answer.

## 22. Golden Scenario Gate

Before E2E implementation starts, the whole team must approve one immutable test fixture containing:

- Gmail trigger/filter;
- one sanitized test email;
- one attachment with fixed file type and rows;
- target spreadsheet and sheet;
- column mapping;
- duplicate key and duplicate behavior;
- approval behavior;
- notification behavior;
- exact expected final Sheet contents.

Until that fixture is approved, contract, validator, provider, and compiler development uses the reference semantics shown in this document: a report attachment with an `order_id` field is deduplicated, previewed, approved, and appended to an `Orders` sheet. This reference is a development fixture, not an unconfirmed product promise.

## 23. Initial AI Deliverables

The first AI pull request should establish the shared contracts and fixtures:

```text
ai/
|-- schemas/
|   |-- interaction-packet.schema.json
|   |-- process-draft.schema.json
|   |-- clarification.schema.json
|   |-- workflow-ir.schema.json
|   `-- n8n-artifact.schema.json
|-- fixtures/
|   `-- gmail-to-sheets/
|       |-- interaction-packet.json
|       |-- confirmed-answers.json
|       |-- expected-workflow-ir.json
|       `-- expected-n8n-artifact.json
|-- capability-catalog/
|   `-- mvp-capabilities.json
`-- README.md
```

LangGraph is deliberately absent from this first pull request.

## 24. Delivery Sequence

### Days 1-2

- Approve the exact golden scenario.
- Write the five JSON Schemas.
- Create contract-compatible fixtures.
- Pin n8n and the minimal capability allowlist.

### Days 3-4

- Implement packet validation.
- Implement the provider-neutral model interface.
- Generate schema-constrained Process Drafts and questions.
- Add evidence trace and golden tests.

### Days 5-7

- Generate and validate Workflow IR.
- Implement capability adapters and the deterministic compiler.
- Compile the full fixture into an n8n Artifact.

### Days 8-10

- Integrate Backend credential binding and n8n import.
- Execute against test Gmail and Google Sheets accounts.
- Fix node-version and execution diagnostics.
- Pass the three-run E2E acceptance criterion.

### Days 11-12, if available

- Benchmark model providers.
- Add one recording variation and one failure fixture.
- Add IR revision through chat editing without expanding connector scope.

## 25. Cross-Team Review Checklist

### 25.1 Questions for Frontend

1. How are phase ID, revision, segment ID, and sequence assigned on record, replace, reorder, and delete?
2. Does capture include role, accessible name, sanitized visible text, and element state?
3. How are navigation, tab switch, download, upload, submit, and DOM stability detected?
4. Which actions receive before/after screenshots, and how does regional redaction work?
5. How does the user approve a `business_literal` value?
6. Are Process Draft edits returned as JSON Patch, full replacement, or domain commands?
7. How are confidence, evidence, blocking questions, and unsupported actions presented to non-technical users?
8. What are the maximum phase, action, screenshot, and payload sizes?

### 25.2 Commitments AI Provides Frontend

1. Document required action fields and screenshot selection rules.
2. Return editable, versioned Process Drafts with stable IDs.
3. Return structured questions with answer types and validation.
4. Distinguish blocking and optional questions.
5. Return evidence references, uncertainty, unsupported actions, and alternatives.
6. Accept user corrections as a new draft or IR revision without losing audit history.

### 25.3 Questions for Backend

1. Will Backend normalize only observable actions and avoid business inference?
2. Will sequence remain authoritative without timestamp-based reordering?
3. Will Backend retain all phase revisions while sending only active revisions to AI?
4. What are evidence-reference TTL and refresh semantics?
5. Which packet validations run before AI invocation?
6. Will AI work be invoked as an asynchronous job with retry and cancellation?
7. Will idempotency use packet ID, active revision set, and analysis version?
8. How are correlation IDs and artifact revisions persisted?
9. How are connection references resolved without changing workflow semantics?
10. Which structured import and execution diagnostics are returned?
11. What retention and deletion policies apply to evidence and AI artifacts?
12. What payload and concurrency limits apply?

### 25.4 Commitments AI Provides Backend

1. Versioned schemas and explicit compatibility rules.
2. Idempotent analysis for the same packet revision set and AI version.
3. Structured error codes and field-level diagnostics.
4. No raw credentials or secrets in logs or artifacts.
5. Model, prompt, compiler, catalog, and schema versions on persisted artifacts.
6. Logical connection slots with required credential types.
7. No direct n8n import, activation, or production execution from the AI service.
8. Explicit lifecycle states and bounded model retries.
9. No artifact generation from partial or invalid model output.
10. Major schema version increments for breaking changes.

### 25.5 Whole-Team Decisions Required Before E2E Work

1. Approve the exact golden fixture described in Section 22.
2. Pin the n8n version and allowed core or community nodes.
3. Assign long-term ownership of the capability catalog.
4. Choose whether approval runs in TeachOnce or through an approved n8n wait/webhook pattern.
5. Choose polling or event-based Gmail triggering for the demo.
6. Choose a dedicated test spreadsheet or staging sheet for safe writes.
7. Confirm that final Sheet contents, not import alone, define E2E success.
8. Confirm conflict precedence: the latest explicit user confirmation overrides recording inference while preserving a warning and evidence trail.
