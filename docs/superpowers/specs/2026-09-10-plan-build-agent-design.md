# Plan and Build Agent Design

**Date:** 2026-09-10
**Status:** Approved
**Scope:** Broad best-effort n8n draft generation, with Gmail-to-Google-Sheets as the first end-to-end case
**Supersedes:** The clarification journey and deterministic-only compiler choice in `2026-09-03-ai-workflow-generation-design.md`

## 1. Purpose

Given a valid Structured Interaction Packet, TeachOnce attempts to produce a credential-free n8n workflow JSON that users can inspect and continue developing, even when the generated workflow is not yet fully executable.

The selected architecture separates two responsibilities:

- the Plan Agent reasons about user intent and produces a semantic workflow definition;
- the Build Agent uses an LLM, versioned retrieval, sanitized workflow examples, and read-only n8n MCP tools to produce candidate n8n JSON.

The immediate Build milestone maximizes generation coverage. It performs only the deterministic structural and safety checks needed to decide whether the candidate is safe to import as an untrusted draft. Passing those checks does not prove semantic equivalence, executability, runtime correctness, or production readiness.

The target pipeline is:

```text
Structured Interaction Packet
  -> Plan Agent
  -> Workflow Draft
  -> user review and revision
  -> exact revision confirmation
  -> Confirmed Workflow IR
  -> Build Agent candidate
  -> minimal importability and safety checks
  -> IMPORTABLE_DRAFT or BUILD_FAILED
```

## 2. Approved Decisions

1. Backend produces the final Structured Interaction Packet wire contract through a producer-consumer review with Frontend and AI.
2. Backend owns curated RAG ingestion, sanitization, versioning, storage, and retrieval service operation. AI defines retrieval requirements and consumes the bounded service.
3. Plan and Build are separate responsibilities. This does not require a multi-agent framework or separate deployments.
4. The Plan Agent uses the strongest evaluated reasoning model for packet understanding and prompt edits.
5. The canonical review object is a structured Workflow Draft. Preview graphs and summaries are views of that draft, not independent sources of truth.
6. Users revise the draft through prompt-based proposed changes or manual structured controls. Both paths update the same versioned state.
7. The main journey does not ask a sequence of clarification questions. Missing required or safety-critical values appear as inline blockers in the review.
8. User confirmation binds an immutable draft revision and content hash. No later component may silently introduce new business semantics.
9. The Build Agent uses an LLM, Backend-curated RAG, official sanitized n8n templates, and read-only n8n MCP tools to create candidate n8n JSON.
10. Minimal deterministic checks classify a candidate only as `IMPORTABLE_DRAFT` or `BUILD_FAILED`.
11. Unsupported or incomplete IR steps may produce an importable skeleton when omissions and limitations are explicit and structurally safe.
12. Full semantic-equivalence, bidirectional source-map, data-flow, control-flow, approval-path, and guaranteed-executability checks are deferred.
13. The target n8n runtime and known node type versions are pinned to the Backend team's test instance.
14. Build-time MCP access is read-only. Backend alone owns credential binding, import, activation, and execution.
15. A future Validator Agent reviews semantic differences, and a future Debugger Agent repairs concrete validation, import, or test failures.
16. Design confirmation never replaces explicit runtime approval before a write.

## 3. Goals

- Infer the user's goal and workflow semantics from a validated Interaction Packet.
- Present a semantic graph, details, evidence, assumptions, and risks that a non-technical user can understand.
- Let users revise the same draft through natural-language commands or manual structured edits.
- Keep each model request bounded by current structured state instead of full conversation history.
- Preserve traceability through the Workflow Draft and Confirmed Workflow IR, and report best-effort implementation coverage in generated candidates.
- Use retrieved n8n knowledge to improve generation without granting retrieved content execution authority.
- Generate credential-free n8n candidates across supported and partially supported workflows for one pinned runtime profile.
- Keep Gmail-to-Google-Sheets as the first end-to-end fixture without hard-coding the architecture to that workflow.
- Produce an importable skeleton with explicit diagnostics when safe partial generation is possible.
- Fail closed when structurally safe importable output cannot be produced.

## 4. Non-goals

- Universal support for arbitrary websites, connectors, nodes, code, or HTTP requests.
- A general-purpose n8n visual editor.
- Full chat history as model memory.
- Letting summaries, retrieved documents, examples, skills, or MCP responses override contracts or policy.
- Letting the Plan Agent import, activate, or execute workflows.
- Letting the Build Agent access credentials or mutate an n8n instance.
- Autonomous production activation.
- Guaranteed workflow executability in the immediate Build milestone.
- Formal semantic equivalence between Confirmed Workflow IR and candidate n8n JSON in the immediate Build milestone.
- Complete source-map, data-flow, control-flow, or runtime approval-path proofs in the immediate Build milestone.
- Treating `IMPORTABLE_DRAFT` as validated, tested, executable, or production-ready.
- LangGraph or a general multi-agent orchestration framework for the first vertical slice.
- Production-scale multi-tenancy, billing, or exactly-once guarantees for every failure mode.

