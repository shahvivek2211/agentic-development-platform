# Start the whole platform on localhost with one command: inbox-agent (:8000), analyst-agent (:8001),
# Agentic Development Platform API (:8100) and web (http://localhost:3000).
#
# Usage, from the repo root:
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 setup    once: venvs, npm install, .env.local with shared keys
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 up       all four services, each in its own window
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 demo     Agentic Development Platform only, with demo data (no agents, no credentials)
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 status   which services answer /health
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 check    no file more than 7 folders deep (also run by setup and up)
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 stop     close the windows started by up / demo
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 reset    start clean: remove requests, approvals, drafts and logs; keep settings
#                                                                     (add -ForgetSeen to also re-read emails/meetings inside the lookback windows)
#
# The only file a person fills in is agents\.env (secrets: LLM key, Microsoft app, HubSpot token, ADO PAT).
# Keys, URLs and the web password come from .env.local here and are passed to every service, so they
# always match. Everything else (mailboxes, intake, ADO types, ...) is set in Agentic Development Platform > Settings.
param([Parameter(Position = 0)][string]$Task = "help", [switch]$ForgetSeen)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$agents = Join-Path $repo "agents"
$sf = Join-Path $repo "agentic_development_platform"
$api = Join-Path $sf "api"
$web = Join-Path $sf "web"
$shared = Join-Path $repo ".env.local"
$pids = Join-Path $repo ".dev-pids"

function Read-Env($path) {
    $d = [ordered]@{}
    if (-not (Test-Path $path)) { return $d }
    foreach ($line in Get-Content $path) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $d[$Matches[1]] = ($Matches[2] -replace '\s+#.*$', '').Trim().Trim('"').Trim("'")
        }
    }
    return $d
}

