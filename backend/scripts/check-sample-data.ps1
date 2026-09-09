param(
  [string]$Path = (Join-Path $PSScriptRoot '..\docs\example\mongodb-minio-recording-sample.json')
)

function Fail($Message) {
  throw $Message
}

function Require($Condition, $Message) {
  if (-not $Condition) {
    Fail $Message
  }
}

function HasProp($Object, $Name) {
  return $null -ne $Object -and ($Object.PSObject.Properties.Name -contains $Name)
}

function GetProp($Object, $Name) {
  if (-not (HasProp $Object $Name)) {
    return $null
  }

  return $Object.PSObject.Properties[$Name].Value
}

function AsArray($Value) {
  if ($null -eq $Value) {
    return @()
  }

  return @($Value)
}

function IdSet($Items) {
  $set = @{}

  foreach ($item in @(AsArray $Items)) {
    if (HasProp $item '_id') {
      $set[[string]$item._id] = $true
    }
  }

  return $set
}

function RequireId($Set, $Id, $Label) {
  Require (-not [string]::IsNullOrWhiteSpace([string]$Id)) "$Label is missing"
  Require ($Set.ContainsKey([string]$Id)) "$Label references missing id: $Id"
}

function RequireOptionalId($Set, $Id, $Label) {
  if ([string]::IsNullOrWhiteSpace([string]$Id)) {
    return
  }

  Require ($Set.ContainsKey([string]$Id)) "$Label references missing id: $Id"
}

function RequireMinioRef($Set, $Ref, $Label) {
  Require (-not [string]::IsNullOrWhiteSpace([string]$Ref)) "$Label is missing"
  Require ($Set.ContainsKey([string]$Ref)) "$Label references missing MinIO object: $Ref"
}

if (-not (Test-Path $Path)) {
  Fail "Missing sample data file: $Path"
}

$raw = Get-Content -Raw $Path
$sample = $raw | ConvertFrom-Json

Require (HasProp $sample 'minioObjects') 'Missing top-level minioObjects'
Require (HasProp $sample 'mongoCollections') 'Missing top-level mongoCollections'

