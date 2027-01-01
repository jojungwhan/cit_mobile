# AdbDevice.psm1 — Strict USB paired-device verification, battery & lock probes (PS 5.1+)
Set-StrictMode -Version Latest

function ConvertFrom-AdbDevicesOutput {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [AllowEmptyString()]
        [AllowNull()]
        [string[]]$Lines
    )

    $devices = @()
    foreach ($raw in $Lines) {
        $line = $raw.Trim()
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -like 'List of devices attached*') { continue }
        if ($line.StartsWith('*')) { continue } # daemon startup lines
        if ($line -match '^adb(\.exe)?\s+server') { continue }

        $parts = $line -split '\s+'
        if ($parts.Length -lt 2) { continue }

        $serial = $parts[0]
        $state = $parts[1]
        $model = ''
        $product = ''
        $transportId = ''
        $hasUsbToken = $false

        for ($i = 2; $i -lt $parts.Length; $i++) {
            $tok = $parts[$i]
            if ($tok -like 'usb:*') { $hasUsbToken = $true }
            elseif ($tok -like 'model:*') { $model = $tok.Substring(6) }
            elseif ($tok -like 'product:*') { $product = $tok.Substring(8) }
            elseif ($tok -like 'transport_id:*') { $transportId = $tok.Substring(13) }
        }

        $isWireless = ($serial -match '^\d{1,3}(\.\d{1,3}){3}:\d+$') -or ($serial -like '*._adb-tls-*') -or ($serial -like '*:*')
        $isUsb = (-not $isWireless) -and ($hasUsbToken -or ($serial -notmatch '^emulator-'))

        $devices += [PSCustomObject]@{
            Serial      = $serial
            State       = $state
            Model       = $model
            Product     = $product
            TransportId = $transportId
            IsUsb       = $isUsb
            IsWireless  = $isWireless
        }
    }
    return ,$devices
}

function Test-PairedDevice {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [AllowNull()]
        [object[]]$Devices,

        [Parameter(Mandatory = $true)]
        [string]$PairedSerial,

        [Parameter()]
        [string]$ExpectedModel = ''
    )

    $wireless = @($Devices | Where-Object { $_.IsWireless })
    if ($wireless.Count -gt 0) {
        return [PSCustomObject]@{
            UsbDeviceState = 'wireless_adb_detected'
            IsAuthorized   = $false
            Reason         = 'Wireless ADB endpoint detected; wireless debugging must remain OFF (R8).'
            MatchedDevice  = $null
        }
    }

    $usbDevices = @($Devices | Where-Object { $_.IsUsb })
    if ($usbDevices.Count -eq 0) {
        return [PSCustomObject]@{
            UsbDeviceState = 'absent'
            IsAuthorized   = $false
            Reason         = 'Paired USB phone is not attached.'
            MatchedDevice  = $null
        }
    }

    if ($usbDevices.Count -gt 1) {
        return [PSCustomObject]@{
            UsbDeviceState = 'multiple_devices'
            IsAuthorized   = $false
            Reason         = "Multiple USB Android devices detected ($($usbDevices.Count)); refusing to auto-switch (R2)."
            MatchedDevice  = $null
        }
    }

    $dev = $usbDevices[0]
    if ($dev.Serial -ne $PairedSerial) {
        return [PSCustomObject]@{
            UsbDeviceState = 'mismatch'
            IsAuthorized   = $false
            Reason         = 'Attached USB phone does not match paired_serial (R2).'
            MatchedDevice  = $null
        }
    }

    if ($dev.State -eq 'unauthorized') {
        return [PSCustomObject]@{
            UsbDeviceState = 'unauthorized'
            IsAuthorized   = $false
            Reason         = 'Paired USB phone reports unauthorized (USB debugging trust lost or revoked).'
            MatchedDevice  = $dev
        }
    }

    if ($dev.State -ne 'device') {
        return [PSCustomObject]@{
            UsbDeviceState = 'absent'
            IsAuthorized   = $false
            Reason         = "Paired USB phone state is '$($dev.State)' (not ready)."
            MatchedDevice  = $dev
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($ExpectedModel) -and -not [string]::IsNullOrWhiteSpace($dev.Model)) {
        if ($dev.Model -ne $ExpectedModel) {
            return [PSCustomObject]@{
                UsbDeviceState = 'mismatch'
                IsAuthorized   = $false
                Reason         = "Attached device model '$($dev.Model)' does not match expected_model '$ExpectedModel'."
                MatchedDevice  = $null
            }
        }
    }

    return [PSCustomObject]@{
        UsbDeviceState = 'authorized'
        IsAuthorized   = $true
        Reason         = 'Paired USB phone verified and authorized.'
        MatchedDevice  = $dev
    }
}