## 5. System Boundaries

| Component                  | Owner                | Authority                                                                                      | Prohibited behavior                                                    |
| -------------------------- | -------------------- | ---------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| Frontend/Extension         | Frontend             | Record phases, collect privacy decisions, render preview/diff, collect edits and confirmations | Create trusted confirmations or bypass server validation               |
| Packet normalization       | Backend              | Normalize observable actions, authorize evidence, persist packet snapshots                     | Infer business intent for the AI                                       |
| Curated RAG service        | Backend              | Ingest, sanitize, version, store, and serve approved n8n documents and workflow examples        | Grant retrieved content execution authority or expose unsanitized data |
| Plan Service               | AI Plan              | Infer and revise Workflow Drafts with bounded retrieval                                        | Read credentials, mutate n8n, or mark a draft trusted-confirmed        |
| Draft persistence          | Backend              | Store immutable revisions, enforce concurrency, authenticate actors, record confirmation       | Change semantics after confirmation                                    |
| Contract validators        | AI contracts         | Validate packet, draft, IR, provenance, graph, and confirmation readiness                      | Invent missing intent                                                  |
| Build Service              | AI Build             | Generate credential-free candidate n8n JSON and explicit implementation diagnostics            | Bind credentials, import, activate, execute, or alter confirmed intent |
| Minimal checker            | AI Build             | Classify candidates as `IMPORTABLE_DRAFT` or `BUILD_FAILED` using structural and safety checks | Claim semantic equivalence, executability, or production readiness     |
| Catalog/profile publisher  | AI Build             | Publish versioned runtime metadata, known node compatibility, and prohibited-operation policy  | Use `latest` or silently weaken safety policy                          |
| Validator Agent            | Future AI Validation | Report advisory semantic, mapping, graph, risk, and compatibility findings                     | Approve its own findings as trusted truth                              |
| Debugger Agent             | Future AI Debugging  | Repair a candidate in response to a concrete structured failure                                | Change confirmed user intent or inherit Build MCP permissions          |
| Credential/runtime service | Backend              | Bind authorized connections, import inactive, test, approve, activate, and track execution     | Expose secret values to either model                                   |
| n8n                        | Backend/runtime      | Execute a bound, authorized workflow                                                           | Decide user intent or approval policy                                  |

## 6. Canonical Data Model

### 6.1 Structured Interaction Packet

The Interaction Packet is the only recording input accepted by the Plan Service. It contains normalized observations, not business interpretations.

The existing v1 fixture is provisional until Backend provides a candidate produced by its real normalizer. The following invariants are frozen regardless of the final field layout:

- stable packet, phase, action, segment, capture, and evidence identities;
- `sequence` as the source of logical order;
- `observedAt` as evidence metadata only;
- stable `phaseId`, incrementing revision, and immutable `segmentId` semantics;
- active phase revisions referenced explicitly by actions;
- normalized observable actions rather than raw rrweb or inferred business actions;
- authorized object references rather than Base64 screenshots;
- completed privacy and integrity review before model access;
- no credentials, secret values, or n8n credential IDs;
- an immutable packet snapshot and content hash for downstream lineage.

Backend must provide a candidate schema, a sanitized normalizer-produced packet, and a field-level compatibility mapping before the final wire version is published. A deterministic ingress adapter may translate structure, but it must not invent evidence or intent.

### 6.2 Workflow Draft

Workflow Draft v2 replaces Process Draft v1 as the canonical review state. It contains:

- draft identity, revision, parent revision, and source packet hash;
- goal and ordered business phases;
- a semantic workflow graph;
- typed trigger, step configuration, input mappings, and error policy;
- logical connection references;
- evidence and provenance for behavior-relevant fields;
- assumptions, alternatives, unsupported operations, risks, and readiness blockers;
- the catalog and policy versions used to create or validate the revision.

Draft validation has two levels:

- **draft-valid:** the structure is valid and unresolved values are represented explicitly;
- **confirmable:** all required user intent is represented and no design-stage safety blocker remains. Target-runtime implementation support may still be incomplete and is reported by Build.

Behavior-relevant configuration must not exist only in free-form summary text or untyped assumption dictionaries.

### 6.3 Workflow Preview

