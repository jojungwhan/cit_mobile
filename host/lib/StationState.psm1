# StationState.psm1 — Atomic JSON state files & 30-day redacted audit log (PS 5.1+)
Set-StrictMode -Version Latest

function Get-UtcIsoNow {
    return (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
}

function Get-KstDisplayNow {
    $utc = (Get-Date).ToUniversalTime()
    return ($utc.AddHours(9).ToString('yyyy-MM-dd HH:mm:ss') + ' KST')
}

function Initialize-Directory {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path $Path -Force | Out-Null
    }
}

function Write-JsonAtomic {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)]$Object
    )
    $dir = Split-Path -Parent $Path
    Initialize-Directory -Path $dir
    $tmp = "$Path.tmp.$PID"
    $json = $Object | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText($tmp, $json, [System.Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Read-JsonOrDefault {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][hashtable]$Default
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        return [PSCustomObject]$Default
    }
    try {
        $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
        if ([string]::IsNullOrWhiteSpace($raw)) {
            return [PSCustomObject]$Default
        }
        return ($raw | ConvertFrom-Json)
    } catch {
        return [PSCustomObject]$Default
    }
}

function Get-StateFilePath {
    param(
        [Parameter(Mandatory = $true)][string]$ProgramDataDir,
        [Parameter(Mandatory = $true)][string]$FileName
    )
    return [System.IO.Path]::Combine($ProgramDataDir, 'state', $FileName)
}

function Get-MaintenanceState {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$ProgramDataDir)
    $path = Get-StateFilePath -ProgramDataDir $ProgramDataDir -FileName 'maintenance.json'
    return Read-JsonOrDefault -Path $path -Default @{
        enabled         = $false
        operator_alias  = $null
        reason          = ''
        utc_time        = $null
        remote_disabled = $false
    }
}

function Set-MaintenanceState {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ProgramDataDir,
        [Parameter(Mandatory = $true)][bool]$Enabled,
        [Parameter(Mandatory = $true)][string]$OperatorAlias,
        [Parameter()][string]$Reason = '',
        [Parameter()][bool]$RemoteDisabled = $false
    )
    $path = Get-StateFilePath -ProgramDataDir $ProgramDataDir -FileName 'maintenance.json'
    $obj = [ordered]@{
        enabled         = $Enabled
        operator_alias  = $OperatorAlias
        reason          = $Reason
        utc_time        = Get-UtcIsoNow
        remote_disabled = $RemoteDisabled
    }
    Write-JsonAtomic -Path $path -Object $obj
    return [PSCustomObject]$obj
}

function Get-BlockerState {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$ProgramDataDir)
    $path = Get-StateFilePath -ProgramDataDir $ProgramDataDir -FileName 'blocker.json'
    return Read-JsonOrDefault -Path $path -Default @{
        active         = $false
        category       = $null
        operator_alias = $null
        utc_time       = $null
    }
}

function Set-BlockerState {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ProgramDataDir,
        [Parameter(Mandatory = $true)][bool]$Active,
        [Parameter()][string]$Category = $null,
        [Parameter()][string]$OperatorAlias = $null
    )
    $path = Get-StateFilePath -ProgramDataDir $ProgramDataDir -FileName 'blocker.json'
    $obj = [ordered]@{
        active         = $Active
        category       = $Category
        operator_alias = $OperatorAlias
        utc_time       = Get-UtcIsoNow
    }
    Write-JsonAtomic -Path $path -Object $obj
    return [PSCustomObject]$obj
}

function Get-LauncherState {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$ProgramDataDir)
    $path = Get-StateFilePath -ProgramDataDir $ProgramDataDir -FileName 'launcher.json'
    return Read-JsonOrDefault -Path $path -Default @{
        scrcpy_pid       = $null
        paired_serial    = $null
        intentional_stop = $false
        retry_count      = 0
        last_exit_code   = $null
        last_launch_utc  = $null
        last_check_utc   = $null
        status           = 'stopped'
    }
}

function Set-LauncherState {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ProgramDataDir,
        [Parameter(Mandatory = $true)][hashtable]$State
    )
    $path = Get-StateFilePath -ProgramDataDir $ProgramDataDir -FileName 'launcher.json'
    Write-JsonAtomic -Path $path -Object $State
}

function Write-StationAuditLog {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ProgramDataDir,
        [Parameter(Mandatory = $true)][string]$StationAlias,
        [Parameter(Mandatory = $true)][string]$State,
        [Parameter()][hashtable]$ComponentFlags = @{},
        [Parameter()][int]$Retries = 0,
        [Parameter()][string]$ErrorCategory = 'none',
        [Parameter()][string]$ActionCode = 'event',
        [Parameter()][string]$OperatorAlias = $null,
        [Parameter()][int]$RetentionDays = 30
    )
    $logDir = [System.IO.Path]::Combine($ProgramDataDir, 'logs')
    Initialize-Directory -Path $logDir

    $nowUtc = (Get-Date).ToUniversalTime()
    $file = [System.IO.Path]::Combine($logDir, "station-$($nowUtc.ToString('yyyy-MM-dd')).jsonl")

    # Strict Section 05 schema — never log screenshots, ad text, coordinates, PII, or tokens.
    $record = [ordered]@{
        station_alias   = $StationAlias
        utc_time        = $nowUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
        state           = $State
        component_flags = $ComponentFlags
        retries         = $Retries
        error_category  = $ErrorCategory
        action_code     = $ActionCode
        operator_alias  = $OperatorAlias
    }
    $line = ($record | ConvertTo-Json -Compress -Depth 5) + [Environment]::NewLine
    [System.IO.File]::AppendAllText($file, $line, [System.Text.UTF8Encoding]::new($false))

    # Enforce 30-day retention on daily JSONL files
    $cutoff = $nowUtc.AddDays(-1 * $RetentionDays)
    Get-ChildItem -LiteralPath $logDir -Filter 'station-*.jsonl' -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.LastWriteTimeUtc -lt $cutoff) {
            Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue
        }
    }
}

Export-ModuleMember -Function Get-UtcIsoNow, Get-KstDisplayNow, Initialize-Directory, Write-JsonAtomic, Read-JsonOrDefault, `
    Get-MaintenanceState, Set-MaintenanceState, Get-BlockerState, Set-BlockerState, `
    Get-LauncherState, Set-LauncherState, Write-StationAuditLog