$collections = $sample.mongoCollections
$requiredCollections = @(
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

foreach ($name in $requiredCollections) {
  Require (HasProp $collections $name) "Missing collection: $name"
}

$minimumCounts = @{
  users = 1
  workspaces = 1
  recording_sessions = 1
  rrweb_recordings = 1
  screen_captures = 1
  recorded_events = 1
  workflow_specifications = 1
  goal_summaries = 1
  business_phases = 1
  connections = 1
  test_runs = 1
  approvals = 1
  audit_events = 1
}

foreach ($entry in $minimumCounts.GetEnumerator()) {
  $items = @(AsArray (GetProp $collections $entry.Key))
  Require ($items.Count -ge $entry.Value) "$($entry.Key) should have at least $($entry.Value) item(s)"
}

Require (-not (HasProp $collections 'rrweb_events')) 'Do not store raw rrweb_events in MongoDB; use rrweb_recordings.rrwebRef'

$minioKeys = @{}
foreach ($object in @(AsArray $sample.minioObjects)) {
  Require (HasProp $object 'objectKey') 'MinIO object is missing objectKey'
  $minioKeys[[string]$object.objectKey] = $true
}

Require ($minioKeys.Count -gt 0) 'minioObjects should not be empty'

$users = @(AsArray (GetProp $collections 'users'))
$workspaces = @(AsArray (GetProp $collections 'workspaces'))
$sessions = @(AsArray (GetProp $collections 'recording_sessions'))
$rrwebRecordings = @(AsArray (GetProp $collections 'rrweb_recordings'))
$captures = @(AsArray (GetProp $collections 'screen_captures'))
$recordedEvents = @(AsArray (GetProp $collections 'recorded_events'))
$workflows = @(AsArray (GetProp $collections 'workflow_specifications'))
$goals = @(AsArray (GetProp $collections 'goal_summaries'))
$phases = @(AsArray (GetProp $collections 'business_phases'))
$connections = @(AsArray (GetProp $collections 'connections'))
$testRuns = @(AsArray (GetProp $collections 'test_runs'))
$approvals = @(AsArray (GetProp $collections 'approvals'))
$executions = @(AsArray (GetProp $collections 'executions'))
$auditEvents = @(AsArray (GetProp $collections 'audit_events'))

$userIds = IdSet $users
$workspaceIds = IdSet $workspaces
$sessionIds = IdSet $sessions
$workflowIds = IdSet $workflows
$phaseIds = IdSet $phases
$connectionIds = IdSet $connections
$testRunIds = IdSet $testRuns
$approvalIds = IdSet $approvals

foreach ($workspace in $workspaces) {
  RequireId $userIds $workspace.ownerUserId 'workspaces.ownerUserId'
}

foreach ($session in $sessions) {
  RequireId $workspaceIds $session.workspaceId 'recording_sessions.workspaceId'
  RequireId $userIds $session.userId 'recording_sessions.userId'
}

foreach ($recording in $rrwebRecordings) {
  RequireId $sessionIds $recording.sessionId 'rrweb_recordings.sessionId'
  RequireMinioRef $minioKeys $recording.rrwebRef 'rrweb_recordings.rrwebRef'
}

foreach ($capture in $captures) {
  RequireId $sessionIds $capture.sessionId 'screen_captures.sessionId'
  RequireOptionalId $phaseIds $capture.phaseId 'screen_captures.phaseId'
  RequireMinioRef $minioKeys $capture.imageRef 'screen_captures.imageRef'
  Require (-not (HasProp $capture 'data')) 'screen_captures should store imageRef, not inline screenshot data'
}

foreach ($event in $recordedEvents) {
  RequireId $sessionIds $event.sessionId 'recorded_events.sessionId'
  Require (HasProp $event 'normalizedPayload') 'recorded_events.normalizedPayload is missing'
  Require (-not (HasProp $event 'redactedPayload')) 'recorded_events should use normalizedPayload, not redactedPayload'
}

foreach ($workflow in $workflows) {
  RequireId $workspaceIds $workflow.workspaceId 'workflow_specifications.workspaceId'
  RequireId $sessionIds $workflow.recordingSessionId 'workflow_specifications.recordingSessionId'
  RequireId $userIds $workflow.createdByUserId 'workflow_specifications.createdByUserId'

  foreach ($connectionRef in @(AsArray $workflow.connectionRefs)) {
    RequireId $connectionIds $connectionRef.connectionId 'workflow_specifications.connectionRefs.connectionId'
  }
}

foreach ($goal in $goals) {
  RequireId $workflowIds $goal.workflowSpecId 'goal_summaries.workflowSpecId'
  RequireOptionalId $userIds $goal.confirmedByUserId 'goal_summaries.confirmedByUserId'
}

foreach ($phase in $phases) {
  RequireId $workflowIds $phase.workflowSpecId 'business_phases.workflowSpecId'
}

foreach ($connection in $connections) {
  RequireId $workspaceIds $connection.workspaceId 'connections.workspaceId'
  RequireId $userIds $connection.createdByUserId 'connections.createdByUserId'
}

foreach ($testRun in $testRuns) {
  RequireId $workflowIds $testRun.workflowSpecId 'test_runs.workflowSpecId'
  RequireMinioRef $minioKeys $testRun.sampleInputRef 'test_runs.sampleInputRef'
}

foreach ($approval in $approvals) {
  RequireId $workflowIds $approval.workflowSpecId 'approvals.workflowSpecId'
  RequireId $testRunIds $approval.testRunId 'approvals.testRunId'
  RequireId $userIds $approval.requestedByUserId 'approvals.requestedByUserId'
  RequireOptionalId $userIds $approval.approvedByUserId 'approvals.approvedByUserId'
}

foreach ($execution in $executions) {
  RequireId $workflowIds $execution.workflowSpecId 'executions.workflowSpecId'
  RequireOptionalId $approvalIds $execution.approvalId 'executions.approvalId'
}

foreach ($auditEvent in $auditEvents) {
  RequireId $workspaceIds $auditEvent.workspaceId 'audit_events.workspaceId'
  RequireOptionalId $userIds $auditEvent.actorUserId 'audit_events.actorUserId'
  RequireOptionalId $workflowIds $auditEvent.workflowSpecId 'audit_events.workflowSpecId'
}

"Sample data check passed"
"Collections checked: $($requiredCollections.Count)"
"MinIO objects checked: $($minioKeys.Count)"