Workflow Preview is a Frontend projection of one Workflow Draft revision. It is not persisted as an independent workflow contract.

The default view presents:

- one goal statement;
- business-oriented node cards;
- what data is read, transformed, approved, and written;
- field-level labels such as Observed, AI proposed, User edited, Policy required, and Needs input;
- assumptions, unsupported requests, and safety blockers.

The graph is accompanied by an accessible list view. n8n node types, expressions, and credentials are not shown in the default review experience.

### 6.4 Edit Records

A prompt edit request contains a command ID, draft ID, base revision, current command, and optional selected node or field. The Plan Agent returns a candidate structured revision, not a trusted patch or persisted change.

Backend validates the candidate, computes the semantic diff from the two structured states, and shows that diff to the user. The user may apply or cancel it. Applying creates an immutable revision.

Manual edits use the same validators and revision mechanism without invoking an LLM when a supported control is available.

Stale base revisions are rejected. There is no last-write-wins or automatic semantic merge in the MVP. Undo creates a new revision restoring earlier content without deleting audit history.

### 6.5 Confirmation

A trusted confirmation record contains:

- confirmation ID;
- draft ID and exact revision;
- immutable draft content hash;
- authenticated actor and timestamp supplied by Backend;
- catalog and policy versions;
- finalized IR identity and hash after successful finalization.

Any accepted edit after confirmation creates an unconfirmed revision and returns the latest design lifecycle to `DRAFT_REVIEW`. Builds are keyed by confirmation ID and IR hash; results for an older confirmation remain historical and cannot advance the latest draft. A model output field named `confirmed` is not sufficient evidence of user confirmation.

### 6.6 Confirmed Workflow IR

Workflow IR v2 is the machine-readable, provider-neutral Build input. It records the complete confirmed business intent available at confirmation time but contains no n8n-specific node JSON and does not guarantee that every step can be generated for the target runtime.

Its source includes packet identity and hash, draft identity and revision, confirmation identity, catalog version, and policy version. Every step traces to recording evidence, an accepted user edit, or a versioned product policy.

Execution order remains explicit. `sequence` preserves the user-reviewed logical order, while dependencies and control outcomes constrain executable paths. Array position and timestamps are never ordering authorities.

Finalization from a confirmed draft to IR is deterministic. It must not choose a new filter, destination, mapping, duplicate policy, approval behavior, or unsupported capability.

### 6.7 Build Result and Importable Draft

The Build Agent produces an untrusted candidate containing:

- candidate n8n workflow JSON;
- Build Agent, model, prompt, corpus, MCP tool, and compatibility profile versions;
- retrieved source citations and template identifiers;
- logical connection slots without credential values or IDs;
- an implementation report covering every IR step.

The implementation report contains:

- total IR step count;
- implemented, incomplete, and unsupported step counts;
- one entry per IR step with its status, generated node IDs when available, missing configuration, and diagnostics;
- relevant Build Agent, retrieval, template, and MCP diagnostics;
- `importable`, determined only by the minimal checker;
- `executable: false` for every immediate Build result.

This report provides explicit coverage accounting, not formal semantic-equivalence or bidirectional source-map proof. A safe candidate may implement only part of the IR when every incomplete or unsupported step is disclosed and the remaining workflow is structurally importable.

Unsupported behavior may be represented by structured diagnostics or a pinned, disabled, non-executable placeholder supported by the target instance. It must never be silently omitted, replaced with different business behavior, or implemented with arbitrary Code, Execute Command, or HTTP Request nodes.

A candidate that passes minimal checks is labelled `IMPORTABLE_DRAFT`. It must not be labelled validated, executable, semantically equivalent, tested, or production-ready. If a safe importable candidate cannot be produced, the result is `BUILD_FAILED` with structured diagnostics.

An `IMPORTABLE_DRAFT` remains credential-free, inactive, untrusted, and unbound. Backend is the only component allowed to import it and may require later validation, binding, and safe testing before any further state transition.

## 7. Plan Agent

The Plan Agent performs two operations:

```text
plan(interactionPacket, selectedEvidence, catalog, policies)
  -> WorkflowDraft candidate

revise(currentWorkflowDraft, currentCommand, relevantEvidence, catalog, policies)
  -> WorkflowDraft candidate
```

Each request receives the current structured state and only relevant approved evidence. Conversation history may be retained for audit but is not required model memory.

The Plan Agent may use curated, versioned n8n knowledge to understand supported capabilities and configuration requirements. Retrieval evidence demonstrates technical support, not user intent. The Plan Agent may not call n8n mutation tools or infer that a retrieved example is user-approved behavior.

