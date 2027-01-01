<#
.SYNOPSIS
  Session 0 startup monitoring agent for CIT Remote Android Station (R4, Section 05).
  Runs at Windows startup (before sign-in) as NT AUTHORITY\SYSTEM with zero stored user passwords.
#>
[CmdletBinding()]
param(
    [Parameter()][string]$ConfigPath = 'C:\ProgramData\CITStation\config\station.json',
    [Parameter()][switch]$RunOnce,
    [Parameter()][string]$TokenOverride = '',
    [Parameter()][switch]$DryRunNoHttp
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$libDir = Join-Path $PSScriptRoot 'lib'
Import-Module (Join-Path $libDir 'StationConfig.psm1') -Force
Import-Module (Join-Path $libDir 'StationState.psm1') -Force
Import-Module (Join-Path $libDir 'AdbDevice.psm1') -Force
Import-Module (Join-Path $libDir 'RustDeskGuard.psm1') -Force

function Get-InteractiveSessionStatus {
    [CmdletBinding()]
    param([Parameter()][string]$AuthorizedGroup = 'CIT-Station-Operators')

    $signedIn = $false
    $locked = $false
    try {
        $explorer = @(Get-Process -Name 'explorer' -ErrorAction SilentlyContinue)
        if ($explorer.Count -gt 0) {
            $signedIn = $true
        }
        $logonUi = @(Get-Process -Name 'LogonUI' -ErrorAction SilentlyContinue)
        if ($logonUi.Count -gt 0) {
            $locked = $true
        }
    } catch {
        $signedIn = $false
    }

    return [PSCustomObject]@{
        UserSignedIn      = $signedIn
        WorkstationLocked = $locked
    }
}

function Test-TrackedScrcpyRunning {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][PSCustomObject]$LauncherState)

    if ($null -ne $LauncherState.scrcpy_pid) {
        $proc = Get-Process -Id ([int]$LauncherState.scrcpy_pid) -ErrorAction SilentlyContinue
        if ($null -ne $proc -and $proc.ProcessName -eq 'scrcpy') {
            return $true
        }
    }
    return $false
}

