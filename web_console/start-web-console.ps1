<#
.SYNOPSIS
  Starts the CIT Remote Phone Web Console strictly on this host's Tailscale IPv4 address (never 0.0.0.0).
.EXAMPLE
  .\web_console\start-web-console.ps1
#>
[CmdletBinding()]
param(
    [Parameter()][int]$Port = 8765,
    [Parameter()][string]$BindHost = '',
    [Parameter()][switch]$InstallOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$consoleDir = $PSScriptRoot
$venvDir = Join-Path $consoleDir '.venv'
$pyExe = Join-Path $venvDir 'Scripts\python.exe'
$envFile = Join-Path $consoleDir '.env'

# 1. Auto-detect Tailscale IPv4 (100.x.y.z) if BindHost omitted
if ([string]::IsNullOrWhiteSpace($BindHost)) {
    $tsIp = ''
    try {
        $tsOut = & tailscale ip -4 2>$null
        if ($LASTEXITCODE -eq 0 -and $tsOut) {
            $tsIp = ($tsOut | Select-Object -First 1).Trim()
        }
    } catch {}
    if ([string]::IsNullOrWhiteSpace($tsIp)) {
        $tsIp = '127.0.0.1'
        Write-Warning 'Tailscale IPv4 not detected; falling back to 127.0.0.1 (localhost only).'
    }
    $BindHost = $tsIp
}

# 2. Ensure venv & dependencies are installed
if (-not (Test-Path -LiteralPath $pyExe)) {
    Write-Host 'Creating web_console Python virtual environment...' -ForegroundColor Cyan
    python -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create Python venv' }
}
& $pyExe -m pip install --quiet --upgrade pip
& $pyExe -m pip install --quiet $consoleDir
if ($LASTEXITCODE -ne 0) { throw 'Failed to install web_console dependencies' }

# 3. Generate local untracked .env if missing
if (-not (Test-Path -LiteralPath $envFile)) {
    $itTok = & $pyExe -c "import secrets; print(secrets.token_urlsafe(24))"
    $opTok = & $pyExe -c "import secrets; print(secrets.token_urlsafe(24))"
    $bridgeTok = & $pyExe -c "import secrets; print(secrets.token_urlsafe(32))"
    $sess = & $pyExe -c "import secrets; print(secrets.token_urlsafe(32))"
    $monUrl = ''
    $stCfg = 'C:\ProgramData\CITStation\config\station.json'
    if (Test-Path -LiteralPath $stCfg) {
        try { $monUrl = [string]((Get-Content -LiteralPath $stCfg -Raw | ConvertFrom-Json).monitor_base_url) } catch {}
    }
    @(
        "STATION_CONFIG_PATH=$stCfg",
        "BIND_HOST=$BindHost",
        "BIND_PORT=$Port",
        "OPERATOR_TOKENS=it-lead:$itTok,op-a:$opTok",
        'REQUIRE_TOTP=false',
        "UI_SESSION_SECRET=$sess",
        'UI_COOKIE_SECURE=false',
        'CONTROLLER_LEASE_SECONDS=45',
        'STREAM_MAX_WIDTH=540',
        'STREAM_JPEG_QUALITY=72',
        'STREAM_TARGET_FPS=8',
        "MONITOR_BASE_URL=$monUrl",
        'MONITOR_OPERATOR_TOKEN=',
        "BRIDGE_SERVICE_TOKEN=$bridgeTok"
    ) | Set-Content -LiteralPath $envFile -Encoding UTF8
    Write-Host "Generated local $envFile (gitignored). Operator token (it-lead): $itTok" -ForegroundColor Green
    Write-Host "For CIT Video Studio (.env on Studio server):" -ForegroundColor Yellow
    Write-Host "  CIT_PHONE_CONSOLE_URL=http://${BindHost}:${Port}" -ForegroundColor Yellow
    Write-Host "  CIT_PHONE_CONSOLE_TOKEN=$bridgeTok" -ForegroundColor Yellow
}

if ($InstallOnly) {
    Write-Host 'InstallOnly complete.' -ForegroundColor Green
    exit 0
}

Write-Host ''
Write-Host "Starting CIT Remote Phone Web Console on http://${BindHost}:${Port} (Tailscale-only)" -ForegroundColor Green
Write-Host 'Open this URL in Chrome on your laptop, other desktop, or Samsung Z4 (with Tailscale ON).' -ForegroundColor Cyan
Set-Location $consoleDir
$env:BIND_HOST = $BindHost
$env:BIND_PORT = [string]$Port
& $pyExe -m app.main
