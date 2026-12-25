# Creates agentic_development_platform\api\.env for LIVE localhost testing, reusing keys you already have:
#   FACTORY_API_KEY        <- web\.env.local   (web and API must match)
#   FACTORY_IRIS_API_KEY   <- agents\.env API_KEY
#   FACTORY_ANA_API_KEY    <- agents\.env ANA_API_KEY (or API_KEY when that is blank)
# Usage, from the agentic_development_platform folder:
#   powershell -ExecutionPolicy Bypass -File scripts\make-api-env.ps1
$ErrorActionPreference = "Stop"
$sf = Split-Path -Parent $PSScriptRoot
$repo = Split-Path -Parent $sf

function Read-Env($path) {
    $d = @{}
    foreach ($line in Get-Content $path) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $v = ($Matches[2] -replace '\s+#.*$', '').Trim().Trim('"').Trim("'")
            $d[$Matches[1]] = $v
        }
    }
    return $d
}

$agents = Read-Env (Join-Path $repo "agents\.env")
$web = Read-Env (Join-Path $sf "web\.env.local")
if (-not $agents["API_KEY"]) { throw "API_KEY is empty in agents\.env. Set it to a long random string first." }
if (-not $web["FACTORY_API_KEY"]) { throw "FACTORY_API_KEY is empty in web\.env.local. Set it first." }
$anaKey = if ($agents["ANA_API_KEY"]) { $agents["ANA_API_KEY"] } else { $agents["API_KEY"] }

$target = Join-Path $sf "api\.env"
if (Test-Path $target) { throw "api\.env already exists. Delete it first if you want to recreate it." }
@(
    "# Agentic Development Platform API settings for localhost (made by scripts\make-api-env.ps1)",
    "# scripts\dev.ps1 api forces demo mode; start uvicorn directly to use live mode with this file.",
    "FACTORY_MODE=live",
    "FACTORY_API_KEY=$($web['FACTORY_API_KEY'])",
    "FACTORY_AGENTS=analyst,iris",
    "FACTORY_DATABASE_URL=sqlite:///./data/factory.db",
    "FACTORY_ANA_URL=http://localhost:8001",
    "FACTORY_ANA_API_KEY=$anaKey",
    "FACTORY_IRIS_URL=http://localhost:8000",
    "FACTORY_IRIS_API_KEY=$($agents['API_KEY'])"
) | Set-Content -Encoding ascii $target
Write-Host "Created api\.env (live mode, keys copied from agents\.env and web\.env.local)."
