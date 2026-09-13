# Gmail To Sheets E2E Reference Design

## Goal

Provide one credential-free backend packet and deterministic test proving the complete TeachOnce pipeline reaches an inactive, review-only n8n artifact through PlanService, confirmation, BuildService, MCP validation, and runtime import. Use the same packet for an optional OpenRouter integration run after deterministic verification passes.

## Reference Input

Add an `gmail-to-sheets-e2e-interaction-packet.json` fixture that represents a new Gmail message with a CSV attachment being appended to a named logical Google Sheets destination. It contains stable observed action IDs, evidence references, Gmail filter intent, attachment constraints, logical `resourceRef`, tab name, column mapping, idempotency key, and manual-review failure policy.

The packet contains no OAuth tokens, API keys, cookies, authorization headers, spreadsheet IDs, or resource locator IDs. `resourceRef` is an opaque logical label only.

## Deterministic E2E Path

The test uses deterministic Plan and Build model fixtures with responses matching the reference packet. The Plan response has a valid Gmail trigger, attachment/read, transform, and Google Sheets append IR, all with complete phase/step references and `confirmable` readiness. The test auto-confirms it.

The Build response creates the corresponding inactive Gmail Trigger, Gmail, Google Sheets, and control nodes using definitions/versions read from the test MCP fixture. It declares unresolved resource/credential configuration as connection slots rather than values. The runtime test double receives the inactive artifact and selected review profile; Docker is not required for this required CI test.

## Review Catalog And Policy

The review E2E test provides a separate capability catalog and planning policy. It includes only the Gmail/Gmail attachment, Google Sheets read/append, Manual Trigger, and NoOp capabilities required by the packet. The review policy states that credentials and resource IDs may not be emitted, the artifact must be inactive, and unresolved operational configuration must remain a connection slot.

The existing default catalog/policy and production-safe profile are unchanged.

## OpenRouter Integration Path

After deterministic tests pass, run the same packet with OpenRouter by setting `OPENROUTER_API_KEY` and `TEACHONCE_PLAN_MODEL`. The run is opt-in and does not activate/import a workflow unless it reaches confirmed BuildService output and all existing local safety checks pass.

Record only safe diagnostics: stage, readiness, semantic validation locations/types/messages, and build/runtime diagnostics. Do not persist model prompts containing secrets, credentials, or resource IDs.

## Acceptance Criteria

- Deterministic test proves both Plan and Build model calls happen and the runtime receives an inactive credential-free Gmail-to-Sheets workflow.
- Default safe profile continues to reject Gmail/Google Sheets.
- Review profile accepts only the fixed review node types/versions grounded by the MCP test fixture.
- Reference packet is schema-valid and contains no secret-shaped values or resource IDs.
- OpenRouter integration runs only after deterministic tests are green and safely stops at draft/build failure without activation.
