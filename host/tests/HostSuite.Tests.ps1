# Pester 3.4+ compatible unit test suite for Windows host PowerShell modules (R2, R5, R8, R9, Section 05)
$libDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'lib'
Import-Module (Join-Path $libDir 'StationConfig.psm1') -Force
Import-Module (Join-Path $libDir 'StationState.psm1') -Force
Import-Module (Join-Path $libDir 'AdbDevice.psm1') -Force
Import-Module (Join-Path $libDir 'RustDeskGuard.psm1') -Force
Import-Module (Join-Path $libDir 'RetryPolicy.psm1') -Force

Describe 'AdbDevice.psm1 — R2 paired device & R8 wireless ADB checks' {
    It 'authorizes exact paired USB serial and model (ignoring adb daemon startup lines)' {
        $lines = @(
            '* daemon not running; starting now at tcp:5037',
            '* daemon started successfully',
            'List of devices attached',
            'R5CW123456A            device usb:1-2 product:dm1q model:SM_S911N device:dm1q transport_id:1'
        )
        $devs = ConvertFrom-AdbDevicesOutput -Lines $lines
        $devs.Count | Should Be 1
        $res = Test-PairedDevice -Devices $devs -PairedSerial 'R5CW123456A' -ExpectedModel 'SM_S911N'
        $res.IsAuthorized | Should Be $true
        $res.UsbDeviceState | Should Be 'authorized'
    }

    It 'blocks mismatched USB phone and never auto-switches' {
        $lines = @(
            'List of devices attached',
            'OTHERPHONE999          device usb:1-2 model:Pixel_8 transport_id:2'
        )
        $devs = ConvertFrom-AdbDevicesOutput -Lines $lines
        $res = Test-PairedDevice -Devices $devs -PairedSerial 'R5CW123456A'
        $res.IsAuthorized | Should Be $false
        $res.UsbDeviceState | Should Be 'mismatch'
    }

    It 'blocks multiple attached USB devices' {
        $lines = @(
            'List of devices attached',
            'R5CW123456A            device usb:1-2 model:SM_S911N transport_id:1',
            'OTHERPHONE999          device usb:1-3 model:Pixel_8 transport_id:2'
        )
        $devs = ConvertFrom-AdbDevicesOutput -Lines $lines
        $res = Test-PairedDevice -Devices $devs -PairedSerial 'R5CW123456A'
        $res.IsAuthorized | Should Be $false
        $res.UsbDeviceState | Should Be 'multiple_devices'
    }

    It 'blocks revoked/unauthorized USB trust' {
        $lines = @(
            'List of devices attached',
            'R5CW123456A            unauthorized usb:1-2 transport_id:1'
        )
        $devs = ConvertFrom-AdbDevicesOutput -Lines $lines
        $res = Test-PairedDevice -Devices $devs -PairedSerial 'R5CW123456A'
        $res.IsAuthorized | Should Be $false
        $res.UsbDeviceState | Should Be 'unauthorized'
    }

    It 'blocks wireless ADB endpoints (R8)' {
        $lines = @(
            'List of devices attached',
            '192.168.1.50:5555      device model:SM_S911N transport_id:3'
        )
        $devs = ConvertFrom-AdbDevicesOutput -Lines $lines
        $res = Test-PairedDevice -Devices $devs -PairedSerial 'R5CW123456A'
        $res.IsAuthorized | Should Be $false
        $res.UsbDeviceState | Should Be 'wireless_adb_detected'
    }

    It 'reports absent when no phone is attached' {
        $lines = @('List of devices attached', '')
        $devs = ConvertFrom-AdbDevicesOutput -Lines $lines
        $res = Test-PairedDevice -Devices $devs -PairedSerial 'R5CW123456A'
        $res.IsAuthorized | Should Be $false
        $res.UsbDeviceState | Should Be 'absent'
    }

    It 'parses battery power & keyguard boolean flags cleanly' {
        $battOk = ConvertFrom-BatteryDumpsys -Lines @('  AC powered: false', '  USB powered: true', '  level: 78') -MinBatteryPct 20
        $battOk.PowerOk | Should Be $true
        $battOk.BatteryLevel | Should Be 78

        $battLow = ConvertFrom-BatteryDumpsys -Lines @('  AC powered: false', '  USB powered: false', '  level: 15') -MinBatteryPct 20
        $battLow.PowerOk | Should Be $false

        (ConvertFrom-KeyguardDumpsys -Lines @('  isKeyguardLocked=true')) | Should Be $true
        (ConvertFrom-KeyguardDumpsys -Lines @('  mShowingLockscreen=false')) | Should Be $false
        (ConvertFrom-KeyguardDumpsys -Lines @(' User "" (id=0): trusted=0, deviceLocked=1')) | Should Be $true
        (ConvertFrom-KeyguardDumpsys -Lines @(' User "" (id=0): trusted=0, deviceLocked=0')) | Should Be $false
    }
}