function ConvertFrom-BatteryDumpsys {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [AllowEmptyString()]
        [AllowNull()]
        [string[]]$Lines,

        [Parameter()]
        [int]$MinBatteryPct = 20
    )

    $acPowered = $false
    $usbPowered = $false
    $wirelessPowered = $false
    $level = $null

    foreach ($raw in $Lines) {
        $line = $raw.Trim()
        if ($line -match '^AC powered:\s*(true|false)$') { $acPowered = ($Matches[1] -eq 'true') }
        elseif ($line -match '^USB powered:\s*(true|false)$') { $usbPowered = ($Matches[1] -eq 'true') }
        elseif ($line -match '^Wireless powered:\s*(true|false)$') { $wirelessPowered = ($Matches[1] -eq 'true') }
        elseif ($line -match '^level:\s*(\d+)$') { $level = [int]$Matches[1] }
    }

    $powered = ($acPowered -or $usbPowered -or $wirelessPowered)
    $levelOk = ($null -eq $level) -or ($level -ge $MinBatteryPct)
    $powerOk = $powered -and $levelOk

    return [PSCustomObject]@{
        PowerOk      = $powerOk
        Powered      = $powered
        BatteryLevel = $level
    }
}

function ConvertFrom-KeyguardDumpsys {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [AllowEmptyString()]
        [AllowNull()]
        [string[]]$Lines
    )

    foreach ($raw in $Lines) {
        if ($raw -match 'deviceLocked=(0|1)') { return ($Matches[1] -eq '1') }
        if ($raw -match 'isKeyguardLocked=(true|false)') { return ($Matches[1] -eq 'true') }
        if ($raw -match 'isStatusBarKeyguard=(true|false)') { return ($Matches[1] -eq 'true') }
        if ($raw -match 'mShowingLockscreen=(true|false)') { return ($Matches[1] -eq 'true') }
        if ($raw -match 'mInputRestricted=(true|false)') { return ($Matches[1] -eq 'true') }
        if ($raw -match 'mDreamingLockscreen=(true|false)') { return ($Matches[1] -eq 'true') }
    }
    return $null
}

function Test-AdbLocalhostOnly {
    [CmdletBinding()]
    param([Parameter()][int]$Port = 5037)

    try {
        $listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
        foreach ($l in $listeners) {
            if ($l.LocalAddress -notin @('127.0.0.1', '::1')) {
                return $false
            }
        }
        return $true
    } catch {
        # No listener yet or cmdlet unavailable -> assume safe if no external binding found
        return $true
    }
}

