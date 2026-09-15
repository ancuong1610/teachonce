# Constrained MCP Build Agent Design

**Date:** 2026-09-14
**Status:** Approved in chat; pending implementation
**Scope:** Dynamic n8n node discovery and implementation after user confirmation
**Supersedes:** The mandatory capability-to-node bindings in `2026-09-13-dynamic-capability-node-binding-design.md`

## Purpose

TeachOnce must accept varied Backend interaction packets without requiring a new capability-to-node binding for every workflow shape. Plan owns business intent. Build owns n8n implementation. User confirmation separates those responsibilities.

The target pipeline is:

```text
Backend Interaction Packet
  -> Plan Agent
  -> provider-neutral Workflow Draft
  -> user review and edits
  -> immutable Confirmed Workflow IR
  -> constrained Build Agent with read-only n8n MCP discovery
  -> deterministic safety checks
  -> Backend imports inactive credential-free n8n draft
  -> implementation review
  -> resource and credential binding
  -> separate activation approval
```

## Decisions

1. Confirmed Workflow IR describes approved business behavior and typed data flow, not n8n nodes.
2. Build Agent searches the live n8n MCP catalog and chooses nodes, versions, parameters, and connections.
3. Build may add technical nodes that do not correspond one-to-one with IR steps, such as file extraction, CSV parsing, field mapping, routing, and merging.
4. Build may use only node types and operations allowed by the selected versioned Build policy.
5. Build reads exact node definitions and validates candidates through MCP; it does not guess unsupported parameter paths or versions.
6. Missing credentials and concrete resource IDs become explicit safe placeholders in an inactive draft.
7. The generated implementation receives a second user review before any binding or activation.
8. Catalog capability-to-node `parameterBindings` are optional hints, not prerequisites or implementation authority.
9. Build fails incomplete when it cannot establish a safe implementation or compatible data flow. It must not silently connect incompatible values.

## Authority Boundaries

### Plan Agent

Plan Agent may:

- infer the user's goal, business steps, dependencies, constraints, and error intent;
- define typed semantic inputs and outputs such as `attachment`, `text`, `rows`, and `record`;
- propose unresolved business configuration for user review;
- revise the draft before confirmation.

Plan Agent must not:

- select n8n node types or versions;
- author n8n parameter paths or expressions;
- bind credentials or concrete runtime resources;
- add implementation details solely because one n8n node requires them.

### Confirmation

Confirmation binds one exact Workflow Draft revision and content hash. It approves business behavior, not the generated n8n implementation. Any later change to business semantics requires a new draft revision and confirmation.

### Build Agent

Build Agent may:

- decompose each IR step into one or more implementation tasks;
- search allowlisted nodes through MCP;
- inspect exact versioned node definitions and resource lookup methods;
- add technical nodes required to satisfy the IR data contracts;
- construct and repair an inactive candidate using MCP diagnostics;
- emit logical connection and resource slots without secret values.

Build Agent must not:

- alter the Confirmed Workflow IR;
- add unconfirmed business behavior;
- use nodes or operations outside the Build policy;
- access credential secrets;
- activate or execute the workflow;
- claim complete implementation when a required transformation is absent.

Backend/runtime remains responsible for importing the safe candidate inactive, then resolving authorized credentials and resource IDs, testing, and activation. Import does not require implementation approval because it cannot execute; binding and activation do.

## Build Inputs

Build receives:

- one immutable Confirmed Workflow IR and hash;
- a pinned n8n runtime version;
- a versioned Build policy containing allowed node packages/types, allowed operations, and explicit prohibitions;
- bounded n8n documentation or reviewed hints when available;
- read-only MCP discovery and validation tools.

Build does not receive raw recordings, conversation history, credential values, or production mutation tools.

## MCP Tool Loop

For each build, the agent follows a bounded loop:

1. Derive implementation tasks and required data-shape transitions from the IR.
2. Search MCP for candidate trigger, action, transform, and control nodes.
3. Remove candidates disallowed by policy.
4. Fetch exact definitions for the selected versions.
5. Resolve resource locators or load options only when authorized values are available; otherwise create safe slots.
6. Configure candidate nodes using exact schema fields.
7. Validate each node through MCP.
8. Wire the graph and validate the complete workflow through MCP.
9. Repair only from concrete diagnostics, within a fixed iteration and tool-call budget.
10. Return an inactive candidate and implementation report, or `BUILD_INCOMPLETE`/`BUILD_FAILED`.

The orchestration layer enforces policy before every MCP call and before accepting every generated node. Prompt instructions are not the security boundary.

## Data Compatibility

IR edges carry semantic data contracts. Build must account for each transition in the implementation report.

For the Gmail CSV example:

```text
Gmail Trigger output: attachment/file
  -> file/CSV extraction node
CSV extraction output: rows/records
  -> Google Sheets append node input: rows/records
```

Connecting `attachment` directly to a Sheets `rows` input is incomplete even if n8n accepts the JSON structure. Build must add a suitable allowlisted transform or report the step as incomplete.

