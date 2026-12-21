# TeachOnce MVP Database Schema

This schema supports the first demo path: record a task, understand it, generate an n8n workflow, run a safe preview, request approval, execute, and audit the result.

The SVG data model uses entity names such as `WorkflowSpecification`. Database tables should use `snake_case`.

For the MongoDB + MinIO setup, MongoDB stores metadata and small JSON documents. MinIO stores large files such as rrweb replay JSON and workflow exports. The `*_ref` fields below are MinIO object keys.

This version is intentionally lean: 11 tables instead of an earlier 14-table draft, favoring a couple of JSON blob columns over many typed columns, and folding 1:1 child tables into their parent. `recorded_events`, `workflow_specifications`, and `connections` still line up with the versioned contracts in `ai/schemas/` (`feat/ai-contract-foundation` branch) for the fields that are actually required to build a Structured Interaction Packet or a WorkflowIR/n8n Artifact — see the notes per table below.

## Tables

### users

Stores people who can record, approve, edit, or administer workflows.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| email | text | Unique, required |
| role | text | `business_user`, `admin` |
| created_at | timestamptz | Required |

### workspaces

Groups workflows, recordings, and connections for one team or company.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| name | text | Required |
| owner_user_id | uuid | FK to `users.id` |
| created_at | timestamptz | Required |

### recording_sessions

Represents one recording started by a user. Folds in the earlier `rrweb_recordings` table (it was a 1:1 child with no reason to be separate).

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workspace_id | uuid | FK to `workspaces.id` |
| user_id | uuid | FK to `users.id` |
| task_name | text | Required |
| status | text | `recording`, `paused`, `completed`, `discarded`, `failed` |
| locale | text | Required by the AI contract's `Session` object |
| timezone | text | Required by the AI contract's `Session` object |
| rrweb_ref | text | Nullable MinIO key for the raw rrweb replay, example `rrweb/session-001/events.json` |
| event_count | integer | Number of raw rrweb events |
| privacy_reviewed_by_user | boolean | Required by the AI contract's `PrivacyStatus` — the recording cannot be sent to AI until this is `true` |
| privacy_credentials_included | boolean | Same `PrivacyStatus` object |
| privacy_allowed_for_ai | boolean | Same `PrivacyStatus` object |
| started_at | timestamptz | Required |
| finished_at | timestamptz | Nullable |

Screenshot storage (the earlier `screen_captures` table) is dropped for MVP — it is not part of the demo path and can be added back later.

### recorded_events

Stores normalized actions derived from rrweb replay data. Field names line up with `NormalizedAction` in `ai/schemas/interaction-packet.schema.json` closely enough to serialize directly into the `actions` array of a Structured Interaction Packet.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key, this is the contract's `actionId` |
| session_id | uuid | FK to `recording_sessions.id` |
| phase_id | text | Free-text phase label assigned by the recorder |
| phase_revision | integer | Defaults to 1 — MVP does not support live phase re-segmentation, so this is a constant, not a tracked revision history |
| sequence | integer | Required within the session |
| observed_at | timestamptz | Required |
| kind | text | One of `navigate`, `click`, `type`, `select`, `download`, `upload`, `submit`, `wait` (ActionKind enum) |
| payload | jsonb | Everything else the contract requires on `NormalizedAction`: `application`, `target`, `input`, `result`, `confidence`, `evidenceRefs`, `warnings`. Sensitive `input` values must be sent as `tokenRef`, never as raw `displayValue` |
| created_at | timestamptz | Required |

Unique on `(session_id, sequence)`. An earlier draft split `payload` into seven separate typed columns (`application`, `target`, `input`, `result`, `confidence`, `evidence_refs`, `warnings`) and added a dedicated `recording_phases` table with phase revision history — both were more structure than the MVP needs, since MongoDB does not require flattening nested JSON into columns, and the recorder does not support live phase editing yet.

### workflow_specifications

The central TeachOnce workflow record. `steps_json`/`n8n_workflow_json` are opaque blobs holding whatever AI returns (`WorkflowIR.steps` / `N8nArtifact.workflow`) — no need to also mirror every nested field (`irVersion`, `artifactVersion`, `validation`, `compilation`, ...) into its own column; read them out of the JSON in application code when needed. Folds in the earlier `goal_summaries` table (1:1 with a workflow).

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workspace_id | uuid | FK to `workspaces.id` |
| recording_session_id | uuid | FK to `recording_sessions.id`, nullable for template/chat-created workflows |
| title | text | Required |
| status | text | `draft`, `test`, `active`, `paused`, `failed`, `archived` |
| trigger | jsonb | Timer or event trigger |
| steps_json | jsonb | Shared workflow specification used by UI, agents, and n8n adapter |
| connection_refs | jsonb | Capability-scoped connection references used by the workflow |
| contract_version | text | Version of the shared workflow JSON contract |
| n8n_workflow_json | jsonb | Generated n8n workflow JSON |
| goal_summary_text | text | Nullable |
| goal_schedule | jsonb | Nullable |
| goal_conditions | jsonb | Nullable |
| goal_exceptions | jsonb | Nullable |
| goal_approval_rules | jsonb | Nullable |
| goal_output_destination | jsonb | Nullable |
| goal_confirmed_by_user_id | uuid | FK to `users.id`, nullable until confirmed |
| goal_confirmed_at | timestamptz | Nullable |
| created_by_user_id | uuid | FK to `users.id` |
| created_at | timestamptz | Required |
| updated_at | timestamptz | Required |

The `goal_*` columns have not been checked against `ai/schemas/clarification.schema.json` or the rest of `ai/schemas/process-draft.schema.json` (`assumptions`, `unknowns`, `riskFlags`, `observedEntities`) — treat their shape as provisional until that review happens.