function New-Secret { [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N") }

function Run($dir, $exe, [string[]]$argList) {
    Push-Location $dir
    try { & $exe @argList; if ($LASTEXITCODE -ne 0) { throw "Failed: $exe $argList" } } finally { Pop-Location }
}

function Check-Depth([bool]$strict) {
    # keep paths within the repository depth limit; see AGENTS.md.
    $py = Join-Path $agents ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) { $py = "python" }
    & $py (Join-Path $PSScriptRoot "check_depth.py")
    if ($LASTEXITCODE -ne 0) {
        if ($strict) { throw "Some files are more than 7 folders deep (listed above)." }
        Write-Warning "Some files are more than 7 folders deep (listed above). Move them up before committing."
    }
}

function Enable-GitHooks {
    # The pre-commit hook in .githooks blocks commits that add a file more than 7 folders deep.
    if ((Test-Path (Join-Path $repo ".git")) -and (Get-Command git -ErrorAction SilentlyContinue)) {
        & git -C $repo config core.hooksPath .githooks
        Write-Host "Git hooks enabled (.githooks): commits are checked for folder depth."
    }
}

function Setup {
    if (-not (Test-Path (Join-Path $agents ".venv"))) {
        Write-Host "Creating agents\.venv ..."
        Run $agents "python" @("-m", "venv", ".venv")
    }
    # Always run pip: it is quick when nothing changed and picks up dependencies added to pyproject.toml later
    # (e.g. python-multipart for file attachments), which a missing-command check would never notice.
    Write-Host "Installing / updating the agents ..."
    Run $agents (Join-Path $agents ".venv\Scripts\python.exe") @("-m", "pip", "install", "-e", ".[dev]")
    if (-not (Test-Path (Join-Path $api ".venv"))) {
        Write-Host "Creating agentic_development_platform\api\.venv ..."
        Run $api "python" @("-m", "venv", ".venv")
    }
    Write-Host "Installing / updating the Agentic Development Platform API ..."
    Run $api (Join-Path $api ".venv\Scripts\python.exe") @("-m", "pip", "install", "-e", ".[dev]")
    if (-not (Test-Path (Join-Path $web "node_modules"))) { Run $web "npm" @("install") }

    $agentEnv = Join-Path $agents ".env"
    if (-not (Test-Path $agentEnv)) {
        Copy-Item (Join-Path $agents ".env.example") $agentEnv
        Write-Host "Created agents\.env from .env.example. Fill in the secrets (LLM key, MS_TENANT_ID/MS_CLIENT_ID, HubSpot token, ADO PAT)."
    }
    if (Test-Path $shared) {
        Write-Host ".env.local already exists; left unchanged."
    } else {
        # Reuse the agents' existing API key so tools that already use it keep working.
        $a = Read-Env $agentEnv
        $key = $a["API_KEY"]
        if (-not $key -or $key -like "change-me*") { $key = New-Secret }
        @(
            "# Shared localhost settings, made by scripts\dev.ps1 setup. Never commit this file.",
            "# scripts\dev.ps1 up passes these to inbox-agent, analyst-agent, data-agent and both Agentic Development Platform apps; they override each project's own .env.",
            "INTERNAL_API_KEY=$key       # one key for every service-to-service call on localhost",
            "FACTORY_MODE=live                 # live = real inbox-agent, analyst-agent and data-agent; 'dev.ps1 demo' always uses demo",
            "FACTORY_WEB_PASSWORD=demo         # sign-in password for http://localhost:3000",
            "SESSION_SECRET=$(New-Secret)",
            "IRIS_PORT=8000",
            "ANA_PORT=8001",
            "DITA_PORT=8002",
            "FACTORY_API_PORT=8100",
            "WEB_PORT=3000"
        ) | Set-Content -Encoding ascii $shared
        Write-Host "Created .env.local (sign-in password: demo)."
    }
    Enable-GitHooks
    Check-Depth $false
    Write-Host "Done. Next: scripts\dev.ps1 up"
}

function Get-Shared {
    if (-not (Test-Path $shared)) { throw ".env.local is missing. Run: scripts\dev.ps1 setup" }
    $s = Read-Env $shared
    foreach ($k in @("INTERNAL_API_KEY", "SESSION_SECRET")) { if (-not $s[$k]) { throw "$k is empty in .env.local" } }
    $defaults = @{ FACTORY_MODE = "live"; FACTORY_WEB_PASSWORD = "demo"; IRIS_PORT = "8000"; ANA_PORT = "8001"; DITA_PORT = "8002"; FACTORY_API_PORT = "8100"; WEB_PORT = "3000" }
    foreach ($k in $defaults.Keys) { if (-not $s[$k]) { $s[$k] = $defaults[$k] } }
    return $s
}

function Start-Window($title, $dir, $command, [hashtable]$envVars) {
    # Each service gets its own window; its env vars are set inside that window only.
    $sets = ($envVars.GetEnumerator() | ForEach-Object { "`$env:$($_.Key)='$($_.Value -replace "'", "''")'" }) -join "; "
    $script = "`$Host.UI.RawUI.WindowTitle='$title'; $sets; Set-Location -LiteralPath '$dir'; $command"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))  # no quoting surprises
    $p = Start-Process powershell -ArgumentList @("-NoExit", "-NoProfile", "-EncodedCommand", $encoded) -PassThru
    Add-Content $pids $p.Id
    Write-Host ("  {0,-22} pid {1}" -f $title, $p.Id)
}

function Up([bool]$demo) {
    $s = Get-Shared
    Check-Depth $false
    $key = $s["INTERNAL_API_KEY"]
    $mode = if ($demo) { "demo" } else { $s["FACTORY_MODE"] }
    $apiUrl = "http://localhost:$($s['FACTORY_API_PORT'])"
    Write-Host "Starting ($mode mode):"
    if ($mode -eq "live") {
        foreach ($exe in @("inbox-agent.exe", "analyst-agent.exe", "data-agent.exe")) {
            if (-not (Test-Path (Join-Path $agents ".venv\Scripts\$exe"))) { throw "agents\.venv\Scripts\$exe is missing. Run: scripts\dev.ps1 setup" }
        }
        # inbox-agent pushes what she reads to the Factory API (Triage) with the intake key
        Start-Window "inbox-agent :$($s['IRIS_PORT'])" $agents "& '.\.venv\Scripts\inbox-agent.exe' serve --port $($s['IRIS_PORT'])" @{
            API_KEY = $key; FACTORY_URL = $apiUrl; FACTORY_INTAKE_API_KEY = $key
        }
        Start-Window "analyst-agent :$($s['ANA_PORT'])" $agents "& '.\.venv\Scripts\analyst-agent.exe' serve --port $($s['ANA_PORT'])" @{ API_KEY = $key; ANA_API_KEY = $key }
        # data-agent reads databases with read-only logins from agents\.env and changes nothing (she has no write login).
        # She reports code bugs to Triage with the intake key.
        Start-Window "data-agent :$($s['DITA_PORT'])" $agents "& '.\.venv\Scripts\data-agent.exe' serve --port $($s['DITA_PORT'])" @{
            API_KEY = $key; DITA_API_KEY = $key; FACTORY_URL = $apiUrl; FACTORY_INTAKE_API_KEY = $key
        }
    }
    # demo data goes in its own database, so it never mixes with real decisions and KPIs
    $db = if ($mode -eq "demo") { "sqlite:///./data/factory-demo.db" } else { "sqlite:///./data/factory.db" }
    Start-Window "Platform API :$($s['FACTORY_API_PORT'])" $api "& '.\.venv\Scripts\uvicorn.exe' factory_api.main:app --reload --port $($s['FACTORY_API_PORT'])" @{
        FACTORY_MODE = $mode; FACTORY_API_KEY = $key; FACTORY_INTAKE_API_KEY = $key; FACTORY_DATABASE_URL = $db
        FACTORY_IRIS_URL = "http://localhost:$($s['IRIS_PORT'])"; FACTORY_IRIS_API_KEY = $key
        FACTORY_ANA_URL = "http://localhost:$($s['ANA_PORT'])"; FACTORY_ANA_API_KEY = $key
        FACTORY_DITA_URL = "http://localhost:$($s['DITA_PORT'])"; FACTORY_DITA_API_KEY = $key
        FACTORY_AGENTS = "analyst,iris,data"
    }
    Start-Window "Platform web :$($s['WEB_PORT'])" $web "npx next dev -p $($s['WEB_PORT'])" @{
        FACTORY_API_URL = $apiUrl; FACTORY_API_KEY = $key
        FACTORY_WEB_PASSWORD = $s["FACTORY_WEB_PASSWORD"]; SESSION_SECRET = $s["SESSION_SECRET"]
    }
    Write-Host "Open http://localhost:$($s['WEB_PORT'])  (password: $($s['FACTORY_WEB_PASSWORD'])). Settings for inbox-agent, analyst-agent and data-agent: Settings in the left rail."
    Write-Host "Stop everything with: scripts\dev.ps1 stop"
}

function Status {
    $s = Get-Shared
    $checks = [ordered]@{
        "inbox-agent" = "http://localhost:$($s['IRIS_PORT'])/health"
        "analyst-agent" = "http://localhost:$($s['ANA_PORT'])/health"
        "data-agent" = "http://localhost:$($s['DITA_PORT'])/health"
        "Platform API" = "http://localhost:$($s['FACTORY_API_PORT'])/health"
        "Platform web" = "http://localhost:$($s['WEB_PORT'])/login"
    }
    foreach ($name in $checks.Keys) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 $checks[$name]
            Write-Host ("  {0,-12} up ({1})" -f $name, $r.StatusCode)
        } catch {
            Write-Host ("  {0,-12} down" -f $name)
        }
    }
}