MCP schemas may not fully describe runtime item shapes. Build therefore uses IR contracts, official node documentation, reviewed hints, and node descriptions as evidence. If compatibility remains uncertain, it fails closed rather than inventing a conversion.

## Build Policy

The Build policy replaces mandatory per-capability runtime bindings as the implementation gate. It contains:

- allowed official node packages or exact node types;
- allowed resource/operation combinations for risky nodes;
- prohibited nodes such as Execute Command and unapproved Code or HTTP Request fallbacks;
- pinned or permitted node-version ranges;
- rules for credentials, resource IDs, expressions, activation, and execution;
- maximum model iterations and MCP tool calls.

Hints may rank preferred nodes or known-good operations, but Build can succeed without a pre-authored binding when live MCP evidence and policy permit the implementation.

## Build Result And Review

The result contains:

- inactive n8n workflow JSON;
- mapping from every IR step to zero or more n8n node IDs;
- separately identified technical nodes and the data transition each implements;
- unresolved credential/resource slots;
- node/version/schema and MCP provenance;
- per-step status: `implemented`, `incomplete`, or `unsupported`;
- workflow diagnostics and explicit residual risks;
- `executable: false` until separate binding, testing, and approval gates pass.

`IMPORTABLE_DRAFT` means only that the inactive credential-free draft passed structural, policy, secret, node, and MCP validation. Backend may import it inactive so the user can review it on the n8n canvas. It does not mean semantic equivalence or production readiness.

The implementation review shows technical nodes, slots, omissions, and risky operations. User rejection does not modify the Confirmed IR; it requests a rebuild or returns to draft revision when business intent must change.

## Failure Handling

- No allowlisted node found: mark the affected IR step `unsupported`.
- Required parameter cannot be represented safely: mark it `incomplete` with the missing field or slot.
- Node validation fails: use the MCP diagnostic for a bounded repair attempt.
- Workflow validation fails: repair the smallest affected graph area.
- Data-shape compatibility cannot be established: fail incomplete; do not wire incompatible nodes.
- Policy violation, secret exposure, active workflow, or prohibited node: fail the build and discard the candidate.
- Exhausted iteration budget: return the last safe diagnostics without importing.

Safe placeholders may represent unresolved credentials or resource IDs, but not missing transformations or changed business behavior.

## Migration

1. Preserve the existing packet, review, confirmation, IR lineage, secret checks, inactive status, and import boundaries.
2. Add explicit semantic input/output contracts to confirmed IR steps where they are currently implicit.
3. Replace deterministic `compile_review_workflow()` node selection with a bounded Build-agent MCP tool loop.
4. Convert capability runtime bindings into optional hints and Build-policy allowlist entries.
5. Keep deterministic post-generation checks as an independent gate.
6. Update Gmail-to-Sheets so Build discovers and inserts the CSV extraction node.
7. Add a non-Gmail packet proving discovery works without a new capability-to-node binding.

No compatibility layer is required for unshipped runtime-binding behavior. Existing confirmed IR lineage remains compatible when semantic data contracts are additive.

## Testing

### Contract Tests

- Confirmed IR remains provider-neutral and rejects n8n node fields.
- Semantic input/output contracts reject unknown sources and incompatible declared mappings.
- Build policy rejects prohibited node types, versions, and operations.
- Build results account for every IR step and every added technical node.

### Build Agent Tests

- Tool-call fixtures prove Build searches before selecting a node and reads its exact definition before configuration.
- Validation diagnostics trigger bounded targeted repair.
- Build cannot use a candidate removed by the allowlist.
- Build does not emit credentials, resource IDs, active status, or prohibited fallback nodes.
- Uncertain data compatibility returns incomplete rather than a false successful workflow.

### End-To-End Tests

- Gmail attachment to Sheets produces at least Gmail Trigger, CSV extraction, and Sheets append nodes.
- The CSV extraction node is discovered through MCP, not a hard-coded Gmail workflow branch.
- A non-Gmail packet discovers a different allowed node set without catalog parameter bindings.
- Missing resources import as inactive placeholders and appear in the implementation report.
- Generated drafts require implementation review before binding or activation.

### Live Smoke

- Run Plan with the configured model against a sanitized Backend packet.
- Confirm the exact draft revision.
- Let Build discover and validate nodes against local n8n `2.38.7`.
- Import only the inactive credential-free draft.
- Inspect node count, technical-node rationale, connections, placeholders, and `active=false`.

## Acceptance Criteria

1. A new packet using already allowlisted installed n8n nodes can build without adding capability-to-node parameter bindings.
2. Build uses MCP search, exact node definitions, and node/workflow validation during generation.
3. One confirmed IR step may map to multiple n8n nodes, and technical nodes are reported separately.
4. Gmail CSV to Sheets includes a file/CSV-to-rows transformation before the Sheets append node.
5. Unsupported or uncertain implementations fail incomplete instead of producing a misleading two-node workflow.
6. Every candidate is inactive, credential-free, policy-compliant, and reviewed before later binding or activation.
7. Existing packet privacy, confirmation lineage, secret rejection, and deterministic safety checks remain green.
