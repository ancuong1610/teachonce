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

Run from the repository root:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.contracts.schema_export
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts -v
uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai
git diff --exit-code -- ai/schemas
```

## Changing a contract

Update the Pydantic model, regenerate JSON Schema, update the golden fixtures, and run the full verification command. Compatible additions increment the minor version. Breaking changes increment the major version and require coordinated consumer migration.