function Stop {
    if (-not (Test-Path $pids)) { Write-Host "Nothing to stop."; return }
    # A window you closed yourself leaves a stale id: taskkill then says "not found". That is fine, so do not stop on it.
    $ErrorActionPreference = "Continue"
    foreach ($id in Get-Content $pids) {
        if ($id) { & taskkill /PID $id /T /F *>$null }
    }
    $global:LASTEXITCODE = 0
    Remove-Item $pids
    Write-Host "Stopped."
}

function Reset {
    $py = Join-Path $agents ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) { throw "agents\.venv is missing. Run: scripts\dev.ps1 setup" }
    Write-Host "This removes all requests and emails in Triage, approvals, inbox-agent's items and drafts, analyst-agent's plans and tickets, data-agent's investigations and scripts, and the run log on this computer."
    Write-Host "Kept: Settings saved in Agentic Development Platform, .env files, Microsoft sign-ins, approved glossary terms."
    if ($ForgetSeen) { Write-Host "Also forgetting what inbox-agent already read: she reads everything inside her lookback windows again." }
    if ((Read-Host "Type RESET to continue") -cne "RESET") { Write-Host "Cancelled. Nothing was changed."; return }
    Stop  # the services keep the databases open
    Start-Sleep -Seconds 2
    $argList = @((Join-Path $PSScriptRoot "reset_local_data.py"), (Join-Path $api "data"))
    if ($ForgetSeen) { $argList += "--forget-seen" }
    Run $agents $py $argList
    Write-Host "Start again with: scripts\dev.ps1 up"
}

switch ($Task) {
    "setup" { Setup }
    "up" { Up $false }
    "demo" { Up $true }
    "status" { Status }
    "stop" { Stop }
    "reset" { Reset }
    "check" { Check-Depth $true }
    default {
        Write-Host "Tasks: setup | up | demo | status | stop | reset | check"
        Write-Host "Example: powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 setup"
    }
}
