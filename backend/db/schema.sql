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

CREATE TABLE IF NOT EXISTS recording_sessions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id UUID NOT NULL,
  user_id UUID NOT NULL,
  task_name TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('recording', 'paused', 'completed', 'discarded', 'failed')),
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  ended_at TIMESTAMPTZ,
  FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
  FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS rrweb_recordings (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id UUID NOT NULL UNIQUE,
  rrweb_ref TEXT NOT NULL,
  event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
  duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
  redaction_status TEXT NOT NULL CHECK (redaction_status IN ('pending', 'redacted', 'failed')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (session_id) REFERENCES recording_sessions(id)
);

CREATE TABLE IF NOT EXISTS recorded_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id UUID NOT NULL,
  event_type TEXT NOT NULL,
  source_app TEXT NOT NULL,
  normalized_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  display_order INTEGER NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (session_id) REFERENCES recording_sessions(id),
  UNIQUE (session_id, display_order)
);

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
  created_by_user_id UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
  FOREIGN KEY (recording_session_id) REFERENCES recording_sessions(id),
  FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS goal_summaries (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_spec_id UUID NOT NULL UNIQUE,
  summary_text TEXT NOT NULL,
  schedule JSONB,
  conditions JSONB,
  exceptions JSONB,
  approval_rules JSONB,
  output_destination JSONB,
  confirmed_by_user_id UUID,
  confirmed_at TIMESTAMPTZ,
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id),
  FOREIGN KEY (confirmed_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS business_phases (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_spec_id UUID NOT NULL,
  phase_name TEXT NOT NULL,
  is_happy_path BOOLEAN NOT NULL DEFAULT true,
  display_order INTEGER NOT NULL,
  actions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  FOREIGN KEY (workflow_spec_id) REFERENCES workflow_specifications(id),
  UNIQUE (workflow_spec_id, display_order)
);

CREATE TABLE IF NOT EXISTS screen_captures (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id UUID NOT NULL,
  phase_id UUID,
  timestamp_ms BIGINT NOT NULL,
  trigger TEXT NOT NULL CHECK (trigger IN ('before', 'after', 'manual')),
  page_url TEXT,
  image_ref TEXT NOT NULL,
  redaction_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  edited_by_user_id UUID,
  edited_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (session_id) REFERENCES recording_sessions(id),
  FOREIGN KEY (phase_id) REFERENCES business_phases(id),
  FOREIGN KEY (edited_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id UUID NOT NULL,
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
CREATE INDEX IF NOT EXISTS idx_rrweb_recordings_session_id ON rrweb_recordings(session_id);
CREATE INDEX IF NOT EXISTS idx_recorded_events_session_id ON recorded_events(session_id);
CREATE INDEX IF NOT EXISTS idx_workflow_specifications_workspace_id ON workflow_specifications(workspace_id);
CREATE INDEX IF NOT EXISTS idx_business_phases_workflow_spec_id ON business_phases(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_screen_captures_session_id ON screen_captures(session_id);
CREATE INDEX IF NOT EXISTS idx_screen_captures_phase_id ON screen_captures(phase_id);
CREATE INDEX IF NOT EXISTS idx_connections_workspace_id ON connections(workspace_id);
CREATE INDEX IF NOT EXISTS idx_test_runs_workflow_spec_id ON test_runs(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_approvals_workflow_spec_id ON approvals(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_executions_workflow_spec_id ON executions(workflow_spec_id);
CREATE INDEX IF NOT EXISTS idx_audit_events_workspace_id ON audit_events(workspace_id);
