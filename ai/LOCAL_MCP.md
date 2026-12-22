# Local read-only MCP build validation

Run commands from the repository/worktree root. The supported runtime is the local
Docker container `n8n`, running a supported n8n version (see `src/teachonce_ai/n8n_versions.py`). The
bridge reads and checks this version before exporting metadata.

## Lifecycle and grounding

`LocalN8nMcpClient` is a context manager. One build owns one stdio server process,
one exported catalog and one MCP session; context exit closes the process, even
after a tool error. Manual planning does not start Docker or MCP.

The catalog uses a unique temporary export path, removes that export, and retains
schemas in memory. Failed refreshes leave the previous snapshot intact. Discovery
retains configuration types, options, defaults, display conditions and nested
collections after sanitizing secret-shaped metadata. `versionProperties` maps
each node version to its schema so older exports cannot be overwritten by newer
versions. `properties` is the last exported variant; use `versionProperties` when
choosing a specific version.

Build provenance records the snapshot hash, MCP implementation metadata version
and retrieved node type IDs. Schema discovery failures, validation errors and
validation transport exceptions prevent an importable result. The existing
confirmation and inactive-import policy is still applied separately.

## Validation scope

This is a **static validator**, not the n8n execution engine. It checks exported
node versions, parameter names, primitive types, numeric bounds, static options,
basic display conditions, required fields, collections, fixed collections and
typed assignments. Graph checks reject malformed edges, duplicate/invalid node
names and unknown connection endpoints.

Unsupported parameter types, unsupported display conditions and dynamic option
values fail closed when encountered. Expressions are detected, never evaluated;
candidates containing runtime expressions are rejected because their correctness
cannot be established here. Resource/credential lookup and remote API semantics
are outside this bridge's scope. These checks do not claim that arbitrary n8n
workflows are executable or business-correct.

The bridge exposes only catalog discovery and static validation tools. Workflow
import is performed by the existing CLI runtime, not an MCP tool.

## Verification

Offline suite (no Docker, network or model credentials):

```sh
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q
uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests
git diff --check
```

The stdio tests launch a local fixture MCP subprocess and verify one process per
context, empty/single/multiple search responses, error sanitization and process
cleanup. Pipeline tests inject a catalog instead of calling Docker.

Opt-in, read-only Docker schema/validation smoke:

```sh
TEACHONCE_DOCKER_SMOKE=1 uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_docker_mcp_smoke.py -v
```

End-to-end fixture build:

```sh
uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.local_pipeline --packet ai/fixtures/backend/interaction-packet.json --auto-confirm --model-fixture --output-dir local-pipeline-output
```

Adding `--import-inactive` creates one inactive Manual Trigger → No Operation draft
in local n8n. It does not execute the workflow. The fixture model deliberately
returns this small workflow; this is not a Gmail-to-Sheets or real-model test.

Real-model runs require `OPENROUTER_API_KEY` and `TEACHONCE_PLAN_MODEL` in the
environment. The current MCP 1.10.x dependency can emit an upstream
`IncompleteFieldDefinitionWarning` on stderr with newer pydantic-settings; the
tested stdio calls still succeed. No warning suppression is applied.
## Review-only Gmail to Sheets reference

The backend reference packet is
`ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json`. Its required,
deterministic CI test proves the packet passes through PlanService, confirmation,
BuildService, MCP validation, and an inactive runtime import:

```sh
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  pytest ai/tests/test_gmail_to_sheets_e2e.py -v
```

The deterministic model is the backend contract gate. It does not call a network
model and never binds credentials or runtime resource IDs.

After that test passes, run the same packet with OpenRouter to inspect real model
behavior. Both environment variables are required:

```sh
export OPENROUTER_API_KEY='<configured outside the packet>'
export TEACHONCE_PLAN_MODEL='openai/gpt-4.1-mini'

uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json \
  --auto-confirm --review-only --import-inactive \
  --output-dir gmail-to-sheets-openrouter
```

`--review-only` requires `--import-inactive`. A real-model result may vary: `draft`
means planning stopped before BuildService, `build_failed` means BuildService or MCP
rejected the candidate, and `imported` means n8n received an inactive workflow.
Review-only mode never binds credentials or activates the workflow.

To choose which review catalog and policy to load, pass `--review-task`
(`gmail-to-sheets` by default, or `gmail-to-excel`). For example:

```sh
uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/gmail-to-excel-e2e-interaction-packet.json \
  --manual-review --review-only --review-task gmail-to-excel \
  --output-dir gmail-to-excel-review
```

For `gmail-to-excel`, policy `policy_start_is_user_choice` prohibits starting
automatically on a new email (`gmailTrigger` and `scheduleTrigger` are not in
the catalog). The draft always starts manually with `workflow.manual_start`
(`n8n-nodes-base.manualTrigger` v1); the user sets a schedule later in a
setting. The review flow is: start → `gmail.search_messages`
(`n8n-nodes-base.gmail` v2.2, `message`/`getAll` with the user query wrapped in
parentheses and compiler-appended `-label:teachonce-processed`) →
branch 1 (`y=0`): `n8n.map_fields` (`n8n-nodes-base.set` v3.4 manual assignments) →
`microsoft_excel.append_rows`;
branch 2 (`y=240`, runs after branch 1 completes in execution order v1):
`gmail.mark_processed` (`n8n-nodes-base.gmail` v2.2, `message`/`addLabels`) →
`gmail.send_message` (`executeOnce: true`).

Known limit: Excel writes all rows at once, but labels are added one email at a
time, so if labelling fails halfway the remaining rows are added again on the
next run.

Only the compiler may emit strict field references of the exact form
`={{ $json.NAME }}` (where `NAME` matches `[A-Za-z_][A-Za-z0-9_]{0,63}`).
Catalog constants and model outputs reject every expression, including field
references.

Note: `*.sharepoint.com` workbooks are not supported yet.

## Adding a review capability

A new packet domain needs four catalog/test additions: a capability/version, its
normalized application host, one approved n8n node binding with allowed versions,
and a deterministic fixture proving the mapping. No Python source mapping is
required. The bound node must also exist in the local MCP catalog at an allowed
version.

Static review proves only contract, graph, and local node-schema compatibility.
Remote API correctness still requires sandbox credentials and separate, explicit
execution approval.
