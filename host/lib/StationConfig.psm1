# StationConfig.psm1 — Station configuration & DPAPI token protection (PS 5.1+)
Set-StrictMode -Version Latest

Add-Type -AssemblyName System.Security

function Get-StationConfig {
    [CmdletBinding()]
    param(
        [Parameter()]
        [string]$ConfigPath = 'C:\ProgramData\CITStation\config\station.json'
    )

    if (-not (Test-Path -LiteralPath $ConfigPath)) {
        throw "Station configuration file not found: $ConfigPath"
    }

    $raw = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8
    $cfg = $raw | ConvertFrom-Json

    foreach ($required in @('site_alias', 'phone_alias', 'paired_serial', 'monitor_base_url')) {
        $val = $cfg.$required
        if ([string]::IsNullOrWhiteSpace([string]$val)) {
            throw "Missing required field '$required' in $ConfigPath"
        }
    }

    if ($cfg.paired_serial -eq 'REPLACE_WITH_EXACT_USB_SERIAL') {
        throw "paired_serial in $ConfigPath still contains placeholder value."
    }

    if (-not [string]::IsNullOrWhiteSpace([string]$cfg.android_user_home)) {
        $env:ANDROID_USER_HOME = [string]$cfg.android_user_home
    }

    return $cfg
}

function Protect-StationToken {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Token,

        [Parameter(Mandatory = $true)]
        [string]$Path,

        [Parameter()]
        [ValidateSet('LocalMachine', 'CurrentUser')]
        [string]$Scope = 'LocalMachine'
    )

    $dir = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }

    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Token)
    $dpapiScope = [System.Security.Cryptography.DataProtectionScope]::$Scope
    $encrypted = [System.Security.Cryptography.ProtectedData]::Protect($bytes, $null, $dpapiScope)
    [System.IO.File]::WriteAllBytes($Path, $encrypted)
}

function Unprotect-StationToken {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,

        [Parameter()]
        [ValidateSet('LocalMachine', 'CurrentUser')]
        [string]$Scope = 'LocalMachine'
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Protected token file not found: $Path"
    }

    $encrypted = [System.IO.File]::ReadAllBytes($Path)
    $dpapiScope = [System.Security.Cryptography.DataProtectionScope]::$Scope
    $bytes = [System.Security.Cryptography.ProtectedData]::Unprotect($encrypted, $null, $dpapiScope)
    return [System.Text.Encoding]::UTF8.GetString($bytes)
}

function Get-StationTokenPath {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [PSCustomObject]$Config
    )
    return [System.IO.Path]::Combine([string]$Config.program_data_dir, 'secrets', 'heartbeat.dpapi')
}

Export-ModuleMember -Function Get-StationConfig, Protect-StationToken, Unprotect-StationToken, Get-StationTokenPath