function Invoke-AdbCommand {
    param(
        [Parameter(Mandatory = $true)][string]$AdbExe,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $AdbExe @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return [PSCustomObject]@{
        ExitCode = $code
        Lines    = @($output | ForEach-Object { [string]$_ })
    }
}

function Invoke-AdbDeviceProbe {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [PSCustomObject]$Config
    )

    $adbExe = [string]$Config.adb_exe
    if (-not (Test-Path -LiteralPath $adbExe)) {
        return [PSCustomObject]@{
            UsbDeviceState        = 'adb_error'
            IsAuthorized          = $false
            Reason                = "adb.exe not found at $adbExe"
            PowerOk               = $false
            BatteryLevel          = $null
            AndroidKeyguardLocked = $null
            AdbLocalhostOnly      = (Test-AdbLocalhostOnly)
        }
    }

    $devRes = Invoke-AdbCommand -AdbExe $adbExe -Arguments @('devices', '-l')
    if ($devRes.ExitCode -ne 0) {
        return [PSCustomObject]@{
            UsbDeviceState        = 'adb_error'
            IsAuthorized          = $false
            Reason                = "adb devices failed (exit $($devRes.ExitCode))"
            PowerOk               = $false
            BatteryLevel          = $null
            AndroidKeyguardLocked = $null
            AdbLocalhostOnly      = (Test-AdbLocalhostOnly)
        }
    }

    $devices = ConvertFrom-AdbDevicesOutput -Lines $devRes.Lines
    $eval = Test-PairedDevice -Devices $devices -PairedSerial ([string]$Config.paired_serial) -ExpectedModel ([string]$Config.expected_model)

    $powerOk = $false
    $batteryLevel = $null
    $keyguardLocked = $null
    $usbState = $eval.UsbDeviceState
    $isAuth = $eval.IsAuthorized
    $reason = $eval.Reason

    if ($isAuth) {
        $serial = [string]$Config.paired_serial

        # Verify Android wireless debugging is OFF (R8)
        $wifiAdb = Invoke-AdbCommand -AdbExe $adbExe -Arguments @('-s', $serial, 'shell', 'settings', 'get', 'global', 'adb_wifi_enabled')
        $tcpPort = Invoke-AdbCommand -AdbExe $adbExe -Arguments @('-s', $serial, 'shell', 'getprop', 'service.adb.tcp.port')
        $wifiVal = (($wifiAdb.Lines -join '').Trim())
        $tcpVal = (($tcpPort.Lines -join '').Trim())
        if ($wifiVal -eq '1' -or ($tcpVal -match '^\d+$' -and [int]$tcpVal -gt 0)) {
            $usbState = 'wireless_adb_detected'
            $isAuth = $false
            $reason = 'Android wireless debugging or ADB TCP port is enabled (R8 violation).'
        } else {
            $minBatt = if ($null -ne $Config.min_battery_pct) { [int]$Config.min_battery_pct } else { 20 }
            $battRes = Invoke-AdbCommand -AdbExe $adbExe -Arguments @('-s', $serial, 'shell', 'dumpsys', 'battery')
            if ($battRes.ExitCode -eq 0) {
                $batt = ConvertFrom-BatteryDumpsys -Lines $battRes.Lines -MinBatteryPct $minBatt
                $powerOk = $batt.PowerOk
                $batteryLevel = $batt.BatteryLevel
            }

            $trustRes = Invoke-AdbCommand -AdbExe $adbExe -Arguments @('-s', $serial, 'shell', 'dumpsys', 'trust')
            if ($trustRes.ExitCode -eq 0) {
                $keyguardLocked = ConvertFrom-KeyguardDumpsys -Lines $trustRes.Lines
            }
            if ($null -eq $keyguardLocked) {
                $winRes = Invoke-AdbCommand -AdbExe $adbExe -Arguments @('-s', $serial, 'shell', 'dumpsys', 'window', 'policy')
                if ($winRes.ExitCode -eq 0) {
                    $keyguardLocked = ConvertFrom-KeyguardDumpsys -Lines $winRes.Lines
                }
            }
        }
    }

    return [PSCustomObject]@{
        UsbDeviceState        = $usbState
        IsAuthorized          = $isAuth
        Reason                = $reason
        PowerOk               = $powerOk
        BatteryLevel          = $batteryLevel
        AndroidKeyguardLocked = $keyguardLocked
        AdbLocalhostOnly      = (Test-AdbLocalhostOnly)
    }
}

Export-ModuleMember -Function ConvertFrom-AdbDevicesOutput, Test-PairedDevice, ConvertFrom-BatteryDumpsys, `
    ConvertFrom-KeyguardDumpsys, Test-AdbLocalhostOnly, Invoke-AdbDeviceProbe
