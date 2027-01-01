<#
.SYNOPSIS
  Local IT control CLI for the on-site Windows 11 station (R2, R6, R9, T2).
.EXAMPLE
  .\host\cit-station.ps1 status
  .\host\cit-station.ps1 pause -Operator it-lead -Reason "USB cable inspection" -DisableRemote
  .\host\cit-station.ps1 resume -Operator it-lead
  .\host\cit-station.ps1 stop-mirror
  .\host\cit-station.ps1 flag-attention -Category android_lock -Operator op-a
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('status', 'preflight', 'pause', 'resume', 'flag-attention', 'clear-attention', 'stop-mirror', 'start-mirror')]
    [string]$Command,

    [Parameter()][string]$ConfigPath = 'C:\ProgramData\CITStation\config\station.json',
    [Parameter()][string]$Operator = $env:USERNAME,
    [Parameter()][string]$Reason = '',
    [Parameter()][ValidateSet('android_lock', 'black_screen', 'meta_challenge', 'other_blocker')][string]$Category = 'other_blocker',
    [Parameter()][switch]$DisableRemote,
    [Parameter()][string]$OperatorToken = $env:CIT_OPERATOR_TOKEN
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$libDir = Join-Path $PSScriptRoot 'lib'
Import-Module (Join-Path $libDir 'StationConfig.psm1') -Force
Import-Module (Join-Path $libDir 'StationState.psm1') -Force
Import-Module (Join-Path $libDir 'AdbDevice.psm1') -Force
Import-Module (Join-Path $libDir 'RustDeskGuard.psm1') -Force

$cfg = Get-StationConfig -ConfigPath $ConfigPath
$dataDir = [string]$cfg.program_data_dir

function Sync-MonitorAction {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][hashtable]$Body
    )
    if ([string]::IsNullOrWhiteSpace($OperatorToken)) {
        Write-Verbose 'CIT_OPERATOR_TOKEN not set; skipping direct off-site API sync (next heartbeat will still report maintenance).'
        return
    }
    $url = ([string]$cfg.monitor_base_url).TrimEnd('/') + $Path
    try {
        Invoke-RestMethod `
            -Uri $url `
            -Method Post `
            -ContentType 'application/json; charset=utf-8' `
            -Headers @{ Authorization = "Bearer $OperatorToken" } `
            -Body ($Body | ConvertTo-Json -Compress) `
            -TimeoutSec 10 | Out-Null
    } catch {
        Write-Warning "Off-site monitor API sync failed ($Path): $($_.Exception.Message)"
    }
}

