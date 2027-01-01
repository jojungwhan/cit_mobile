<#
.SYNOPSIS
  Session 1 interactive preflight banner & scrcpy supervisor (R2, R3, R4, R5, R6, R7, R8, R9).
  Runs ONLY in the authorized interactive operator session; enforces a single scrcpy window.
#>
[CmdletBinding()]
param(
    [Parameter()][string]$ConfigPath = 'C:\ProgramData\CITStation\config\station.json',
    [Parameter()][switch]$PreflightOnly,
    [Parameter()][switch]$SkipGroupCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$libDir = Join-Path $PSScriptRoot 'lib'
Import-Module (Join-Path $libDir 'StationConfig.psm1') -Force
Import-Module (Join-Path $libDir 'StationState.psm1') -Force
Import-Module (Join-Path $libDir 'AdbDevice.psm1') -Force
Import-Module (Join-Path $libDir 'RustDeskGuard.psm1') -Force
Import-Module (Join-Path $libDir 'RetryPolicy.psm1') -Force

function Test-AuthorizedOperatorMembership {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$GroupName)

    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
    if ($principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
        return $true
    }
    return $principal.IsInRole($GroupName)
}

function Show-OperatorPreflightBanner {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][PSCustomObject]$Config,
        [Parameter(Mandatory = $true)][PSCustomObject]$Probe,
        [Parameter(Mandatory = $true)][PSCustomObject]$Maintenance,
        [Parameter(Mandatory = $true)][PSCustomObject]$Blocker,
        [Parameter(Mandatory = $true)][string]$CheckUtc,
        [Parameter(Mandatory = $true)][string]$CheckKst
    )

    Write-Host ''
    Write-Host '========================================================================' -ForegroundColor Cyan
    Write-Host "  CIT REMOTE ANDROID STATION  |  SITE: $($Config.site_alias)  |  PHONE: $($Config.phone_alias)" -ForegroundColor Cyan
    Write-Host '========================================================================' -ForegroundColor Cyan
    Write-Host "  Last Check (UTC) : $CheckUtc"
    Write-Host "  Last Check (KST) : $CheckKst"
    Write-Host "  Paired USB State : $($Probe.UsbDeviceState)  ($($Probe.Reason))"
    Write-Host "  Power / Battery  : power_ok=$($Probe.PowerOk)  level=$($Probe.BatteryLevel)%"
    Write-Host "  ADB Localhost    : $($Probe.AdbLocalhostOnly)"
    Write-Host "  Maintenance Mode : $($Maintenance.enabled) $(if ($Maintenance.enabled) { "($($Maintenance.operator_alias): $($Maintenance.reason))" } else { '' })"
    Write-Host "  Open Blocker     : $($Blocker.active) $(if ($Blocker.active) { "($($Blocker.category))" } else { '' })"
    Write-Host '  Safety Rule (R7) : Mirror only — never replay taps or auto-unlock (R6).'
    Write-Host '========================================================================' -ForegroundColor Cyan
    Write-Host ''
}

function Format-WindowsArgument {
    param([Parameter(Mandatory = $true)][string]$Value)
    if ($Value -match '[\s"]') {
        return '"' + ($Value -replace '"', '\"') + '"'
    }
    return $Value
}

function Build-ScrcpyArguments {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][PSCustomObject]$Config,
        [Parameter(Mandatory = $true)][string]$CheckUtc
    )

    $title = "$($Config.site_alias) | $($Config.phone_alias) | Checked $CheckUtc"
    $rawArgs = @(
        '--serial', [string]$Config.paired_serial,
        '--turn-screen-off',
        '--stay-awake',
        '--no-audio',
        '--no-clipboard-autosync',
        '--window-title', $title
    )

    if (-not [string]::IsNullOrWhiteSpace([string]$Config.scrcpy_keyboard_mode) -and ([string]$Config.scrcpy_keyboard_mode -ne 'sdk')) {
        $rawArgs += @('--keyboard', [string]$Config.scrcpy_keyboard_mode)
    }

    if ($null -ne $Config.scrcpy_extra_args) {
        foreach ($extra in $Config.scrcpy_extra_args) {
            if (-not [string]::IsNullOrWhiteSpace([string]$extra)) {
                $rawArgs += [string]$extra
            }
        }
    }

    $quoted = @($rawArgs | ForEach-Object { Format-WindowsArgument -Value $_ })
    return ,$quoted
}

