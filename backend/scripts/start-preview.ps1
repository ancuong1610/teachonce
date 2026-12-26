[CmdletBinding()]
param(
    [string]$PythonPath,
    [string]$EnvFile,
    [string]$N8nContainer = 'teachonce-sprint4-n8n',
    [switch]$CheckOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Resolve repository root relative to this script (backend/scripts -> backend -> repo root).
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$BackendDir = Join-Path $RepoRoot 'backend'
$AiSrcDir = Join-Path (Join-Path $RepoRoot 'ai') 'src'
$DashboardDir = Join-Path (Join-Path $RepoRoot 'packages') 'dashboard'

if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $PythonPath = Join-Path (Join-Path (Join-Path $BackendDir '.venv') 'Scripts') 'python.exe'
}
elseif (-not [System.IO.Path]::IsPathRooted($PythonPath)) {
    $PythonPath = Join-Path $RepoRoot $PythonPath
}

if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $EnvFile = Join-Path $BackendDir '.env'
}
elseif (-not [System.IO.Path]::IsPathRooted($EnvFile)) {
    $EnvFile = Join-Path $RepoRoot $EnvFile
}

function Fail {
    param([string]$Message)
    Write-Error $Message -ErrorAction Continue
    exit 1
}

function Resolve-NativeCodex {
    $candidates = @()
    foreach ($name in @('codex.exe', 'codex')) {
        $cmds = @(Get-Command -Name $name -CommandType Application -All -ErrorAction SilentlyContinue)
        foreach ($cmd in $cmds) {
            if ($cmd.Source -and (Test-Path -LiteralPath $cmd.Source -PathType Leaf)) {
                $ext = [System.IO.Path]::GetExtension($cmd.Source)
                if ($ext -and $ext.Equals('.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
                    $candidates += $cmd.Source
                }
            }
        }
    }

    if ($candidates.Count -eq 0) {
        return $null
    }

    # Prefer a non-WindowsApps native executable if multiple exist (avoids stale alias after app updates).
    $native = $candidates | Where-Object { $_ -notmatch '\\WindowsApps\\' } | Select-Object -First 1
    if ($native) {
        return $native
    }

    return ($candidates | Select-Object -First 1)
}

function Test-TcpPortOpen {
    param(
        [string]$HostName = '127.0.0.1',
        [int]$Port,
        [int]$TimeoutMs = 1000
    )

    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            return $false
        }
        $null = $client.EndConnect($async)
        return $true
    }
    catch {
        return $false
    }
    finally {
        $client.Close()
    }
}

function Wait-HttpReady {
    param(
        [string]$Url,
        [int]$TimeoutSeconds = 15
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            if ([int]$resp.StatusCode -eq 200) {
                return $true
            }
        }
        catch {
            # Ignore transient connection errors until deadline expires.
        }
        Start-Sleep -Milliseconds 300
    }
    return $false
}

# 1. Check Python executable.
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    Fail @"
Python executable not found: $PythonPath
Setup backend virtualenv first:
  cd "$BackendDir"
  poetry install --with dev
Or pass -PythonPath "<path-to-python.exe>".
"@
}

# 2. Check private env file exists (never print contents).
if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) {
    Fail @"
Environment file not found: $EnvFile
Copy backend\.env.example to backend\.env and populate local settings (do not commit .env), or pass -EnvFile "<path>".
"@
}

# 2b. Check required Preview config field names only (values are never printed).
$requiredPreviewKeys = @(
    'TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID',
    'TEACHONCE_TRIAL_SHEETS_CREDENTIAL_ID',
    'TEACHONCE_TRIAL_SPREADSHEET_ID',
    'TEACHONCE_TRIAL_SHEET_NAME'
)
$checkScript = @'
import os, sys

required = [
    "TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID",
    "TEACHONCE_TRIAL_SHEETS_CREDENTIAL_ID",
    "TEACHONCE_TRIAL_SPREADSHEET_ID",
    "TEACHONCE_TRIAL_SHEET_NAME",
]

try:
    from dotenv import dotenv_values
except Exception:
    print("__DEPENDENCY_ERROR__")
    sys.exit(2)

try:
    raw = dotenv_values(sys.argv[1])
except Exception:
    print("__READ_ERROR__")
    sys.exit(3)

if not isinstance(raw, dict):
    print("__READ_ERROR__")
    sys.exit(3)

# Lowercase key -> value from env file (matches case-insensitive pydantic settings).
file_vals = {}
for k, v in raw.items():
    if isinstance(k, str):
        file_vals[k.lower()] = v

# Process environment overrides env file (matches uvicorn --env-file).
env_vals = {k.lower(): v for k, v in os.environ.items()}

missing = []
for name in required:
    aliases = [name.lower(), name.removeprefix("TEACHONCE_").lower()]
    val = next((source[key] for source in (env_vals, file_vals)
                for key in aliases if key in source), None)
    if val is None or not str(val).strip():
        missing.append(name)

