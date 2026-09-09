# TeachOnce MVP Database Schema

This schema supports the first demo path: record a task, understand it, generate an n8n workflow, run a safe preview, request approval, execute, and audit the result.

The SVG data model uses entity names such as `WorkflowSpecification`. Database tables should use `snake_case`.

For the MongoDB + MinIO setup, MongoDB stores metadata and small JSON documents. MinIO stores large files such as rrweb replay JSON, screenshots, sample inputs, and workflow exports. The `*_ref` fields below are MinIO object keys.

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

Represents one recording started by a user.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workspace_id | uuid | FK to `workspaces.id` |
| user_id | uuid | FK to `users.id` |
| task_name | text | Required |
| status | text | `recording`, `paused`, `completed`, `discarded`, `failed` |
| started_at | timestamptz | Required |
| ended_at | timestamptz | Nullable |

### rrweb_recordings

Stores metadata for one rrweb replay file. The raw rrweb event array is stored in MinIO, not in the database.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| session_id | uuid | FK to `recording_sessions.id`, unique |
| rrweb_ref | text | MinIO key, example `rrweb/session-001/events.json` |
| event_count | integer | Number of raw rrweb events |
| duration_ms | integer | Nullable recording duration |
| redaction_status | text | `pending`, `redacted`, `failed` |
| created_at | timestamptz | Required |

### recorded_events

Stores normalized business events derived from rrweb replay data.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| session_id | uuid | FK to `recording_sessions.id` |
| event_type | text | Example: `download_file`, `read_table`, `update_spreadsheet` |
| source_app | text | Example: `outlook`, `browser`, `spreadsheet` |
| normalized_payload | jsonb | Compact action data for AI/workflow generation |
| display_order | integer | Required within the session |
| created_at | timestamptz | Required |

### workflow_specifications

The central TeachOnce workflow record. It stores the human-readable workflow contract and the generated n8n JSON for MVP.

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
| created_by_user_id | uuid | FK to `users.id` |
| created_at | timestamptz | Required |
| updated_at | timestamptz | Required |

### goal_summaries

Stores the confirmed business goal and missing rules collected from the user.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workflow_spec_id | uuid | FK to `workflow_specifications.id`, unique |
| summary_text | text | Required |
| schedule | jsonb | Nullable |
| conditions | jsonb | Nullable |
| exceptions | jsonb | Nullable |
| approval_rules | jsonb | Nullable |
| output_destination | jsonb | Nullable |
| confirmed_by_user_id | uuid | FK to `users.id`, nullable until confirmed |
| confirmed_at | timestamptz | Nullable |

### business_phases

Groups low-level events into business-readable phases for review and editing.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workflow_spec_id | uuid | FK to `workflow_specifications.id` |
| phase_name | text | Required |
| is_happy_path | boolean | Required |
| display_order | integer | Required within the workflow |
| actions_json | jsonb | Business actions in this phase |

### screen_captures

Stores editable screenshot metadata. Screenshot image files are stored in MinIO.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| session_id | uuid | FK to `recording_sessions.id` |
| phase_id | uuid | FK to `business_phases.id`, nullable until phases are generated |
| timestamp_ms | bigint | Capture timestamp |
| trigger | text | `before`, `after`, `manual` |
| page_url | text | Nullable |
| image_ref | text | MinIO key, example `screenshots/session-001/capture-001.jpg` |
| redaction_json | jsonb | User/system redaction state |
| edited_by_user_id | uuid | FK to `users.id`, nullable |
| edited_at | timestamptz | Nullable |
| created_at | timestamptz | Required |

### connections

Stores capability-scoped references to external services without exposing secrets to the AI.

| Column | Type | Notes |
|---|---|---|
| id | uuid | Primary key |
| workspace_id | uuid | FK to `workspaces.id` |
| provider | text | Example: `outlook`, `google_sheets`, `slack`, `n8n` |
| capability | text | Example: `read_email_attachments`, `update_spreadsheet`, `send_notification` |
| credential_ref | text | Reference held by the credential manager |
| status | text | `active`, `revoked`, `expired` |
| created_by_user_id | uuid | FK to `users.id` |
| created_at | timestamptz | Required |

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
| `recording_sessions 1:1 rrweb_recordings` | A recording has one rrweb replay file in MinIO |
| `recording_sessions 1:N screen_captures` | A recording has editable screenshots stored in MinIO |
| `recording_sessions 1:N recorded_events` | A recording produces ordered normalized business events |
| `workspaces 1:N workflow_specifications` | A workspace owns workflows |
| `workflow_specifications 1:1 goal_summaries` | One confirmed goal per workflow |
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
- No connector catalog table yet. Keep supported capabilities in code/config until the list grows.
- No `rrweb_events` table. Store raw rrweb replay JSON in MinIO and keep only `rrweb_recordings.rrweb_ref` in the database.
