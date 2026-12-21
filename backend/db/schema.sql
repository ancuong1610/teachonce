CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL CHECK (role IN ('business_user', 'admin')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workspaces (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  owner_user_id UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (owner_user_id) REFERENCES users(id)
);

-- Folds the earlier rrweb_recordings table in (it was a 1:1 child with no
-- reason to be separate). Screenshot storage (screen_captures) is dropped for
-- MVP; it is not needed by the demo path and can come back later.
CREATE TABLE IF NOT EXISTS recording_sessions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id UUID NOT NULL,
  user_id UUID NOT NULL,
  task_name TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('recording', 'paused', 'completed', 'discarded', 'failed')),
  locale TEXT NOT NULL,
  timezone TEXT NOT NULL,
  rrweb_ref TEXT,
  event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
  privacy_reviewed_by_user BOOLEAN NOT NULL DEFAULT false,
  privacy_credentials_included BOOLEAN NOT NULL DEFAULT false,
  privacy_allowed_for_ai BOOLEAN NOT NULL DEFAULT false,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ,
  FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
  FOREIGN KEY (user_id) REFERENCES users(id)
);

-- Matches `NormalizedAction` in ai/schemas/interaction-packet.schema.json closely
-- enough to serialize directly into a Structured Interaction Packet, without a
-- dedicated phase-revisioning table: `phase_revision` just stays 1 for MVP,
-- since the recorder does not support live phase re-segmentation yet.
-- `payload` holds the remaining contract fields (application, target, input,
-- result, confidence, evidenceRefs, warnings) as one nested object.
CREATE TABLE IF NOT EXISTS recorded_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id UUID NOT NULL,
  phase_id TEXT NOT NULL,
  phase_revision INTEGER NOT NULL DEFAULT 1,
  sequence INTEGER NOT NULL,
  observed_at TIMESTAMPTZ NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('navigate', 'click', 'type', 'select', 'download', 'upload', 'submit', 'wait')),
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (session_id) REFERENCES recording_sessions(id),
  UNIQUE (session_id, sequence)
);

-- `steps_json`/`n8n_workflow_json` are opaque blobs holding whatever AI returns
-- (WorkflowIR.steps / N8nArtifact.workflow). Fold in the earlier goal_summaries
-- table (1:1 with a workflow, no reason to be separate).
CREATE TABLE IF NOT EXISTS workflow_specifications (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id UUID NOT NULL,
  recording_session_id UUID,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('draft', 'test', 'active', 'paused', 'failed', 'archived')),
  trigger JSONB NOT NULL DEFAULT '{}'::jsonb,
  steps_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  connection_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
  contract_version TEXT NOT NULL DEFAULT 'v1',
  n8n_workflow_json JSONB,
  goal_summary_text TEXT,
  goal_schedule JSONB,
  goal_conditions JSONB,
  goal_exceptions JSONB,
  goal_approval_rules JSONB,
  goal_output_destination JSONB,
  goal_confirmed_by_user_id UUID,
  goal_confirmed_at TIMESTAMPTZ,
  created_by_user_id UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
  FOREIGN KEY (recording_session_id) REFERENCES recording_sessions(id),
  FOREIGN KEY (created_by_user_id) REFERENCES users(id),
  FOREIGN KEY (goal_confirmed_by_user_id) REFERENCES users(id)
);

-- Matches `BusinessPhase` in ai/schemas/process-draft.schema.json for the
-- fields TeachOnce actually displays/edits. Traceability fields the contract
-- also defines (sourcePhaseRefs, evidenceActionIds, confidence) are left out
-- of the MVP schema; add them back if a consumer actually needs them.
CREATE TABLE IF NOT EXISTS business_phases (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_spec_id UUID NOT NULL,
  name TEXT NOT NULL,
  is_happy_path BOOLEAN NOT NULL DEFAULT true,
  sequence INTEGER NOT NULL,
  actions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id),
  UNIQUE (workflow_spec_id, sequence)
);

-- `connection_ref` is the only addition beyond the original design: it is the
-- id embedded in WorkflowStep.connectionRef / Trigger.connectionRef, so a
-- workflow step must be able to reference a connection by a stable string.
-- Pattern (`^conn_[A-Za-z0-9_-]+$`) is validated in application code, not a
-- DB constraint. `capability` values come from ai/capability-catalog/mvp-capabilities.json.
CREATE TABLE IF NOT EXISTS connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id UUID NOT NULL,
  connection_ref TEXT NOT NULL UNIQUE,
  provider TEXT NOT NULL,
  capability TEXT NOT NULL,
  credential_ref TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active', 'revoked', 'expired')),
  created_by_user_id UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
  FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS test_runs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_spec_id UUID NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('mock', 'sample_data', 'read_only', 'isolated')),
  sample_input_ref TEXT,
  side_effect_preview JSONB NOT NULL DEFAULT '{}'::jsonb,
  result_status TEXT NOT NULL CHECK (result_status IN ('passed', 'failed', 'needs_review')),
  output_summary TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id)
);

CREATE TABLE IF NOT EXISTS approvals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_spec_id UUID NOT NULL,
  test_run_id UUID,
  requested_by_user_id UUID NOT NULL,
  approved_by_user_id UUID,
  status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
  reason TEXT,
  requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  decision_at TIMESTAMPTZ,
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id),
  FOREIGN KEY (test_run_id) REFERENCES test_runs(id),
  FOREIGN KEY (requested_by_user_id) REFERENCES users(id),
  FOREIGN KEY (approved_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS executions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_spec_id UUID NOT NULL,
  trigger_type TEXT NOT NULL CHECK (trigger_type IN ('timer', 'event', 'manual')),
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
  output_summary TEXT,
  n8n_execution_ref TEXT,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  ended_at TIMESTAMPTZ,
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id)
);

CREATE TABLE IF NOT EXISTS audit_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id UUID NOT NULL,
  actor_user_id UUID,
  workflow_spec_id UUID,
  event_type TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
  FOREIGN KEY (actor_user_id) REFERENCES users(id),
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id)
);

CREATE INDEX IF NOT EXISTS idx_recording_sessions_workspace_id ON recording_sessions(workspace_id);
CREATE INDEX IF NOT EXISTS idx_recorded_events_session_id ON recorded_events(session_id);
CREATE INDEX IF NOT EXISTS idx_workflow_specifications_workspace_id ON workflow_specifications(workspace_id);
CREATE INDEX IF NOT EXISTS idx_business_phases_workflow_spec_id ON business_phases(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_connections_workspace_id ON connections(workspace_id);
CREATE INDEX IF NOT EXISTS idx_test_runs_workflow_spec_id ON test_runs(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_approvals_workflow_spec_id ON approvals(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_executions_workflow_spec_id ON executions(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_audit_events_workspace_id ON audit_events(workspace_id);