if missing:
    for name in missing:
        print(name)
    sys.exit(1)
'@

$checkOutput = $checkScript | & $PythonPath - $EnvFile 2>$null
$checkExit = $LASTEXITCODE
if ($checkExit -eq 2) {
    Fail "Required Python dependency 'python-dotenv' is unavailable in '$PythonPath'. Install backend dependencies and re-run."
}
if ($checkExit -eq 3) {
    Fail "Could not read or parse environment file '$EnvFile'. Contents were not printed."
}
if ($checkExit -ne 0) {
    $missingNames = @($checkOutput | Where-Object { $_ -in $requiredPreviewKeys })
    if ($missingNames.Count -gt 0) {
        Fail ("Missing or empty required Preview config name(s): " + ($missingNames -join ', ') + ". Set them in '$EnvFile' or process environment (values not printed).")
    }
    Fail "Environment file presence check failed for '$EnvFile'. Contents were not printed."
}

# 3. Check Node.js.
$nodeCmd = Get-Command -Name 'node' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $nodeCmd) {
    Fail @"
Node.js ('node') was not found on PATH.
Install Node.js 20+ and re-run this script.
"@
}

# 4. Check existing npm / Vite entry point (do not run installs).
$viteCandidates = @(
    (Join-Path $DashboardDir 'node_modules\vite\bin\vite.js'),
    (Join-Path $RepoRoot 'node_modules\vite\bin\vite.js')
)
$viteEntry = $viteCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $viteEntry) {
    Fail @"
Vite entry point not found under node_modules.
Install existing workspace dependencies from repo root:
  cd "$RepoRoot"
  npm ci
"@
}

# 5. Resolve current native codex.exe via Get-Command (never read auth files).
$codexExe = Resolve-NativeCodex
if (-not $codexExe) {
    Fail @"
Native Codex CLI executable ('codex.exe' / 'codex') was not found on PATH via Get-Command.
Install or update Codex CLI so the current native executable is on PATH, then re-run.
"@
}

# 6. Check Docker container is running and n8n version is exactly 2.38.7 (never create/start Docker).
$dockerCmd = Get-Command -Name 'docker' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $dockerCmd) {
    Fail @"
Docker CLI ('docker') was not found on PATH.
Start Docker Desktop and ensure container '$N8nContainer' (n8nio/n8n:2.38.7) is running.
"@
}

$runningState = (& $dockerCmd.Source inspect -f '{{.State.Running}}' $N8nContainer 2>$null)
if ($LASTEXITCODE -ne 0 -or ($runningState -join '').Trim() -ne 'true') {
    Fail @"
Docker container '$N8nContainer' is not running.
Do not auto-create or start containers from this script.
Either pass -N8nContainer <existing-container-name>, or start it explicitly with the compose file (retains privacy settings):
  docker compose -f docker-compose.n8n-online.yaml up -d --wait
"@
}

$n8nVersionRaw = (& $dockerCmd.Source exec $N8nContainer n8n --version 2>$null)
if ($LASTEXITCODE -ne 0) {
    Fail "Failed to query n8n version inside running container '$N8nContainer'."
}
$n8nVersion = (($n8nVersionRaw | Select-Object -Last 1) -as [string]).Trim()
if ($n8nVersion -ne '2.38.7') {
    Fail "Container '$N8nContainer' reports n8n version '$n8nVersion', expected exactly '2.38.7'."
}

# 7. Check MongoDB loopback reachability.
if (-not (Test-TcpPortOpen -HostName '127.0.0.1' -Port 27017)) {
    Fail @"
MongoDB is not reachable at 127.0.0.1:27017.
Start the existing MongoDB dev service (for example from repo root):
  docker compose up -d mongodb
"@
}

Write-Host 'Preflight checks passed:'
Write-Host "  RepoRoot      : $RepoRoot"
Write-Host "  Python        : $PythonPath"
Write-Host "  EnvFile       : $EnvFile (private; contents not read to output)"
Write-Host "  Node          : $($nodeCmd.Source)"
Write-Host "  Vite entry    : $viteEntry"
Write-Host "  Codex exe     : $codexExe"
Write-Host "  n8n container : $N8nContainer (version $n8nVersion)"
Write-Host '  MongoDB       : 127.0.0.1:27017 reachable'

if ($CheckOnly) {
    Write-Host ''
    Write-Host 'CheckOnly complete. No processes were started.'
    Write-Host 'Note: CheckOnly validates dependencies only; it cannot prove flags on an already-running API process.'
    exit 0
}

# 8. Refuse startup BEFORE launching either server if port 8000 or 5173 is already occupied.
$busyPorts = @()
if (Test-TcpPortOpen -HostName '127.0.0.1' -Port 8000) { $busyPorts += 8000 }
if (Test-TcpPortOpen -HostName '127.0.0.1' -Port 5173) { $busyPorts += 5173 }
if ($busyPorts.Count -gt 0) {
    Fail ("Refusing startup because port(s) already in use on 127.0.0.1: " + ($busyPorts -join ', ') + ". Stop the existing process(es) first; this script cannot verify flags on another running server.")
}

