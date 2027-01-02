<#
.SYNOPSIS
  Starts the hardened CIT Remote Phone Web Console on 127.0.0.1:8765 (TOTP 2FA + HTTPS cookies + rate limit)
  and publishes it over a public HTTPS Cloudflare Tunnel (zero open router or firewall ports!).

.DESCRIPTION
  Mode 1 (Named Permanent Domain — Recommended, e.g. https://phone.citcoding.com):
    .\web_console\start-public-tunnel.ps1 -TunnelToken "<cloudflare-tunnel-token>"

  Mode 2 (Instant Public HTTPS Test URL — https://<random>.trycloudflare.com, no Cloudflare account needed):
    .\web_console\start-public-tunnel.ps1
#>
[CmdletBinding()]
param(
    [Parameter()][int]$Port = 8765,
    [Parameter()][string]$TunnelToken = $env:CLOUDFLARE_TUNNEL_TOKEN,
    [Parameter()][switch]$SetupOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$consoleDir = $PSScriptRoot
$venvDir = Join-Path $consoleDir '.venv'
$pyExe = Join-Path $venvDir 'Scripts\python.exe'
$envFile = Join-Path $consoleDir '.env'

# 1. Ensure venv & dependencies
if (-not (Test-Path -LiteralPath $pyExe)) {
    Write-Host 'Creating web_console Python virtual environment...' -ForegroundColor Cyan
    python -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create Python venv' }
}
& $pyExe -m pip install --quiet --upgrade pip
& $pyExe -m pip install --quiet $consoleDir
if ($LASTEXITCODE -ne 0) { throw 'Failed to install web_console dependencies' }

# 2. Generate hardened local .env (REQUIRE_TOTP=true, UI_COOKIE_SECURE=true, BIND_HOST=127.0.0.1) if absent
if (-not (Test-Path -LiteralPath $envFile)) {
    $itTok = & $pyExe -c "import secrets; print(secrets.token_urlsafe(24))"
    $totpSecret = & $pyExe -c "import sys; sys.path.insert(0, r'$consoleDir'); from app.totp import generate_totp_secret; print(generate_totp_secret())"
    $sess = & $pyExe -c "import secrets; print(secrets.token_urlsafe(32))"
    $monUrl = ''
    $stCfg = 'C:\ProgramData\CITStation\config\station.json'
    if (Test-Path -LiteralPath $stCfg) {
        try { $monUrl = [string]((Get-Content -LiteralPath $stCfg -Raw | ConvertFrom-Json).monitor_base_url) } catch {}
    }

    @(
        "STATION_CONFIG_PATH=$stCfg",
        'BIND_HOST=127.0.0.1',
        "BIND_PORT=$Port",
        "OPERATOR_TOKENS=it-lead:$itTok",
        'REQUIRE_TOTP=true',
        "OPERATOR_TOTP_SECRETS=it-lead:$totpSecret",
        "UI_SESSION_SECRET=$sess",
        'UI_COOKIE_SECURE=true',
        'SESSION_MAX_AGE_SECONDS=28800',
        'TRUST_PROXY_HEADERS=true',
        'LOGIN_MAX_ATTEMPTS=5',
        'LOGIN_WINDOW_SECONDS=600',
        'CONTROLLER_LEASE_SECONDS=45',
        'STREAM_MAX_WIDTH=540',
        'STREAM_JPEG_QUALITY=72',
        'STREAM_TARGET_FPS=8',
        "MONITOR_BASE_URL=$monUrl",
        'MONITOR_OPERATOR_TOKEN='
    ) | Set-Content -LiteralPath $envFile -Encoding UTF8

    Write-Host ''
    Write-Host '========================================================================' -ForegroundColor Green
    Write-Host '  GENERATED HARDENED PUBLIC WEB CONSOLE CREDENTIALS (save privately!)' -ForegroundColor Green
    Write-Host '========================================================================' -ForegroundColor Green
    Write-Host "  Operator Alias : it-lead"
    Write-Host "  Operator Token : $itTok"
    Write-Host "  TOTP 2FA Key   : $totpSecret"
    Write-Host '  Add to Google Authenticator / Authy -> "+" -> "Enter a setup key" (Time-based).' -ForegroundColor Yellow
    Write-Host '  Saved locally to web_console\.env (gitignored — NEVER commit).'
    Write-Host '========================================================================' -ForegroundColor Green
    Write-Host ''
} else {
    Write-Host "Using existing local config: $envFile" -ForegroundColor Cyan
}

# 3. Ensure cloudflared is installed
$cf = Get-Command 'cloudflared' -ErrorAction SilentlyContinue
if ($null -eq $cf) {
    Write-Host 'Installing Cloudflare Tunnel client (cloudflared) via winget...' -ForegroundColor Cyan
    winget install --exact --id Cloudflare.cloudflared --accept-package-agreements --accept-source-agreements --disable-interactivity
    $env:Path = [System.Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [System.Environment]::GetEnvironmentVariable('Path', 'User')
    $cf = Get-Command 'cloudflared' -ErrorAction SilentlyContinue
    if ($null -eq $cf) {
        $fallback = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'
        if (Test-Path -LiteralPath $fallback) { $cf = Get-Item $fallback }
        else { throw 'cloudflared installed but not found in PATH yet. Open a new PowerShell window and re-run.' }
    }
}
$cfExe = if ($cf -is [System.IO.FileInfo]) { $cf.FullName } else { $cf.Source }

if ($SetupOnly) {
    Write-Host "SetupOnly complete. cloudflared: $cfExe" -ForegroundColor Green
    exit 0
}

# 4. Launch hardened web_console on 127.0.0.1:$Port (never exposed directly!)
Write-Host "Starting web_console on 127.0.0.1:$Port (REQUIRE_TOTP=true, Secure cookies)..." -ForegroundColor Green
$env:BIND_HOST = '127.0.0.1'
$env:BIND_PORT = [string]$Port
$webProc = Start-Process -FilePath $pyExe -ArgumentList @('-m', 'app.main') -WorkingDirectory $consoleDir -PassThru -WindowStyle Hidden

try {
    # Wait for local healthz
    $ready = $false
    for ($i = 0; $i -lt 25; $i++) {
        try {
            $h = Invoke-RestMethod -Uri "http://127.0.0.1:${Port}/healthz" -TimeoutSec 2
            if ($h.status -eq 'ok') { $ready = $true; break }
        } catch { Start-Sleep -Milliseconds 300 }
    }
    if (-not $ready) { throw "web_console did not start on 127.0.0.1:$Port (verify station.json and web_console\.env)." }
    Write-Host "Local web_console healthy on http://127.0.0.1:${Port}" -ForegroundColor Green

    # 5. Start Cloudflare Tunnel
    if (-not [string]::IsNullOrWhiteSpace($TunnelToken)) {
        Write-Host 'Starting NAMED Cloudflare Tunnel (permanent HTTPS domain)... Press Ctrl+C to stop.' -ForegroundColor Cyan
        & $cfExe tunnel --no-autoupdate run --token $TunnelToken
    } else {
        Write-Host 'Starting QUICK Cloudflare Tunnel (temporary public HTTPS URL)... Press Ctrl+C to stop.' -ForegroundColor Yellow
        Write-Host 'Look below for the https://<random>.trycloudflare.com URL!' -ForegroundColor Cyan
        & $cfExe tunnel --no-autoupdate --url "http://127.0.0.1:${Port}"
    }
} finally {
    if ($null -ne $webProc -and (-not $webProc.HasExited)) {
        Stop-Process -Id $webProc.Id -Force -ErrorAction SilentlyContinue
        Write-Host 'Stopped local web_console.' -ForegroundColor Yellow
    }
}