function Send-StationHeartbeat {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][PSCustomObject]$Config,
        [Parameter(Mandatory = $true)][string]$Token,
        [Parameter()][switch]$DryRunNoHttp
    )

    $dataDir = [string]$Config.program_data_dir
    $maint = Get-MaintenanceState -ProgramDataDir $dataDir
    $blocker = Get-BlockerState -ProgramDataDir $dataDir
    $launcher = Get-LauncherState -ProgramDataDir $dataDir

    $adbProbe = Invoke-AdbDeviceProbe -Config $Config
    $rdRunning = Get-RustDeskServiceStatus -ServiceName ([string]$Config.rustdesk_service_name)
    $session = Get-InteractiveSessionStatus -AuthorizedGroup ([string]$Config.authorized_windows_group)
    $mirrorRunning = Test-TrackedScrcpyRunning -LauncherState $launcher

    $controllers = 0
    if ($Config.rustdesk_guard_enabled) {
        $controllers = Get-RustDeskActiveControllerCount
        $maxCtrl = if ($null -ne $Config.rustdesk_max_controllers) { [int]$Config.rustdesk_max_controllers } else { 1 }
        if ($controllers -gt $maxCtrl) {
            Invoke-ConcurrentControllerLockdown -ScrcpyPid $launcher.scrcpy_pid
            $mirrorRunning = $false
            Set-BlockerState -ProgramDataDir $dataDir -Active $true -Category 'concurrent_controllers' -OperatorAlias 'rustdesk-guard' | Out-Null
        }
    }

    $errorCat = 'none'
    if ($maint.enabled) {
        $errorCat = 'maintenance'
    } elseif ($controllers -gt 1) {
        $errorCat = 'concurrent_controllers'
    } elseif ($adbProbe.UsbDeviceState -ne 'authorized') {
        $errorCat = $adbProbe.UsbDeviceState
    } elseif (-not $rdRunning) {
        $errorCat = 'rustdesk_stopped'
    } elseif (-not $session.UserSignedIn) {
        $errorCat = 'user_signed_out'
    } elseif (-not $mirrorRunning) {
        $errorCat = 'mirror_missing'
    } elseif (-not $adbProbe.PowerOk) {
        $errorCat = 'power_insufficient'
    } elseif (-not $adbProbe.AdbLocalhostOnly) {
        $errorCat = 'adb_exposed'
    }

    $flags = [ordered]@{
        rustdesk_service_ok     = [bool]$rdRunning
        user_signed_in          = [bool]$session.UserSignedIn
        workstation_locked      = [bool]$session.WorkstationLocked
        usb_device_state        = [string]$adbProbe.UsbDeviceState
        power_ok                = [bool]$adbProbe.PowerOk
        battery_level           = $adbProbe.BatteryLevel
        mirror_running          = [bool]$mirrorRunning
        android_keyguard_locked = $adbProbe.AndroidKeyguardLocked
        concurrent_controllers  = [int]$controllers
        maintenance             = [bool]$maint.enabled
    }

    $utcNow = Get-UtcIsoNow
    $payload = [ordered]@{
        station_alias      = [string]$Config.site_alias
        phone_alias        = [string]$Config.phone_alias
        utc_time           = $utcNow
        component_flags    = $flags
        retries            = [int]$launcher.retry_count
        error_category     = $errorCat
        action_code        = 'heartbeat'
        operator_alias     = if ($maint.enabled) { [string]$maint.operator_alias } else { $null }
        maintenance_reason = if ($maint.enabled) { [string]$maint.reason } else { $null }
    }

    $stateLabel = if ($maint.enabled) { 'maintenance' } elseif ($errorCat -eq 'none' -and (-not $blocker.active)) { 'healthy' } else { 'degraded' }
    $retention = if ($null -ne $Config.log_retention_days) { [int]$Config.log_retention_days } else { 30 }

    Write-StationAuditLog `
        -ProgramDataDir $dataDir `
        -StationAlias ([string]$Config.site_alias) `
        -State $stateLabel `
        -ComponentFlags $flags `
        -Retries ([int]$launcher.retry_count) `
        -ErrorCategory $errorCat `
        -ActionCode 'heartbeat' `
        -OperatorAlias $payload.operator_alias `
        -RetentionDays $retention

    if ($DryRunNoHttp) {
        return ($payload | ConvertTo-Json -Depth 5)
    }

    $url = ([string]$Config.monitor_base_url).TrimEnd('/') + '/api/v1/heartbeat'
    $timeout = if ($null -ne $Config.heartbeat_timeout_sec) { [int]$Config.heartbeat_timeout_sec } else { 10 }
    $bodyJson = $payload | ConvertTo-Json -Depth 5 -Compress

    try {
        $resp = Invoke-RestMethod `
            -Uri $url `
            -Method Post `
            -ContentType 'application/json; charset=utf-8' `
            -Headers @{ Authorization = "Bearer $Token" } `
            -Body $bodyJson `
            -TimeoutSec $timeout
        return $resp
    } catch {
        Write-StationAuditLog `
            -ProgramDataDir $dataDir `
            -StationAlias ([string]$Config.site_alias) `
            -State 'degraded' `
            -ComponentFlags $flags `
            -Retries ([int]$launcher.retry_count) `
            -ErrorCategory 'monitor_unreachable' `
            -ActionCode 'heartbeat_failed' `
            -RetentionDays $retention
        Write-Warning "Heartbeat POST failed: $($_.Exception.Message)"
        return $null
    }
}

$cfg = Get-StationConfig -ConfigPath $ConfigPath
$token = $TokenOverride
if ([string]::IsNullOrWhiteSpace($token) -and (-not $DryRunNoHttp)) {
    $tokenPath = Get-StationTokenPath -Config $cfg
    $token = Unprotect-StationToken -Path $tokenPath -Scope LocalMachine
}

$interval = if ($null -ne $cfg.heartbeat_interval_sec) { [int]$cfg.heartbeat_interval_sec } else { 60 }

do {
    $tickStart = Get-Date
    Send-StationHeartbeat -Config $cfg -Token $token -DryRunNoHttp:$DryRunNoHttp | Out-Null
    if ($RunOnce) { break }
    $elapsed = ((Get-Date) - $tickStart).TotalSeconds
    $sleepSec = [Math]::Max(1, [int][Math]::Round($interval - $elapsed))
    Start-Sleep -Seconds $sleepSec
} while ($true)
