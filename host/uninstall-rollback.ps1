<#
.SYNOPSIS
  Automated Windows host cleanup for Section 07 Rollback.
  Must be run from an elevated Administrator PowerShell.
#>
#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Operator,
    [Parameter()][string]$ProgramDataDir = 'C:\ProgramData\CITStation',
    [Parameter()][string]$InstallRoot = 'C:\Program Files\CITStation\host',
    [Parameter()][switch]$RemoveProgramData,
    [Parameter()][switch]$DisableRustDeskService
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'

Write-Host "Starting CIT Station host rollback initiated by '$Operator'..." -ForegroundColor Yellow

# 1. Stop and remove Scheduled Tasks
foreach ($task in @('CIT-Station-Monitor', 'CIT-Station-Launcher')) {
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Removed scheduled task: $task"
    }
}

# 2. Stop scrcpy & adb
Get-Process -Name 'scrcpy' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process -Name 'adb' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

# 3. Optionally stop and disable RustDesk service
if ($DisableRustDeskService) {
    if (Get-Service -Name 'RustDesk' -ErrorAction SilentlyContinue) {
        Stop-Service -Name 'RustDesk' -Force -ErrorAction SilentlyContinue
        Set-Service -Name 'RustDesk' -StartupType Disabled -ErrorAction SilentlyContinue
        Write-Host 'Stopped and disabled RustDesk Windows service.'
    }
}

# 4. Remove external ADB firewall rule
Get-NetFirewallRule -DisplayName 'CIT-Station-Block-External-ADB' -ErrorAction SilentlyContinue | Remove-NetFirewallRule

# 5. Remove machine ANDROID_USER_HOME variable
[System.Environment]::SetEnvironmentVariable('ANDROID_USER_HOME', $null, [System.EnvironmentVariableTarget]::Machine)

# 6. Remove deployed scripts and (optionally) ProgramData secrets/adbkey/logs
if (Test-Path -LiteralPath $InstallRoot) {
    Remove-Item -LiteralPath $InstallRoot -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Removed host scripts: $InstallRoot"
}

if ($RemoveProgramData -and (Test-Path -LiteralPath $ProgramDataDir)) {
    Remove-Item -LiteralPath $ProgramDataDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Removed ProgramData (DPAPI token, adbkey, state, logs): $ProgramDataDir"
}

Write-Host ''
Write-Host 'Host rollback script finished. Complete the remaining manual steps in docs/rollback-runbook.md:' -ForegroundColor Cyan
Write-Host '  1. Delete RustDesk LocalService & user config profiles / uninstall RustDesk if decommissioned.'
Write-Host '  2. Revoke USB debugging authorizations on the Android phone and disable USB debugging.'
Write-Host '  3. Remove pilot drafts only and sign out of all Meta apps on the phone.'
Write-Host '  4. Restore recorded Windows power/BIOS baseline and verify remote access is closed.'
