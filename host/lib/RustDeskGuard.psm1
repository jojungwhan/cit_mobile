# RustDeskGuard.psm1 — RustDesk service probe & single-controller guard (R1, R8, T1)
Set-StrictMode -Version Latest

function Get-RustDeskServiceStatus {
    [CmdletBinding()]
    param(
        [Parameter()][string]$ServiceName = 'RustDesk'
    )
    try {
        $svc = Get-Service -Name $ServiceName -ErrorAction Stop
        return ($svc.Status -eq 'Running')
    } catch {
        return $false
    }
}

function Measure-RustDeskCmProcesses {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [AllowEmptyString()]
        [AllowNull()]
        [string[]]$CommandLines
    )
    $count = 0
    foreach ($cmd in $CommandLines) {
        if ([string]::IsNullOrWhiteSpace($cmd)) { continue }
        # RustDesk spawns connection manager child processes (--cm) for active incoming sessions.
        if ($cmd -match '(?i)rustdesk(\.exe)?.*(\s--cm(\s|$)|\s--server-cm(\s|$))') {
            $count++
        }
    }
    return $count
}

function Get-RustDeskActiveControllerCount {
    [CmdletBinding()]
    param()
    try {
        $procs = @(Get-CimInstance Win32_Process -Filter "Name = 'rustdesk.exe'" -ErrorAction Stop)
        $cmdLines = @($procs | ForEach-Object { [string]$_.CommandLine })
        return (Measure-RustDeskCmProcesses -CommandLines $cmdLines)
    } catch {
        return 0
    }
}

function Invoke-ConcurrentControllerLockdown {
    [CmdletBinding()]
    param(
        [Parameter()][Nullable[int]]$ScrcpyPid = $null
    )
    # R8 / T1 defense-in-depth: immediately close scrcpy mirror and lock Windows workstation
    if ($null -ne $ScrcpyPid) {
        Stop-Process -Id $ScrcpyPid -Force -ErrorAction SilentlyContinue
    }
    Get-Process -Name 'scrcpy' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    try {
        Start-Process -FilePath 'rundll32.exe' -ArgumentList 'user32.dll,LockWorkStation' -ErrorAction SilentlyContinue
    } catch {
        # Best effort when running from Session 0; interactive launcher also enforces lock check.
    }
}

Export-ModuleMember -Function Get-RustDeskServiceStatus, Measure-RustDeskCmProcesses, `
    Get-RustDeskActiveControllerCount, Invoke-ConcurrentControllerLockdown