### business_phases

Groups recorded actions into business-readable phases for review and editing.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workflow_spec_id | uuid | FK to `workflow_specifications.id` |
| name | text | Required |
| is_happy_path | boolean | Required (FR-02: mark the happy path separately from exceptions) |
| sequence | integer | Required within the workflow |
| actions_json | jsonb | Business actions shown in the visual editor for this phase |

`ai/schemas/process-draft.schema.json` also defines `sourcePhaseRefs`, `evidenceActionIds`, and `confidence` on its `BusinessPhase` object for full traceability back to `recorded_events`. Left out here to keep the MVP table lean; add them back if an actual consumer (for example, the editor agent) needs to trace a phase back to specific recorded actions.

### connections

Stores capability-scoped references to external services without exposing secrets to the AI.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key (internal) |
| workspace_id | uuid | FK to `workspaces.id` |
| connection_ref | text | The id embedded in `WorkflowStep.connectionRef`/`Trigger.connectionRef` so a workflow step can reference a connection. Application code should keep it matching `^conn_[A-Za-z0-9_-]+$`; not enforced as a DB constraint |
| provider | text | Example: `gmail`, `google_sheets` |
| capability | text | Should match an id in `ai/capability-catalog/mvp-capabilities.json`, for example `gmail.email_received`, `google_sheets.append_rows` |
| credential_ref | text | Reference held by the credential manager |
| status | text | `active`, `revoked`, `expired` |
| created_by_user_id | uuid | FK to `users.id` |
| created_at | timestamptz | Required |

The demo path confirmed by the capability catalog is **Gmail → Google Sheets** (`gmail.email_received`, `gmail.get_attachment`, `table.parse`, `table.remove_duplicates`, `approval.request`, `google_sheets.append_rows`), not the Outlook/Excel example in the top-level README. `credential_type` (for example `gmailOAuth2`) is looked up from the capability catalog by `capability` at the application layer rather than stored redundantly on every connection row.

### test_runs

Stores safe preview runs before production side effects are allowed.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workflow_spec_id | uuid | FK to `workflow_specifications.id` |
| mode | text | `mock`, `sample_data`, `read_only`, `isolated` |
| sample_input_ref | text | Nullable reference to sample data |
| side_effect_preview | jsonb | Planned reads, writes, messages, and deletions |
| result_status | text | `passed`, `failed`, `needs_review` |
| output_summary | text | Nullable |
| created_at | timestamptz | Required |

### approvals

Records human approval before real side effects or activation.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workflow_spec_id | uuid | FK to `workflow_specifications.id` |
| test_run_id | uuid | FK to `test_runs.id`, nullable |
| requested_by_user_id | uuid | FK to `users.id` |
| approved_by_user_id | uuid | FK to `users.id`, nullable |
| status | text | `pending`, `approved`, `rejected`, `cancelled` |
| reason | text | Nullable |
| requested_at | timestamptz | Required |
| decision_at | timestamptz | Nullable |

### executions

Stores real workflow runs after activation.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workflow_spec_id | uuid | FK to `workflow_specifications.id` |
| trigger_type | text | `timer`, `event`, `manual` |
| status | text | `queued`, `running`, `succeeded`, `failed`, `cancelled` |
| output_summary | text | Nullable |
| n8n_execution_ref | text | Nullable n8n execution ID/reference |
| started_at | timestamptz | Required |
| ended_at | timestamptz | Nullable |

### audit_events

Append-only audit trail for sensitive actions, edits, approvals, policy decisions, and executions.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workspace_id | uuid | FK to `workspaces.id` |
| actor_user_id | uuid | FK to `users.id`, nullable for system events |
| workflow_spec_id | uuid | FK to `workflow_specifications.id`, nullable |
| event_type | text | Example: `workflow_created`, `test_run_completed`, `approval_granted`, `workflow_executed` |
| payload | jsonb | Redacted event details |
| created_at | timestamptz | Required |

## Relationships

| Relationship | Meaning |
|---|---|
| `users 1:N workspaces` | A user can own workspaces |
| `workspaces 1:N recording_sessions` | Recordings belong to a workspace |
| `recording_sessions 1:N recorded_events` | A recording produces ordered normalized actions |
| `workspaces 1:N workflow_specifications` | A workspace owns workflows |
| `workflow_specifications 1:N business_phases` | One workflow is shown as ordered business phases |
| `workspaces 1:N connections` | Connections are scoped to a workspace |
| `workflow_specifications M:N connections` | MVP stores this as `connection_refs` instead of a join table |
| `workflow_specifications 1:N test_runs` | A workflow can be safely tested many times |
| `test_runs 0:N approvals` | A test result may require approval |
| `workflow_specifications 1:N executions` | Active workflows produce execution history |
| `workspaces 1:N audit_events` | Important actions are auditable |

## MVP Simplifications

- No `workflow_versions` table yet. Store the current `n8n_workflow_json` on `workflow_specifications`.
- No `workspace_members` or `workflow_shares` table yet. Add them when sharing is implemented.
- No connector catalog table yet. Capability ids and credential types are validated against `ai/capability-catalog/mvp-capabilities.json` at the application layer, not with a database table or FK.
- No `rrweb_events` table. Store raw rrweb replay JSON in MinIO and keep only `recording_sessions.rrweb_ref` in the database.
- No `screen_captures` table yet. Not part of the demo path; add it back if the recorder team needs editable screenshots before the hackathon demo.
- No dedicated `recording_phases` table. `recorded_events.phase_id`/`phase_revision` are plain columns (revision always 1) instead of a revisioned table, since MVP does not support live phase re-segmentation.
- `goal_summary_text` and the other `goal_*` columns on `workflow_specifications` have not been reconciled against the AI contracts yet. Treat their shape as provisional.