$cfg = Get-StationConfig -ConfigPath $ConfigPath
$dataDir = [string]$cfg.program_data_dir
$retention = if ($null -ne $cfg.log_retention_days) { [int]$cfg.log_retention_days } else { 30 }

if (-not $SkipGroupCheck) {
    if (-not (Test-AuthorizedOperatorMembership -GroupName ([string]$cfg.authorized_windows_group))) {
        Write-Error "Access denied (R8): Current Windows user is not in authorized group '$($cfg.authorized_windows_group)'."
        exit 5
    }
}

# R4: Single scrcpy launcher instance per station
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, 'Global\CITStationScrcpyLauncher', [ref]$createdNew)
if (-not $createdNew -and (-not $PreflightOnly)) {
    Write-Warning 'Another CIT station launcher instance is already running (R4 single-window rule). Exiting.'
    exit 0
}

try {
    $attempt = 0

    while ($true) {
        $checkUtc = Get-UtcIsoNow
        $checkKst = Get-KstDisplayNow
        $maint = Get-MaintenanceState -ProgramDataDir $dataDir
        $blocker = Get-BlockerState -ProgramDataDir $dataDir
        $probe = Invoke-AdbDeviceProbe -Config $cfg

        Show-OperatorPreflightBanner -Config $cfg -Probe $probe -Maintenance $maint -Blocker $blocker -CheckUtc $checkUtc -CheckKst $checkKst

        if ($PreflightOnly) {
            if ($maint.enabled -or $blocker.active -or (-not $probe.IsAuthorized) -or (-not $probe.AdbLocalhostOnly)) {
                exit 2
            }
            exit 0
        }

        if ($maint.enabled) {
            Write-Warning "Launch blocked: station is in Maintenance mode (paused by $($maint.operator_alias): $($maint.reason))."
            Set-LauncherState -ProgramDataDir $dataDir -State ([ordered]@{
                scrcpy_pid       = $null
                paired_serial    = [string]$cfg.paired_serial
                intentional_stop = $true
                retry_count      = $attempt
                last_exit_code   = $null
                last_launch_utc  = $null
                last_check_utc   = $checkUtc
                status           = 'maintenance'
            })
            break
        }

        if ($blocker.active) {
            Write-Warning "Launch blocked: Needs attention blocker active ($($blocker.category)). Clear blocker before resuming."
            break
        }

        if (-not $probe.AdbLocalhostOnly) {
            Write-Error 'Launch blocked (R8): ADB server is listening on a non-loopback network interface.'
            break
        }

        if (-not $probe.IsAuthorized) {
            $decision = Get-NextRetryDecision `
                -ExitCode 1 `
                -AttemptNumber ($attempt + 1) `
                -DeviceState $probe.UsbDeviceState `
                -MaintenanceEnabled $false `
                -BlockerActive $false `
                -IntentionalStop $false

            Write-StationAuditLog `
                -ProgramDataDir $dataDir `
                -StationAlias ([string]$cfg.site_alias) `
                -State $(if ($decision.Action -eq 'StopBlocked') { 'needs_attention' } else { 'recovering' }) `
                -Retries $attempt `
                -ErrorCategory $probe.UsbDeviceState `
                -ActionCode 'preflight_blocked' `
                -RetentionDays $retention

            if ($decision.Action -ne 'Retry') {
                Write-Error "Control BLOCKED (R2/R5): $($probe.Reason) [$($decision.Reason)]"
                Set-BlockerState -ProgramDataDir $dataDir -Active $true -Category $probe.UsbDeviceState -OperatorAlias 'launcher' | Out-Null
                break
            }

            $attempt++
            Write-Warning $decision.Reason
            Set-LauncherState -ProgramDataDir $dataDir -State ([ordered]@{
                scrcpy_pid       = $null
                paired_serial    = [string]$cfg.paired_serial
                intentional_stop = $false
                retry_count      = $attempt
                last_exit_code   = 1
                last_launch_utc  = $null
                last_check_utc   = $checkUtc
                status           = 'waiting_for_usb'
            })
            Start-Sleep -Seconds $decision.DelaySeconds
            continue
        }

        # Paired device verified -> launch single scrcpy instance
        if (-not (Test-Path -LiteralPath ([string]$cfg.scrcpy_exe))) {
            Write-Error "scrcpy.exe not found at $($cfg.scrcpy_exe)"
            exit 3
        }

        $attempt = 0
        $scrcpyArgs = Build-ScrcpyArguments -Config $cfg -CheckUtc $checkUtc
        Write-Host "Starting scrcpy for $($cfg.phone_alias) (dark panel, stay-awake, no-audio, no-clipboard-autosync)..." -ForegroundColor Green

        $proc = Start-Process -FilePath ([string]$cfg.scrcpy_exe) -ArgumentList $scrcpyArgs -PassThru
        $launchUtc = Get-UtcIsoNow

        Set-LauncherState -ProgramDataDir $dataDir -State ([ordered]@{
            scrcpy_pid       = $proc.Id
            paired_serial    = [string]$cfg.paired_serial
            intentional_stop = $false
            retry_count      = 0
            last_exit_code   = $null
            last_launch_utc  = $launchUtc
            last_check_utc   = $checkUtc
            status           = 'running'
        })

        Write-StationAuditLog `
            -ProgramDataDir $dataDir `
            -StationAlias ([string]$cfg.site_alias) `
            -State 'healthy' `
            -Retries 0 `
            -ErrorCategory 'none' `
            -ActionCode 'scrcpy_started' `
            -RetentionDays $retention

        $proc.WaitForExit()
        $exitCode = $proc.ExitCode

        $postMaint = Get-MaintenanceState -ProgramDataDir $dataDir
        $postBlocker = Get-BlockerState -ProgramDataDir $dataDir
        $postLauncher = Get-LauncherState -ProgramDataDir $dataDir
        $postDeviceState = 'authorized'
        if ($exitCode -ne 0 -and (-not $postMaint.enabled) -and (-not $postLauncher.intentional_stop)) {
            $postProbe = Invoke-AdbDeviceProbe -Config $cfg
            $postDeviceState = $postProbe.UsbDeviceState
        }

        $nextAttempt = $attempt + 1
        $decision = Get-NextRetryDecision `
            -ExitCode $exitCode `
            -AttemptNumber $nextAttempt `
            -DeviceState $postDeviceState `
            -MaintenanceEnabled ([bool]$postMaint.enabled) `
            -BlockerActive ([bool]$postBlocker.active) `
            -IntentionalStop ([bool]$postLauncher.intentional_stop)

        Write-StationAuditLog `
            -ProgramDataDir $dataDir `
            -StationAlias ([string]$cfg.site_alias) `
            -State $(if ($decision.Action -eq 'StopBlocked') { 'needs_attention' } elseif ($decision.Action -eq 'StopMaintenance') { 'maintenance' } else { 'recovering' }) `
            -Retries $nextAttempt `
            -ErrorCategory $(if ($exitCode -eq 0) { 'none' } else { "scrcpy_exit_$exitCode" }) `
            -ActionCode $decision.Action.ToLowerInvariant() `
            -RetentionDays $retention

        Set-LauncherState -ProgramDataDir $dataDir -State ([ordered]@{
            scrcpy_pid       = $null
            paired_serial    = [string]$cfg.paired_serial
            intentional_stop = ($decision.Action -eq 'StopClean')
            retry_count      = if ($decision.Action -eq 'Retry') { $nextAttempt } else { 0 }
            last_exit_code   = $exitCode
            last_launch_utc  = $launchUtc
            last_check_utc   = Get-UtcIsoNow
            status           = $decision.Action
        })

        if ($decision.Action -ne 'Retry') {
            Write-Host "Supervisor stopped: $($decision.Reason)" -ForegroundColor Yellow
            break
        }

        $attempt = $nextAttempt
        Write-Warning $decision.Reason
        Start-Sleep -Seconds $decision.DelaySeconds
    }
} finally {
    if ($createdNew) {
        $mutex.ReleaseMutex()
    }
    $mutex.Dispose()
}
