<#
.SYNOPSIS
  Provisioning installer for the on-site Windows 11 mini PC (Milestone 2, R2/R4/R8).
  Must be run from an elevated Administrator PowerShell.
  Stores NO Windows login credentials in Scheduled Tasks (R4).
#>
#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ConfigSource,

    [Parameter(Mandatory = $true)]
    [string]$HeartbeatToken,

    [Parameter()]
    [string]$InstallRoot = 'C:\Program Files\CITStation\host'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$libDir = Join-Path $PSScriptRoot 'lib'
Import-Module (Join-Path $libDir 'StationConfig.psm1') -Force
Import-Module (Join-Path $libDir 'StationState.psm1') -Force

$cfg = Get-StationConfig -ConfigPath $ConfigSource
$dataDir = [string]$cfg.program_data_dir
$adbHome = [string]$cfg.android_user_home
$opGroup = [string]$cfg.authorized_windows_group

# 1. Ensure least-privilege local group exists (R8)
if (-not (Get-LocalGroup -Name $opGroup -ErrorAction SilentlyContinue)) {
    New-LocalGroup -Name $opGroup -Description 'Authorized CIT Remote Android Station operators' | Out-Null
    Write-Host "Created local security group '$opGroup'. Add authorized named standard users to this group." -ForegroundColor Green
}

# 2. Deploy read-only host scripts into Program Files
Initialize-Directory -Path $InstallRoot
Copy-Item -Path (Join-Path $PSScriptRoot '*') -Destination $InstallRoot -Recurse -Force -Exclude 'tests'

# 3. Create ProgramData directories & copy non-secret station.json
foreach ($sub in @('config', 'secrets', 'adb', 'state', 'logs')) {
    Initialize-Directory -Path ([System.IO.Path]::Combine($dataDir, $sub))
}
$installedConfig = [System.IO.Path]::Combine($dataDir, 'config', 'station.json')
Copy-Item -LiteralPath $ConfigSource -Destination $installedConfig -Force

# 4. Protect heartbeat Bearer token with machine-scoped DPAPI + locked NTFS ACL
$tokenPath = Get-StationTokenPath -Config $cfg
Protect-StationToken -Token $HeartbeatToken -Path $tokenPath -Scope LocalMachine

$secretsDir = [System.IO.Path]::Combine($dataDir, 'secrets')
$secAcl = New-Object System.Security.AccessControl.DirectorySecurity
$secAcl.SetAccessRuleProtection($true, $false)
foreach ($id in @('NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators')) {
    $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
        $id, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'
    )
    $secAcl.AddAccessRule($rule)
}
Set-Acl -LiteralPath $secretsDir -AclObject $secAcl

# 5. Shared machine-wide ANDROID_USER_HOME with strict ACL (SYSTEM + Admins + Operators ONLY)
Initialize-Directory -Path $adbHome
$adbAcl = New-Object System.Security.AccessControl.DirectorySecurity
$adbAcl.SetAccessRuleProtection($true, $false)
foreach ($id in @('NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators')) {
    $adbAcl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
        $id, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'
    )))
}
$adbAcl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
    $opGroup, 'Modify', 'ContainerInherit,ObjectInherit', 'None', 'Allow'
)))
Set-Acl -LiteralPath $adbHome -AclObject $adbAcl
[System.Environment]::SetEnvironmentVariable('ANDROID_USER_HOME', $adbHome, [System.EnvironmentVariableTarget]::Machine)

# Grant Operators write access to state & logs (needed by interactive Session 1 launcher)
foreach ($sub in @('state', 'logs')) {
    $subPath = [System.IO.Path]::Combine($dataDir, $sub)
    $subAcl = Get-Acl -LiteralPath $subPath
    $subAcl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
        $opGroup, 'Modify', 'ContainerInherit,ObjectInherit', 'None', 'Allow'
    )))
    Set-Acl -LiteralPath $subPath -AclObject $subAcl
}

# 6. Firewall rule: keep ADB strictly off non-loopback networks (R8)
$fwName = 'CIT-Station-Block-External-ADB'
Get-NetFirewallRule -DisplayName $fwName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule `
    -DisplayName $fwName `
    -Direction Inbound `
    -Action Block `
    -Protocol TCP `
    -LocalPort 5037 `
    -RemoteAddress Any `
    -Profile Any | Out-Null

# 7. Scheduled Task 1 (R4): Session 0 Startup Monitor as SYSTEM (NO stored credentials)
$monScript = [System.IO.Path]::Combine($InstallRoot, 'station-monitor.ps1')
$monAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$monScript`" -ConfigPath `"$installedConfig`""
$monTrigger = New-ScheduledTaskTrigger -AtStartup
$monPrincipal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$monSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName 'CIT-Station-Monitor' `
    -Action $monAction `
    -Trigger $monTrigger `
    -Principal $monPrincipal `
    -Settings $monSettings `
    -Force | Out-Null

# 8. Scheduled Task 2 (R4): Session 1 Interactive Launcher at Logon for CIT-Station-Operators (NO stored credentials)
$launchScript = [System.IO.Path]::Combine($InstallRoot, 'station-launcher.ps1')
$launchAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$launchScript`" -ConfigPath `"$installedConfig`""
$launchTrigger = New-ScheduledTaskTrigger -AtLogOn
$launchPrincipal = New-ScheduledTaskPrincipal -GroupId $opGroup -RunLevel Limited
$launchSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName 'CIT-Station-Launcher' `
    -Action $launchAction `
    -Trigger $launchTrigger `
    -Principal $launchPrincipal `
    -Settings $launchSettings `
    -Force | Out-Null

Start-ScheduledTask -TaskName 'CIT-Station-Monitor'

Write-Host ''
Write-Host 'Provisioning complete:' -ForegroundColor Green
Write-Host "  - Config installed : $installedConfig"
Write-Host "  - DPAPI token      : $tokenPath (SYSTEM + Administrators only)"
Write-Host "  - ANDROID_USER_HOME: $adbHome"
Write-Host "  - Firewall rule    : $fwName (blocks external TCP 5037)"
Write-Host '  - Startup task     : CIT-Station-Monitor (started)'
Write-Host "  - Logon task       : CIT-Station-Launcher (for group $opGroup)"
Write-Host 'Next: Complete Sections 6 & 9 of docs/install-checklist.md (delete temporary station.local.json!).' -ForegroundColor Cyan