# 9. Prepare OS temp log directory outside the repository.
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$logDir = Join-Path ([System.IO.Path]::GetTempPath()) "teachonce-preview-$stamp"
$null = New-Item -ItemType Directory -Path $logDir -Force

$backendOut = Join-Path $logDir 'backend.out.log'
$backendErr = Join-Path $logDir 'backend.err.log'
$dashboardOut = Join-Path $logDir 'dashboard.out.log'
$dashboardErr = Join-Path $logDir 'dashboard.err.log'

# 10. Launch backend and dashboard with only forced safety overrides (let uvicorn --env-file read EnvFile).
$backendEnv = [ordered]@{
    'TEACHONCE_LIVE_RUN_ENABLED'           = 'false'
    'TEACHONCE_GOOGLE_CONNECTIONS_ENABLED' = 'false'
    'TEACHONCE_SPREADSHEET'                = 'sheets'
    'TEACHONCE_DRAFT_PROVIDER'             = 'ai'
    'TEACHONCE_MODEL_PROVIDER'             = 'codex_cli'
    'TEACHONCE_CODEX_EXECUTABLE'           = $codexExe
    'TEACHONCE_TRIAL_CONTAINER_NAME'       = $N8nContainer
    'TEACHONCE_TRIAL_LABEL_ID'             = 'preview-unused'
    'TEACHONCE_GOOGLE_DASHBOARD_ORIGIN'    = 'http://localhost:5173'
    'PYTHONPATH'                           = "$BackendDir;$AiSrcDir"
}

$savedBackendEnv = @{}
try {
    foreach ($k in $backendEnv.Keys) {
        $savedBackendEnv[$k] = [System.Environment]::GetEnvironmentVariable($k, 'Process')
        [System.Environment]::SetEnvironmentVariable($k, [string]$backendEnv[$k], 'Process')
    }

    $quotedEnvFile = '"' + $EnvFile + '"'
    $backendArgs = @(
        '-m', 'uvicorn', 'app.main:app',
        '--host', '127.0.0.1',
        '--port', '8000',
        '--env-file', $quotedEnvFile,
        '--no-access-log'
    )
    $backendProc = Start-Process -FilePath $PythonPath `
        -ArgumentList $backendArgs `
        -WorkingDirectory $BackendDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $backendOut `
        -RedirectStandardError $backendErr `
        -PassThru
}
finally {
    foreach ($k in $savedBackendEnv.Keys) {
        [System.Environment]::SetEnvironmentVariable($k, $savedBackendEnv[$k], 'Process')
    }
}

$savedViteApiUrl = [System.Environment]::GetEnvironmentVariable('VITE_TEACHONCE_API_URL', 'Process')
try {
    [System.Environment]::SetEnvironmentVariable('VITE_TEACHONCE_API_URL', 'http://localhost:8000', 'Process')

    $quotedViteEntry = '"' + $viteEntry + '"'
    $dashboardArgs = @(
        $quotedViteEntry,
        '--host', '127.0.0.1',
        '--port', '5173',
        '--strictPort'
    )
    $dashboardProc = Start-Process -FilePath $nodeCmd.Source `
        -ArgumentList $dashboardArgs `
        -WorkingDirectory $DashboardDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $dashboardOut `
        -RedirectStandardError $dashboardErr `
        -PassThru
}
finally {
    [System.Environment]::SetEnvironmentVariable('VITE_TEACHONCE_API_URL', $savedViteApiUrl, 'Process')
}

# 11. Bounded 15s HTTP readiness checks (never print log contents or secrets on failure).
$backendReady = Wait-HttpReady -Url 'http://127.0.0.1:8000/openapi.json' -TimeoutSeconds 15
$dashboardReady = Wait-HttpReady -Url 'http://127.0.0.1:5173/' -TimeoutSeconds 15

if (-not $backendReady -or -not $dashboardReady) {
    $notReady = @()
    if (-not $backendReady) { $notReady += 'backend (http://localhost:8000, bound to 127.0.0.1:8000)' }
    if (-not $dashboardReady) { $notReady += 'dashboard (http://localhost:5173, bound to 127.0.0.1:5173)' }
    Fail ("Timed out waiting for HTTP 200 readiness within 15s for: " + ($notReady -join ', ') + ". Log directory: $logDir (logs not printed to protect private settings). Preexisting services were not stopped.")
}

Write-Host ''
Write-Host 'TeachOnce local Preview processes are ready (HTTP 200, hidden):'
Write-Host "  Backend URL   : http://localhost:8000 (bound 127.0.0.1:8000, PID $($backendProc.Id))"
Write-Host "  Dashboard URL : http://localhost:5173 (bound 127.0.0.1:5173, PID $($dashboardProc.Id))"
Write-Host "  Log directory : $logDir"
Write-Host '  Note          : TEACHONCE_TRIAL_LABEL_ID=preview-unused (unused in Preview mode).'
