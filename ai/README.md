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
git diff --check -- ai/src/teachonce_ai ai/tests ai/fixtures ai/README.md
```

## Local runtime

The local build path is import-only. It uses these process environment variables;
keep the OpenRouter key outside source, fixtures, prompts, and logs:

```text
OPENROUTER_API_KEY
TEACHONCE_PLAN_MODEL=thinkingmachines/inkling:free
TEACHONCE_BUILD_MODEL=google/gemma-4-31b-it:free
```

The n8n runtime is pinned to Docker image `n8nio/n8n:2.38.7` in container
`n8n`, with named volume `n8n_data`. Do not replace the image tag with
`latest`. The adapter checks the container version and imports workflows with
`active: false`; it does not execute or activate them.

### Local pipeline

Run from the repository root with a backend interaction packet. Set the
OpenRouter variables above for live model calls. `--model-fixture` is only for
local tests and offline demos; it uses no credentials or network calls.

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --manual-review --output-dir local-pipeline-output
```

Manual review writes `workflow-draft.json` and `result.json` to the output
directory, then stops. To continue, save a valid `WorkflowConfirmation` JSON
that matches that persisted draft's ID, revision, hash, catalog, and policy:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --manual-review --confirmation confirmation.json \
  --output-dir local-pipeline-output
```

For local demos, auto-confirm creates the same validated confirmation with
actor `local-auto-confirm` and a UTC timestamp before building:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --auto-confirm --import-inactive --output-dir local-pipeline-output
```

`--import-inactive` is rejected for draft-only manual review. It only imports
an `active: false` workflow after confirmation and a successful build. The
pipeline has no credential binding, activation, or execution behavior.

The manual Docker smoke is opt-in and is not part of the unit-test suite. With
the pinned local container already running, use:

```bash
TEACHONCE_RUN_DOCKER_SMOKE=1 uv run --python 3.12 --no-project \
  --with-editable './ai[test]' python ai/tests/manual/import_inactive_smoke.py
```

This milestone does not provide credential binding, manual execution,
execution-log retrieval, activation, rollback, n8n Cloud integration, or
production orchestration. Backend packet ingress, persistence, confirmation
transport, RAG transport, and OAuth MCP transport are also deferred. Gmail,
Google Sheets, HTTP Request, Code, and other external-side-effect nodes remain
prohibited by policy v1.

## Changing a contract

Update the Pydantic model, regenerate JSON Schema, update the golden fixtures, and run the full verification command. Compatible additions increment the minor version. Breaking changes increment the major version and require coordinated consumer migration.
