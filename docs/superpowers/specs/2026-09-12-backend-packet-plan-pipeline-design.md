# Backend Packet to Inactive Workflow Design

## Goal

Accept the backend's first interaction packet format and run the complete local
AI pipeline without requiring the backend to migrate its payload immediately:

```text
backend packet -> canonical InteractionPacket -> Plan Agent -> WorkflowDraft
              -> manual review or auto-confirm -> ConfirmedWorkflowIR
              -> Build Agent -> local validation -> inactive n8n import
```

The pipeline must preserve the distinction between AI processing consent and
workflow confirmation.

## Input Boundary

The local entrypoint accepts the backend packet currently represented by
`confirmed-ir.json`, despite that filename being misleading. The adapter maps:

- `schemaVersion`, `packetId`, and `session` to the canonical packet identity
  and session fields.
- `goalHint.summary` and `goalHint.userAnnotations` to the canonical goal and
  annotation fields.
- `phases` to canonical recording phases, adding the adapter-owned revision and
  segment identity required by the canonical contract.
- `actions` while preserving action IDs, phase references, sequence, confidence,
  and evidence references.
- `captures` to canonical captures.
- `availableConnections` to connection references usable by planning, without
  copying credentials or secret values.

The adapter performs structural and semantic validation. It must reject missing
or contradictory source data rather than inventing business actions. Synthetic
adapter fields are deterministic and derived from packet identity and phase
identity.

## Consent and Review Lifecycle

The raw backend packet may arrive with both privacy flags false. The adapter
creates the AI-facing packet with `allowedForAI=true` only because the backend
has selected this packet for the AI pipeline. It does not set
`reviewedByUser=true` at this stage.

The lifecycle is:

| Stage | allowedForAI | reviewedByUser |
| --- | --- | --- |
| Raw backend packet | source value | source value |
| AI-facing planning packet | true | false unless source review is explicitly true |
| Workflow draft | true | false |
| Manual confirmation | true | true |
| Auto-confirmation | true | true |

`PlanService` may run with `reviewedByUser=false` and must still reject packets
that contain credentials, failed integrity, or invalid structure. Only a valid
`WorkflowConfirmation` may produce `ConfirmedWorkflowIR`. `BuildService` only
accepts that confirmed IR and does not perform confirmation itself.

## Execution Modes

The local CLI exposes two mutually exclusive modes:

### Manual review

```bash
uv run python -m teachonce_ai.local_pipeline \
  --packet backend-packet.json \
  --manual-review
```

The command validates the packet, runs Plan Agent, writes the draft and exits
without building or importing. A later invocation receives a valid confirmation
payload, validates its draft hash/revision/catalog/policy, finalizes the IR,
then builds and optionally imports it inactive.

### Auto-confirm

```bash
uv run python -m teachonce_ai.local_pipeline \
  --packet backend-packet.json \
  --auto-confirm \
  --import-inactive
```

Auto-confirm is for local/demo use. It creates an auditable confirmation with an
explicit actor ID and current timestamp, sets the review state to true in the
derived lifecycle state, finalizes the IR, and then runs Build Agent. It never
executes or activates n8n.

## Dependencies

The CLI wires existing ports through small local implementations:

- OpenRouter structured model adapter when `OPENROUTER_API_KEY` is configured.
- A deterministic fixture model for tests and offline demos.
- A local retrieval implementation returning versioned, credential-free sources.
- Static capability catalog and planning policy loaded from local JSON fixtures.
- Existing `BuildService`, checker, and `LocalN8nCliRuntime`.

Production HTTP ingress, persistence, credential binding, execution, activation,
rollback, and cloud n8n integration remain out of scope.

## Failure Handling

- Invalid input returns a contract diagnostic and does not call the model.
- Disallowed or secret-bearing packets fail before retrieval/model calls.
- Drafts with blocking readiness issues cannot be confirmed.
- Confirmation mismatch fails on draft ID, revision, content hash, catalog, or
  policy drift.
- Build failures return `BUILD_FAILED` and never call the runtime import port.
- Runtime failures return diagnostics and never activate or execute workflows.
- CLI output contains diagnostics and artifact paths, but never secret values.

## Testing

Add tests for:

- Mapping the supplied backend packet into the canonical packet.
- Allowing planning with `allowedForAI=true` and `reviewedByUser=false`.
- Rejecting credentials, invalid integrity, and malformed phase/action references.
- Manual mode stopping after draft creation.
- Auto-confirm setting review state and producing a confirmed IR.
- Confirmation hash/revision drift rejection.
- End-to-end fixture model path through inactive import.
- Existing full suite, Ruff, schema drift, and Docker inactive smoke.

## Success Criteria

Given the supplied backend packet, the manual mode produces a reviewable
`WorkflowDraft`; the auto-confirm mode produces a valid `ConfirmedWorkflowIR`,
`IMPORTABLE_DRAFT`, and an inactive n8n workflow in the pinned local runtime,
while no workflow is executed or activated.