One structured-output repair retry is allowed per Plan operation. Invalid output after that retry produces a structured model failure while preserving the latest valid draft.

## 8. Review Experience

The main journey is review-first rather than question-first. The user sees a complete draft with proposed values and inline issues.

Non-critical proposed values may be accepted through one final design confirmation when they are visibly represented in the preview. Required and safety-critical omissions must be resolved before confirmation.

The review must not become a long questionnaire. Users can resolve multiple fields in one prompt or through direct controls. Clarification Question and Answer contracts may remain as typed inline issue controls, but they are not the workflow state or primary orchestration mechanism.

Prompt edits always show a server-computed semantic diff before application. Manual and prompt edits have equal authority once accepted on the current revision. System policy, schema, authorization, target-runtime constraints, and prohibited-operation policy override both.

## 9. Build Agent

### 9.1 Inputs

The Build Agent receives only these authoritative business and runtime inputs:

- one immutable Confirmed Workflow IR and content hash;
- pinned target-runtime information, including the n8n version and known compatible node type versions.

Its generation environment additionally provides a versioned n8n-specific skill, bounded curated retrieval, sanitized examples, and read-only n8n MCP tools. These sources help implementation but cannot modify or override the authoritative IR.

The Build Agent does not receive raw recordings, full chat history, credentials, n8n credential IDs, or mutation tools.

### 9.2 RAG Corpus

Backend owns and operates the curated RAG corpus and retrieval service. AI Plan and AI Build provide required metadata and query contracts, then consume the service through bounded read-only retrieval interfaces. AI does not ingest, sanitize, publish, or mutate corpus content.

The MVP corpus contains:

- official n8n documentation compatible with the pinned test-instance version;
- official n8n workflow templates that pass automated sanitization and policy validation;
- internal capability guides and reviewed workflow patterns.

Backend records source URL or ID, content hash, applicable runtime and node versions, ingestion time, corpus version, and sanitization status for every item.

Templates are implementation references, not executable authority. Ingestion removes credentials, webhook secrets, pinned execution data, unsupported community nodes, arbitrary code, unapproved URLs, and unrelated workflow behavior. A sanitized template still cannot expand the confirmed IR.

Backend may initially serve deterministic metadata or keyword retrieval. A vector database is added only if evaluation demonstrates that the simpler retrieval method is inadequate.

### 9.3 Read-only n8n MCP

The Build Agent may access only tools that retrieve official documentation, supported node schemas, parameters, type versions, sanitized template metadata, or non-mutating validation diagnostics.

The model must not be shown tools that create, update, delete, import, activate, deactivate, or execute workflows, or access credentials. These restrictions are enforced through tool exposure and authorization, not prompt instructions alone.

An n8n MCP usage skill may describe correct tool usage and generation patterns. It is versioned as part of the Build Agent instruction package, but it does not grant authority, weaken validation, or expand MCP permissions.

### 9.4 Generation Responsibilities

The Build Agent generates best-effort credential-free n8n JSON with nodes and connections. It attempts to implement every confirmed IR step but may return a partial, structurally safe workflow skeleton when the target runtime, available documentation, or known nodes cannot implement every step.

The Build Agent must:

- set the generated workflow inactive;
- preserve the Confirmed Workflow IR unchanged;
- classify every IR step as implemented, incomplete, or unsupported;
- identify missing configuration and relevant generation or MCP diagnostics;
- use safe disabled placeholders or diagnostics for unsupported behavior;
- avoid silently omitting, replacing, or inventing confirmed behavior;
- avoid credential values and prohibited high-risk nodes or operations.

The n8n-specific skill defines the procedure for retrieval, MCP inspection, candidate construction, and reporting. The skill is guidance, not an authority boundary.

### 9.5 Partial Workflow Policy

An unsupported IR step does not automatically fail the build. The Build Agent may leave the step unimplemented when the implementation report names it explicitly and the remaining n8n graph is safe to import.

A placeholder must be supported by the pinned target instance, disabled or otherwise non-executable, visibly labelled, and disconnected from any path that could produce an unintended side effect. When no safe placeholder is available, the step remains only in the structured implementation report.

Arbitrary Code, Execute Command, or HTTP Request nodes must never be used as fallback implementations. A semantically different supported node is not an acceptable replacement.

### 9.6 Build Failure

After generation, the candidate proceeds directly to minimal checking. If it cannot satisfy structural and safety checks, the result is `BUILD_FAILED` with machine-readable diagnostics and no importable workflow.

The immediate milestone does not include an automatic semantic repair loop. Concrete validation, import, or test failures may be handled later by the separately scoped Debugger Agent. Neither Build failure nor future repair may alter the Confirmed Workflow IR.

