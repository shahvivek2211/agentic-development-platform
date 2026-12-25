# Windows shortcuts for Agentic Development Platform (replaces `make`).
# Usage, from the agentic_development_platform folder:
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 install
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 api     (terminal 1, http://localhost:8100)
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 web     (terminal 2, http://localhost:3000)
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 test
param([Parameter(Position = 0)][string]$Task = "help")

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$api = Join-Path $root "api"
$web = Join-Path $root "web"
$venv = Join-Path $api ".venv\Scripts"

function Run($dir, $cmd) {
    Push-Location $dir
    try { Invoke-Expression $cmd; if ($LASTEXITCODE -ne 0) { throw "Command failed: $cmd" } } finally { Pop-Location }
}

switch ($Task) {
    "install" {
        Run $api "python -m venv .venv"
        Run $api "& '$venv\python.exe' -m pip install -e '.[dev]'"
        Run $web "npm install"
        $envFile = Join-Path $web ".env.local"
        if (-not (Test-Path $envFile)) {
            $secret = -join ((48..57) + (97..122) | Get-Random -Count 40 | ForEach-Object { [char]$_ })
            @(
                "FACTORY_API_URL=http://localhost:8100",
                "FACTORY_API_KEY=",
                "FACTORY_WEB_PASSWORD=demo",
                "SESSION_SECRET=$secret"
            ) | Set-Content -Encoding ascii $envFile
            Write-Host "Created web\.env.local (sign-in password: demo). Change it if you like."
        }
        Write-Host "Done. Next: run 'api' in one terminal and 'web' in another."
    }
    "api" {
        $env:FACTORY_MODE = "demo"
        Run $api "& '$venv\uvicorn.exe' factory_api.main:app --reload --port 8100"
    }
    "web" { Run $web "npm run dev" }
    "test" {
        Run $api "& '$venv\pytest.exe' -q"
        Run $web "npm run typecheck"
        Run $web "npm test"
    }
    default {
        Write-Host "Tasks: install | api | web | test"
        Write-Host "Example: powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 install"
    }
}