Describe 'RetryPolicy.psm1 — R5 retry cadence & stop rules' {
    It 'stops cleanly on exit code 0 (intentional close persists)' {
        $d = Get-NextRetryDecision -ExitCode 0 -AttemptNumber 1 -DeviceState 'authorized'
        $d.Action | Should Be 'StopClean'
        $d.DelaySeconds | Should Be 0
    }

    It 'retries every 15s for first 2 minutes (attempts 1..8) on codes 1 and 2' {
        $d1 = Get-NextRetryDecision -ExitCode 1 -AttemptNumber 1 -DeviceState 'absent'
        $d1.Action | Should Be 'Retry'
        $d1.DelaySeconds | Should Be 15

        $d8 = Get-NextRetryDecision -ExitCode 2 -AttemptNumber 8 -DeviceState 'absent'
        $d8.Action | Should Be 'Retry'
        $d8.DelaySeconds | Should Be 15
    }

    It 'backs off to 60s starting at attempt 9 (after 2 minutes)' {
        $d9 = Get-NextRetryDecision -ExitCode 2 -AttemptNumber 9 -DeviceState 'absent'
        $d9.Action | Should Be 'Retry'
        $d9.DelaySeconds | Should Be 60
    }

    It 'halts immediately on maintenance, mismatch, or revoked trust' {
        (Get-NextRetryDecision -ExitCode 2 -AttemptNumber 1 -DeviceState 'absent' -MaintenanceEnabled $true).Action | Should Be 'StopMaintenance'
        (Get-NextRetryDecision -ExitCode 1 -AttemptNumber 1 -DeviceState 'mismatch').Action | Should Be 'StopBlocked'
        (Get-NextRetryDecision -ExitCode 1 -AttemptNumber 1 -DeviceState 'unauthorized').Action | Should Be 'StopBlocked'
    }
}

Describe 'RustDeskGuard.psm1 — R8 concurrent controller detection' {
    It 'counts active --cm connection manager processes accurately' {
        $cmds = @(
            '"C:\Program Files\RustDesk\rustdesk.exe" --service',
            '"C:\Program Files\RustDesk\rustdesk.exe" --tray',
            '"C:\Program Files\RustDesk\rustdesk.exe" --cm',
            '"C:\Program Files\RustDesk\rustdesk.exe" --cm'
        )
        (Measure-RustDeskCmProcesses -CommandLines $cmds) | Should Be 2
    }
}

Describe 'StationConfig & StationState — DPAPI round-trip & atomic audit logs' {
    It 'encrypts and decrypts station bearer token via DPAPI and writes redacted JSONL' {
        $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("cit_test_" + [guid]::NewGuid().ToString('N'))
        try {
            $tokPath = Join-Path $tmpDir 'secrets\heartbeat.dpapi'
            Protect-StationToken -Token 'super-secret-station-token' -Path $tokPath -Scope CurrentUser
            $rawBytes = [System.IO.File]::ReadAllText($tokPath)
            ($rawBytes -like '*super-secret-station-token*') | Should Be $false

            $plain = Unprotect-StationToken -Path $tokPath -Scope CurrentUser
            $plain | Should Be 'super-secret-station-token'

            Set-MaintenanceState -ProgramDataDir $tmpDir -Enabled $true -OperatorAlias 'it-lead' -Reason 'Test' | Out-Null
            $m = Get-MaintenanceState -ProgramDataDir $tmpDir
            $m.enabled | Should Be $true
            $m.operator_alias | Should Be 'it-lead'

            Write-StationAuditLog -ProgramDataDir $tmpDir -StationAlias 'CIT-01' -State 'maintenance' `
                -ComponentFlags @{ maintenance = $true } -ErrorCategory 'maintenance' -ActionCode 'test' -OperatorAlias 'it-lead'
            $logFiles = @(Get-ChildItem -LiteralPath (Join-Path $tmpDir 'logs') -Filter 'station-*.jsonl')
            $logFiles.Count | Should Be 1
        } finally {
            Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