### 9.7 Importable Draft Cache

An `IMPORTABLE_DRAFT` may be cached by a hash over:

```text
confirmed IR content hash
+ compatibility profile version
+ corpus version
+ Build Agent prompt, skill, and model version
+ MCP tool contract and metadata snapshot version
+ minimal checker and prohibited-operation policy version
```

The same key may reuse the importable draft rather than invoking the model again. A rebuild requires an explicit version or content change. Cache reuse does not upgrade the draft's trust classification.

## 10. Minimal Importability and Safety Checks

The immediate checker is ordinary trusted code with a deliberately narrow responsibility: determine whether generated output is structurally safe enough for Backend to import as an inactive, untrusted draft.

Required checks are:

1. The Build result and workflow are valid JSON.
2. Required n8n workflow fields exist, including at least `name`, `nodes`, `connections`, `settings`, and inactive status as required by the pinned target format.
3. `nodes` and `connections` have valid structural shapes.
4. Node identities are unique.
5. Every connection references existing nodes.
6. Node types and type versions are compatible with the pinned target instance where authoritative metadata is available.
7. No credential values, tokens, secrets, or n8n credential IDs are present.
8. The workflow is inactive.
9. Prohibited high-risk nodes and operations, including arbitrary Code, Execute Command, and HTTP Request fallbacks, are absent.
   Passing all checks yields `IMPORTABLE_DRAFT`. Failure yields `BUILD_FAILED` with structured diagnostics.

The implementation report is required by the separate Build result contract. An invalid or incomplete report is a Build protocol failure, not evidence that otherwise valid n8n JSON is structurally unimportable.

The checker does not claim or prove formal semantic equivalence, complete source mapping, capability-adapter conformance, full data flow, control flow, approval enforcement, successful import, or workflow executability. Read-only MCP diagnostics may supplement known compatibility metadata but cannot convert a failed local safety check into a pass.

### 10.1 Future Validator Agent

The Validator Agent is a later, separate component. It reviews an `IMPORTABLE_DRAFT` against the immutable Confirmed Workflow IR and reports structured findings about:

- missing or extra behavior;
- incorrect node selection or configuration;
- broken data mappings;
- graph and control-flow differences;
- unsupported or risky operations;
- runtime incompatibility;
- potential approval bypasses;
- security or credential exposure.

The Validator Agent does not approve its own findings as trusted truth or advance a candidate to safe-test readiness. Its output is advisory until a Backend-owned deterministic readiness decision corroborates or dismisses it. The Validator Agent never imports, activates, executes, or changes the Confirmed Workflow IR.

### 10.2 Future Debugger Agent

The Debugger Agent acts only after a concrete structured validation, import, or test failure. It receives the failed candidate revision, relevant IR step, exact error, and pinned target-runtime metadata.

It may use scoped n8n MCP diagnostics to inspect current node schemas, required parameters, type versions, and failure details. It makes the smallest candidate correction, preserves confirmed intent, and returns a new candidate revision with an explicit repair diff.

The Debugger Agent never changes user intent, reads credentials, or accesses production secrets. It inherits no MCP permissions from the Build Agent. Every Debugger MCP grant is issued separately for one scoped purpose; any future mutation or execution grant is additionally restricted to an isolated test environment.

The future responsibility chain remains explicit:

```text
Build Agent -> generates candidate
Validator Agent -> reviews candidate and reports advisory findings
Debugger Agent -> repairs a concrete corroborated failure
Backend/runtime -> imports, binds, tests, activates, and executes
```

## 11. Capability Catalog and Runtime Profile

The runtime profile defines the target n8n version, known compatible node types and type versions, credential types, and prohibited high-risk operations. The capability catalog continues to provide typed semantic guidance where available, but the immediate Build milestone does not require a deterministic adapter for every generated node.

The Backend/n8n team supplies the exact test-instance version. The profile pins that runtime and records authoritative compatible node type versions as they become available. `latest` is never a valid compatibility value.

The architecture is workflow-agnostic at its boundaries: Interaction Packet, Workflow Draft, Confirmed Workflow IR, Build result, and minimal-check contracts must not hard-code Gmail or Google Sheets fields. Each new workflow may expose unsupported or incomplete steps until its n8n implementation knowledge is available.

The Gmail-to-Sheets workflow requires these semantic operations:

- receive a matching Gmail message;
- retrieve the selected attachment;
- parse the approved CSV shape;
- read existing `order_id` values from the target Sheet;
- remove duplicates within the file and against existing Sheet values;
- request approval for the candidate write payload;
- append approved rows to the target Sheet.

