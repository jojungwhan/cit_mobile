# RetryPolicy.psm1 — Deterministic R5 retry cadence & stop rules (PS 5.1+)
Set-StrictMode -Version Latest

$script:BlockedDeviceStates = @('mismatch', 'unauthorized', 'multiple_devices', 'wireless_adb_detected')

function Get-NextRetryDecision {
    <#
    .SYNOPSIS
      Implements PRD R5:
      - Clean exit (code 0) or intentional stop -> StopClean (persist stop, do not relaunch).
      - Maintenance enabled -> StopMaintenance.
      - Open blocker, revoked trust, or device mismatch -> StopBlocked.
      - Unexpected exit (including codes 1 or 2, or forced kill):
          * Attempts 1..8  -> 15s interval (8 * 15s = 2 minutes)
          * Attempts >= 9  -> 60s interval
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][int]$ExitCode,
        [Parameter(Mandatory = $true)][int]$AttemptNumber,
        [Parameter(Mandatory = $true)][string]$DeviceState,
        [Parameter()][bool]$MaintenanceEnabled = $false,
        [Parameter()][bool]$BlockerActive = $false,
        [Parameter()][bool]$IntentionalStop = $false
    )

    if ($MaintenanceEnabled) {
        return [PSCustomObject]@{
            Action       = 'StopMaintenance'
            DelaySeconds = 0
            Reason       = 'Maintenance mode is active (R9).'
        }
    }

    if ($IntentionalStop -or $ExitCode -eq 0) {
        return [PSCustomObject]@{
            Action       = 'StopClean'
            DelaySeconds = 0
            Reason       = 'Clean exit or intentional stop persists (R5/T2).'
        }
    }

    if ($BlockerActive -or ($script:BlockedDeviceStates -contains $DeviceState)) {
        return [PSCustomObject]@{
            Action       = 'StopBlocked'
            DelaySeconds = 0
            Reason       = "Retry halted due to device/security blocker ($DeviceState)."
        }
    }

    $delay = if ($AttemptNumber -le 8) { 15 } else { 60 }
    return [PSCustomObject]@{
        Action       = 'Retry'
        DelaySeconds = $delay
        Reason       = "Unexpected exit ($ExitCode); probing paired USB device in ${delay}s (attempt $AttemptNumber)."
    }
}

Export-ModuleMember -Function Get-NextRetryDecision