switch ($Command) {
    'status' {
        $probe = Invoke-AdbDeviceProbe -Config $cfg
        $maint = Get-MaintenanceState -ProgramDataDir $dataDir
        $blocker = Get-BlockerState -ProgramDataDir $dataDir
        $launcher = Get-LauncherState -ProgramDataDir $dataDir
        $rd = Get-RustDeskServiceStatus -ServiceName ([string]$cfg.rustdesk_service_name)
        $out = [ordered]@{
            site_alias        = $cfg.site_alias
            phone_alias       = $cfg.phone_alias
            utc_time          = Get-UtcIsoNow
            rustdesk_running  = $rd
            usb_device_state  = $probe.UsbDeviceState
            power_ok          = $probe.PowerOk
            battery_level     = $probe.BatteryLevel
            adb_localhost     = $probe.AdbLocalhostOnly
            maintenance       = $maint
            blocker           = $blocker
            launcher          = $launcher
        }
        $out | ConvertTo-Json -Depth 5
    }

    'preflight' {
        & (Join-Path $PSScriptRoot 'station-launcher.ps1') -ConfigPath $ConfigPath -PreflightOnly -SkipGroupCheck
        exit $LASTEXITCODE
    }

    'pause' {
        if ([string]::IsNullOrWhiteSpace($Reason)) {
            throw 'Provide -Reason when pausing the station (R9).'
        }
        Set-MaintenanceState -ProgramDataDir $dataDir -Enabled $true -OperatorAlias $Operator -Reason $Reason -RemoteDisabled ([bool]$DisableRemote) | Out-Null

        # Stop mirror cleanly
        $launcher = Get-LauncherState -ProgramDataDir $dataDir
        Set-LauncherState -ProgramDataDir $dataDir -State ([ordered]@{
            scrcpy_pid       = $null
            paired_serial    = [string]$cfg.paired_serial
            intentional_stop = $true
            retry_count      = 0
            last_exit_code   = 0
            last_launch_utc  = $launcher.last_launch_utc
            last_check_utc   = Get-UtcIsoNow
            status           = 'maintenance'
        })
        Get-Process -Name 'scrcpy' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

        if ($DisableRemote) {
            $svcName = [string]$cfg.rustdesk_service_name
            try {
                Stop-Service -Name $svcName -Force -ErrorAction Stop
                Set-Service -Name $svcName -StartupType Disabled -ErrorAction Stop
                Write-Host "RustDesk service '$svcName' stopped and disabled (R9)." -ForegroundColor Yellow
            } catch {
                Write-Warning "Failed to disable RustDesk service '$svcName' (run as Administrator): $($_.Exception.Message)"
            }
        }

        Write-StationAuditLog -ProgramDataDir $dataDir -StationAlias ([string]$cfg.site_alias) -State 'maintenance' `
            -ErrorCategory 'maintenance' -ActionCode 'manual_pause' -OperatorAlias $Operator

        Sync-MonitorAction -Path "/api/v1/stations/$($cfg.site_alias)/maintenance" -Body @{
            enabled        = $true
            operator_alias = $Operator
            reason         = $Reason
        }
        Write-Host "Station $($cfg.site_alias) paused by $Operator ($Reason)." -ForegroundColor Yellow
    }

    'resume' {
        $maint = Get-MaintenanceState -ProgramDataDir $dataDir
        if ($maint.remote_disabled) {
            $svcName = [string]$cfg.rustdesk_service_name
            try {
                Set-Service -Name $svcName -StartupType Automatic -ErrorAction Stop
                Start-Service -Name $svcName -ErrorAction Stop
                Write-Host "RustDesk service '$svcName' re-enabled and started." -ForegroundColor Green
            } catch {
                Write-Warning "Failed to re-enable RustDesk service '$svcName' (run as Administrator): $($_.Exception.Message)"
            }
        }

        # R9: Resuming requires explicit action AND fresh paired-device verification
        $probe = Invoke-AdbDeviceProbe -Config $cfg
        if (-not $probe.IsAuthorized) {
            throw "Resume aborted (R9): Fresh paired-device check failed ($($probe.UsbDeviceState) — $($probe.Reason))."
        }
        if (-not $probe.AdbLocalhostOnly) {
            throw 'Resume aborted (R8): ADB is listening on a non-loopback address.'
        }

        Set-MaintenanceState -ProgramDataDir $dataDir -Enabled $false -OperatorAlias $Operator -Reason 'Resumed' -RemoteDisabled $false | Out-Null
        Write-StationAuditLog -ProgramDataDir $dataDir -StationAlias ([string]$cfg.site_alias) -State 'healthy' `
            -ErrorCategory 'none' -ActionCode 'manual_resume' -OperatorAlias $Operator

        Sync-MonitorAction -Path "/api/v1/stations/$($cfg.site_alias)/maintenance" -Body @{
            enabled        = $false
            operator_alias = $Operator
            reason         = 'Resumed after fresh device check'
        }
        Write-Host "Station $($cfg.site_alias) resumed by $Operator after fresh paired-device check." -ForegroundColor Green
    }

    'flag-attention' {
        Set-BlockerState -ProgramDataDir $dataDir -Active $true -Category $Category -OperatorAlias $Operator | Out-Null
        Write-StationAuditLog -ProgramDataDir $dataDir -StationAlias ([string]$cfg.site_alias) -State 'needs_attention' `
            -ErrorCategory $Category -ActionCode 'operator_report' -OperatorAlias $Operator
        Sync-MonitorAction -Path "/api/v1/stations/$($cfg.site_alias)/attention" -Body @{
            operator_alias = $Operator
            category       = $Category
            action_code    = 'operator_report'
        }
        Write-Host "Station $($cfg.site_alias) marked Needs attention ($Category) by $Operator." -ForegroundColor Red
    }

    'clear-attention' {
        Set-BlockerState -ProgramDataDir $dataDir -Active $false -Category $null -OperatorAlias $Operator | Out-Null
        Write-StationAuditLog -ProgramDataDir $dataDir -StationAlias ([string]$cfg.site_alias) -State 'recovering' `
            -ErrorCategory 'none' -ActionCode 'attention_cleared' -OperatorAlias $Operator
        Sync-MonitorAction -Path "/api/v1/stations/$($cfg.site_alias)/attention/clear" -Body @{
            operator_alias = $Operator
        }
        Write-Host "Attention blocker cleared on $($cfg.site_alias) by $Operator." -ForegroundColor Green
    }

    'stop-mirror' {
        $launcher = Get-LauncherState -ProgramDataDir $dataDir
        Set-LauncherState -ProgramDataDir $dataDir -State ([ordered]@{
            scrcpy_pid       = $null
            paired_serial    = [string]$cfg.paired_serial
            intentional_stop = $true
            retry_count      = 0
            last_exit_code   = 0
            last_launch_utc  = $launcher.last_launch_utc
            last_check_utc   = Get-UtcIsoNow
            status           = 'StopClean'
        })
        Get-Process -Name 'scrcpy' -ErrorAction SilentlyContinue | ForEach-Object {
            if (-not $_.CloseMainWindow()) {
                Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
            }
        }
        Write-StationAuditLog -ProgramDataDir $dataDir -StationAlias ([string]$cfg.site_alias) -State 'recovering' `
            -ErrorCategory 'none' -ActionCode 'manual_stop_mirror' -OperatorAlias $Operator
        Write-Host 'Mirror stopped cleanly (intentional stop persists; R5/T2).' -ForegroundColor Yellow
    }

    'start-mirror' {
        Start-Process -FilePath 'powershell.exe' -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass',
            '-File', (Join-Path $PSScriptRoot 'station-launcher.ps1'),
            '-ConfigPath', $ConfigPath
        )
        Write-Host 'Interactive station launcher started.' -ForegroundColor Green
    }
}