These operations define the first end-to-end test, not the permanent product capability ceiling. The read of existing Sheet keys must remain explicit in the IR and implementation report; the Build Agent may not silently hide it inside another step or claim it is implemented when it is not. This scope does not claim general exactly-once processing; execution concurrency and ambiguous write outcomes require later runtime handling.

## 12. Security and Trust

- Interaction data, retrieved documents, workflow examples, and MCP responses are untrusted model input.
- No retrieved instruction may override schema, policy, catalog, tool permissions, or confirmed IR.
- Secrets never appear in packet model input, prompt edits, Workflow Draft, IR, candidates, artifacts, implementation reports, citations, or logs.
- Backend owns authenticated actors, trusted confirmations, logical-connection resolution, credentials, import, activation, and execution authorization.
- Build and Plan model calls use bounded tool and token budgets.
- Unsupported capabilities are reported explicitly and may produce a partial importable skeleton, but never an arbitrary Code, Execute Command, or HTTP Request fallback.
- Importable-draft classification, future validation, safe-test readiness, test success, design confirmation, activation, and runtime write approval remain distinct states.

## 13. Approval Semantics

Design confirmation means the user accepts the workflow's behavior for one exact draft revision. It does not authorize a future write.

When runtime execution is implemented, write approval is owned and enforced by Backend. It binds an execution, workflow revision, destination, candidate payload, actor, and expiration. Rejection, expiration, target change, payload change, or ambiguous prior write outcome prevents the write and requires a new preview or reconciliation.

Every future test or production execution that writes Google Sheets requires approval. This runtime guarantee is not proven by the immediate minimal Build checks; it belongs to later validation and safe execution testing.

## 14. State Model

Design lifecycle:

```text
PACKET_RECEIVED
  -> ANALYZING
  -> DRAFT_REVIEW
       -> DRAFT_REVIEW at revision + 1 for each accepted edit or undo
  -> DESIGN_CONFIRMED
  -> BUILDING
       -> BUILD_FAILED when generation or tool protocol fails before a candidate exists
  -> GENERATED_DRAFT
  -> MINIMAL_CHECKING
       -> IMPORTABLE_DRAFT
       -> BUILD_FAILED
```

Terminal or blocking outcomes include `PACKET_REJECTED`, `MODEL_FAILED`, `BUILD_FAILED`, and `CANCELLED`.

An accepted edit after `DESIGN_CONFIRMED` returns the latest lifecycle to `DRAFT_REVIEW` with a new unconfirmed revision. Any in-flight or completed Build for the previous confirmation is retained only as historical output and cannot advance the new revision.

The immediate Build milestone ends at `IMPORTABLE_DRAFT` or `BUILD_FAILED`. Later validation and debugging may add:

```text
IMPORTABLE_DRAFT
  -> VALIDATING
       -> VALIDATION_FAILED
            -> AWAITING_CORROBORATION
                 -> READINESS_DECISION when advisory findings are dismissed
                 -> DEBUGGING when deterministic evidence confirms the failure
       -> READINESS_DECISION when no advisory finding blocks review
            -> READY_FOR_SAFE_TEST only after Backend-owned deterministic checks
                 -> TEST_FAILED -> DEBUGGING -> GENERATED_DRAFT
                 -> TEST_PASSED
```

Backend/runtime may later extend `READY_FOR_SAFE_TEST` through binding, inactive import, safe testing, activation, and execution. A future per-execution lifecycle remains:

```text
RUNNING_READS
  -> PREVIEW_READY
  -> AWAITING_WRITE_APPROVAL
       -> STOPPED_NO_WRITE when rejected or expired
       -> WRITING when approved
            -> SUCCEEDED
            -> FAILED
            -> RECONCILIATION_REQUIRED when write outcome is ambiguous
```

`IMPORTABLE_DRAFT`, `READY_FOR_SAFE_TEST`, `TEST_PASSED`, active deployment, and production readiness are distinct states and must never be collapsed.

Every transition records correlation identity, source revisions, model and instruction versions, corpus and MCP versions, target profile, checker or validator version, candidate hash, and authenticated actor where applicable.

## 15. Contract Migration

The existing contract foundation remains the baseline and is not discarded.

