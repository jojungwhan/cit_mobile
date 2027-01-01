# Station Rollback Runbook (Section 07)

**Runbook Version:** `1.0.0`  
**Owner:** IT (with Marketing verifying Meta campaign state)

Execute this procedure whenever a site pilot ends, fails an acceptance gate, or must be decommissioned immediately.

---

## 1. Pause & Stop Station Automation (Host)

From an **elevated Administrator PowerShell** on the on-site Windows 11 mini PC (or via local physical console if remote access is already down):

1. Put the station into Maintenance first so off-site monitoring records an explicit IT action rather than an outage:
   ```powershell
   .\host\cit-station.ps1 pause -Operator <it-alias> -Reason "Pilot rollback" -DisableRemote
   ```
2. Run the automated host cleanup script:
   ```powershell
   .\host\uninstall-rollback.ps1 -Operator <it-alias> -RemoveProgramData
   ```
   This script:
   - Unregisters Scheduled Tasks `CIT-Station-Monitor` and `CIT-Station-Launcher`.
   - Stops any running `scrcpy.exe` and `adb.exe` processes.
   - Removes the `CIT-Station-Block-External-ADB` Windows Firewall rule.
   - Removes machine environment variable `ANDROID_USER_HOME`.
   - Securely deletes `C:\ProgramData\CITStation\` (including DPAPI heartbeat token, `adbkey`/`adbkey.pub`, state files, and local logs).

---

## 2. Revoke Remote Access (RustDesk & Windows)

- [ ] Stop and disable the `RustDesk` Windows service (`Stop-Service RustDesk; Set-Service RustDesk -StartupType Disabled`), then uninstall RustDesk if no longer authorized on this host.
- [ ] Delete `C:\Windows\ServiceProfiles\LocalService\AppData\Roaming\RustDesk` and any `%APPDATA%\RustDesk` profiles (removing permanent password hash and TOTP secret).
- [ ] Remove the station entry from remote operator RustDesk address books and revoke any self-hosted `hbbs`/`hbbr` or VPN/IP allowlist rules.
- [ ] Disable or remove pilot-only named Windows operator accounts and the `CIT-Station-Operators` group if no longer required.

---

## 3. Revoke Phone Trust & Sign Out of Meta (Android)

- [ ] Disconnect the USB cable.
- [ ] On the Android phone: **Settings -> Developer Options -> Revoke USB debugging authorizations**.
- [ ] Turn **USB debugging OFF** (and Developer Options OFF if that matches the recorded baseline).
- [ ] Open Instagram, Meta Ads Manager, and Meta Business Suite on the phone:
  - [ ] Delete **only** pilot drafts created during testing (do not alter live campaigns).
  - [ ] Sign out of all CIT Meta accounts on the device.
- [ ] Remove stored device/app credentials and restore recorded prior Android settings (location permissions, screen timeout, keyboard).

---

## 4. Restore Host Baseline & Off-Site Monitor Cleanup

- [ ] Restore recorded Windows power/sleep settings and BIOS AC power recovery setting from Section 1 of `docs/install-checklist.md`.
- [ ] On the off-site monitor, revoke the station's Bearer token in `monitor/.env` and restart the monitor container (or archive the exported 72-hour trial report and shut down the monitor stack).
- [ ] Purge any secrets from CIT's secret manager that are no longer needed, keeping redacted pilot evidence per retention policy.

---

## 5. Rollback Verification Sign-Off

| Verification Check | Result (Pass/Fail) | Verified By / UTC |
|---|---|---|
| Remote RustDesk connection attempt from another network is **rejected/unreachable** | `___` | `___` |
| `adb devices` no longer shows the handset as authorized; `adbkey` deleted | `___` | `___` |
| Scheduled Tasks `CIT-Station-Monitor` & `CIT-Station-Launcher` removed | `___` | `___` |
| Meta accounts signed out on handset; pilot drafts removed | `___` | `___` |
| Marketing confirms **live campaigns untouched** and **KRW 0 pilot spend** | `___` | `___` |
