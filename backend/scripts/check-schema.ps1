$schemaPath = Join-Path $PSScriptRoot '..\db\schema.sql'

if (-not (Test-Path $schemaPath)) {
  throw "Missing db/schema.sql"
}

$schema = Get-Content -Raw $schemaPath

$tables = @(
  'users',
  'workspaces',
  'recording_sessions',
  'rrweb_recordings',
  'screen_captures',
  'recorded_events',
  'workflow_specifications',
  'goal_summaries',
  'business_phases',
  'connections',
  'test_runs',
  'approvals',
  'executions',
  'audit_events'
)

foreach ($table in $tables) {
  if ($schema -notmatch "CREATE TABLE IF NOT EXISTS $table\s*\(") {
    throw "Missing table: $table"
  }
}

$required = @(
  'FOREIGN KEY \(workspace_id\) REFERENCES workspaces\(id\)',
  'FOREIGN KEY \(user_id\) REFERENCES users\(id\)',
  'FOREIGN KEY \(session_id\) REFERENCES recording_sessions\(id\)',
  'FOREIGN KEY \(workflow_spec_id\) REFERENCES workflow_specifications\(id\)',
  'rrweb_ref TEXT',
  'image_ref TEXT',
  'normalized_payload JSONB',
  'n8n_workflow_json JSONB',
  'side_effect_preview JSONB'
)

foreach ($pattern in $required) {
  if ($schema -notmatch $pattern) {
    throw "Missing schema pattern: $pattern"
  }
}

if ($schema -match 'CREATE TABLE IF NOT EXISTS workflow_versions') {
  throw "workflow_versions should not exist in MVP schema"
}

if ($schema -match 'CREATE TABLE IF NOT EXISTS rrweb_events') {
  throw "rrweb_events should not exist when raw rrweb is stored in MinIO"
}

if ($schema -match 'redacted_payload') {
  throw "recorded_events should use normalized_payload after rrweb raw storage moved to MinIO"
}

'Schema check passed'