| Existing contract area | Migration                                                                                                                                                                |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Interaction Packet v1  | Retain invariants; publish the final version after Backend compatibility review                                                                                          |
| Process Draft v1       | Evolve into Workflow Draft v2 with typed semantics, graph, provenance, readiness, and revision lineage                                                                   |
| Clarification v1       | Retain only as typed inline issue resolution where useful; it is no longer the primary journey                                                                           |
| Workflow IR v1         | Publish v2 with exact confirmation lineage, typed confirmed intent, and explicit unsupported or incomplete Build reporting                                               |
| n8n Artifact v1        | Replace immediate success semantics with an `IMPORTABLE_DRAFT` Build result containing candidate JSON, coverage, diagnostics, provenance, and minimal-check results      |
| Schema export          | Retain deterministic generation; support per-contract major versions instead of one hard-coded v1 ID                                                                     |
| Gmail fixtures         | Retain evidence and ordering baseline; add draft revisions, edits, confirmation, explicit Sheet read, partial candidate, `BUILD_FAILED`, and `IMPORTABLE_DRAFT` fixtures |
| Tests and README       | Retain privacy, ordering, graph, and drift tests; document minimal-check claims separately from future semantic validation and runtime evidence                          |

Major versions coexist during coordinated consumer migration. Existing v1 semantics are not silently overwritten. The shared version type and schema exporter must not assume every contract uses major version 1.

## 16. Testing Strategy

### 16.1 Packet Compatibility

- Validate sanitized packets produced by the real Backend normalizer.
- Test phase replacement, ordering, privacy, evidence authorization, omitted/redacted values, limits, and incompatible versions.
- Verify deterministic ingress adapters preserve source hashes and do not invent information.

### 16.2 Plan Evaluations

- Assert required goal concepts, semantic steps, provenance, risks, and blockers rather than exact prose.
- Test prompt edits for intended changes and absence of unrelated semantic changes.
- Test invalid structured output and the bounded repair policy.
- Measure correctness, latency, tokens, cost, and unsupported-operation handling.

### 16.3 Revision and Confirmation

- Test manual and prompt edits through the same validation path.
- Reject stale edit results, duplicate command application, forged confirmation, and revision/hash mismatch.
- Verify undo preserves audit history and invalidates previous confirmation.
- Verify resume reconstructs the exact current revision without chat replay.

### 16.4 RAG and MCP

- Backend tests corpus versioning, citations, template sanitization, tenant/access boundaries where applicable, and runtime compatibility filtering.
- Test adversarial instructions in documentation, templates, and recorded page text.
- Verify the model cannot discover or call mutating MCP tools.
- Evaluate whether retrieval causes invented or silently replaced business behavior and require explicit diagnostics in the Build report.

### 16.5 Build and Minimal Checks

- Accept structurally valid credential-free n8n JSON with required workflow fields, unique node IDs, valid connections, and inactive status.
- Reject invalid JSON, malformed nodes or connections, duplicate node IDs, dangling connections, known incompatible node versions, secrets, credentials, and prohibited high-risk nodes or operations.
- Verify each IR step is counted and classified as implemented, incomplete, or unsupported in the implementation report.
- Treat a missing or malformed implementation report as a Build protocol failure before candidate importability classification.
- Verify every immediate Build result has `executable: false`, including partial safe skeletons classified as `IMPORTABLE_DRAFT`.
- Verify structurally unsafe candidates produce `BUILD_FAILED` with structured diagnostics.
- Verify passing output is never labelled validated, executable, semantically equivalent, tested, or production-ready.
- Verify identical cache keys reuse the same `IMPORTABLE_DRAFT` without upgrading its trust classification.

### 16.6 Future Validator and Debugger

- Evaluate Validator Agent findings for missing or extra behavior, mappings, graph differences, risks, compatibility, approval bypasses, and secret exposure.
- Verify Validator Agent findings remain advisory and cannot advance `READY_FOR_SAFE_TEST` without a Backend-owned deterministic readiness decision.
- Invoke Debugger only with a concrete structured failure and verify the repair diff is limited to the failed candidate area.
- Verify Debugger preserves Confirmed Workflow IR, inherits no Build Agent MCP permissions, and cannot access credentials or production permissions.

### 16.7 Future Runtime and End-to-End

- Bind test credentials without exposing values to either agent.
- Import only into the pinned test instance and keep workflows inactive until separately authorized.
- Verify rejected, expired, or stale approval produces zero writes.
- Verify changed target or candidate rows invalidate approval.
- Run the Gmail-to-Sheets fixture three consecutive times from reset state and compare exact final Sheet contents.
- Exercise duplicate delivery, retry, and ambiguous write-outcome paths without claiming general exactly-once behavior.

## 17. Acceptance Criteria

The immediate Plan-and-Build milestone is accepted when:

1. A valid Structured Interaction Packet can enter the Plan pipeline through a versioned contract.
2. The Plan Agent creates a user-understandable, versioned Workflow Draft with evidence, assumptions, risks, and explicit unresolved items.
3. The review flow supports prompt and manual edits against structured state and confirms one exact immutable revision.
4. The resulting Confirmed Workflow IR is the Build Agent's only authoritative business input.
5. Build Agent access is limited to curated, version-aware RAG, sanitized examples, a versioned n8n skill, and read-only MCP tools.
6. The Build Agent returns credential-free n8n JSON containing nodes and connections, or returns `BUILD_FAILED` with structured diagnostics.
7. Every IR step appears in the implementation report as implemented, incomplete, or unsupported; no confirmed behavior is silently omitted or replaced.
8. Safe partial workflow skeletons may pass without claiming that the complete IR was implemented.
9. Minimal checks reject malformed JSON or graph structure, duplicate node IDs, dangling connections, known incompatible versions, active workflows, secrets, credentials, and prohibited high-risk operations.
10. Passing candidates are labelled only `IMPORTABLE_DRAFT` and every immediate Build result has `executable: false`.
11. `IMPORTABLE_DRAFT`, `READY_FOR_SAFE_TEST`, `TEST_PASSED`, active deployment, and production readiness remain distinct.
12. Backend remains the only component authorized to import, bind credentials, activate, or execute workflows.
13. Gmail-to-Google-Sheets demonstrates the first full generation path, while contracts and Build reporting can represent other workflows and partial support without Gmail-specific fields.

Passing these criteria proves best-effort generation of structurally safe, importable, untrusted drafts. It does not prove semantic equivalence, complete implementation coverage, successful import, workflow executability, runtime approval enforcement, tested behavior, production readiness, perfect intent understanding, or general exactly-once execution.

## 18. Delivery Sequence

### Phase 0: Freeze Boundaries

- Approve this Plan/Build architecture.
- Receive Backend's candidate packet schema and normalizer-produced fixture.
- Publish the packet compatibility decision.
- Confirm the representative Gmail-to-Sheets IR, including explicit Sheet-read semantics and expected candidate coverage reporting.
- Pin the test n8n version, known node versions, required workflow shape, and prohibited-operation policy.

### Phase 1: Plan and Review

- Publish Workflow Draft, edit, revision, and confirmation contracts.
- Implement Backend revision persistence and optimistic concurrency.
- Implement semantic preview, manual controls, prompt-edit diff, undo, and confirmation UI.
- Implement and evaluate Plan and revise operations with bounded retrieval.

### Phase 2: Build and Minimal Checking

- Publish the pinned target-runtime profile and prohibited-operation policy.
- Backend builds and operates the curated RAG ingestion, sanitization, versioning, and retrieval pipeline.
- AI Build consumes the Backend RAG service and implements the read-only MCP tool boundary.
- Implement the versioned n8n skill, best-effort candidate generation, per-step implementation reports, minimal checks, `IMPORTABLE_DRAFT`/`BUILD_FAILED` results, and draft caching.

### Phase 3: Future Validation and Debugging

- Implement the advisory Validator Agent and its structured finding contract.
- Add deterministic or safe-test corroboration for findings that gate later states.
- Implement Debugger activation only from concrete structured failures.
- Add isolated test-environment MCP permissions separately if mutation or execution diagnostics become necessary.

### Phase 4: Runtime Vertical Slice

- Select and verify the runtime approval mechanism.
- Bind authorized test connections.
- Import `IMPORTABLE_DRAFT` candidates inactive into the pinned test instance only after the applicable future gate permits it.
- Implement safe testing, candidate-row preview, per-execution approval, and execution-state handling.
- Pass independent three-run end-to-end verification from reset fixtures.

### Phase 5: Evidence-led Expansion

- Add adversarial and recording-variation fixtures.
- Benchmark Plan and Build models against the same versioned evaluations.
- Backend adds vector retrieval only when measured limitations justify it; AI adds candidate ranking, sandbox mutation tools, or orchestration frameworks only under the same evidence-based rule.
- Expand connector and workflow coverage through reviewed runtime metadata, risk policy, retrieval, checker, and later validation changes.

## 19. Pre-implementation Gates

Implementation may begin with Workflow Draft and review contracts while Backend finalizes the packet, but no packet integration claim is allowed until a real normalizer-produced fixture passes the shared contract.

Build implementation may begin after the pinned test-instance version, known node versions, required workflow JSON shape, inactive-workflow representation, and prohibited-operation policy are published. Gmail-to-Google-Sheets remains the first end-to-end fixture, but incomplete Gmail steps may be reported explicitly rather than blocking all best-effort generation.

Runtime import, safe testing, activation, and approval implementation are later gates. An `IMPORTABLE_DRAFT` alone does not authorize any of them.

Shared contracts have one accountable owner. Backend, Frontend, Plan, and Build implementations may proceed in parallel only after the relevant contract version is reviewed and each team works in separate owned modules.
