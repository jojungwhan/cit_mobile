# Failure Test Protocol (T1–T6) & 72-Hour Unattended Trial

**Protocol Version:** `1.0.0`  
**Owners:** IT + Marketing (with Site Observer present during Part A for safety)

> **Rules:**
> - Record UTC and KST timestamps for every test step.
> - Do **not** include credentials, TOTP codes, ad copy, precise coordinates, or screenshots of sensitive account pages in evidence logs.
> - Pilot spend limit is strictly **KRW 0** (stop at preview).

---

## Part A. Failure Tests (T1–T6)

### T1 — Security (R1, R2, R8)
| Case | Action | Expected Result | Pass/Fail & Timestamp |
|---|---|---|---|
| **T1a. Bad 2FA** | Connect via RustDesk from another network with valid permanent password and an **invalid** 2FA code. | Access denied immediately. | `___` |
| **T1b. Unapproved phone** | Disconnect paired phone and plug in a **different** Android phone via USB. | `station-launcher.ps1` blocks launch (`device_mismatch`), `scrcpy` does not start, monitor transitions to `Needs attention` and alerts IT. | `___` |
| **T1c. Two controllers** | While Operator 1 is connected and viewing the station, attempt a second simultaneous RustDesk connection from Controller 2. | Rejected at network/RustDesk gate OR host guard immediately closes `scrcpy`, locks Windows, and alerts `Needs attention`. Zero live account data reaches the unauthorized session. | `___` |
| **T1d. Revoked user** | Disable the test operator's Windows account / remove from `CIT-Station-Operators` (and rotate RustDesk credentials/allowlist). Retry login & launcher. | Sign-in and launcher both denied. | `___` |

### T2 — Session & USB Recovery (R5, R7, R9)
| Case | Action | Expected Result | Pass/Fail & Timestamp |
|---|---|---|---|
| **T2a. Clean close** | Close `scrcpy` cleanly (window X or `cit-station.ps1 stop-mirror`). Wait 2 minutes. | Intentional stop persists; `scrcpy` does **not** auto-relaunch. | `___` |
| **T2b. Manual relaunch** | Relaunch via `cit-station.ps1 start-mirror` (or launcher). | Single mirror window opens with dark panel. | `___` |
| **T2c. Forced unexpected exit** | Force-kill `scrcpy.exe` (`Stop-Process -Name scrcpy -Force`). | Supervisor detects non-zero exit, checks paired phone, and relaunches **one** mirror cleanly within 2 minutes. No actions replay. | `___` |
| **T2d. USB unplug/replug** | Physically unplug USB cable for 45 seconds, then reattach authorized cable. | Exit code 2 triggers 15s polling; single mirror returns within **2 minutes** of restored USB. Zero duplicate taps/actions. | `___` |
| **T2e. Maintenance pause/resume** | Run `cit-station.ps1 pause -Operator <alias> -Reason "T2 test"`. Verify retries stop and monitor shows `Maintenance`. Run `cit-station.ps1 resume -Operator <alias>`. | Pause suppresses retries/alerts; resume requires explicit command + fresh device check. | `___` |

### T3 — Network & Monitor Faults (R1, R7, Section 05)
| Case | Action | Expected Result | Pass/Fail & Timestamp |
|---|---|---|---|
| **T3a. Internet outage (3 min)** | Disconnect mini PC Ethernet/internet for 3 minutes, then restore. | Off-site Telegram `Offline` alert arrives by **minute 3**. Operator regains remote control within **5 minutes** of restoration, records a live check, and **one** recovery notice arrives after 2 healthy reports + live check. | `___` |
| **T3b. Monitor client stop** | Stop `CIT-Station-Monitor` task on host for 3 minutes, then restart it. | Off-site Telegram `Offline` alert arrives by **minute 3**. After restart + 2 healthy heartbeats + live check, **one** recovery notice arrives. | `___` |
| **T3c. Escalation check (optional verify)** | Leave a non-production test incident unacknowledged for 10 minutes. | Exactly **one** escalation message sent to duty owner at minute 10; acknowledging stops further escalation. | `___` |

### T4 — Host Restart & Power Cycle (R1, R4)
| Case | Action | Expected Result | Pass/Fail & Timestamp |
|---|---|---|---|
| **T4a. Windows restart** | Remotely restart Windows (`Restart-Computer`) with zero local input. | Off-site heartbeats resume before sign-in; operator reaches Windows login, signs in, and regains phone control within **10 minutes**. Confirm USB authorized and charging active. | `___` |
| **T4b. Controlled power cycle** | Cycle AC power (if BIOS AC power recovery supported). | Mini PC boots automatically, reaches Windows login, and operator regains phone control within **10 minutes**. Confirm USB and charging. | `___` |

### T5 — Android Secure Lock & Restart (R3, R6)
| Case | Action | Expected Result | Pass/Fail & Timestamp |
|---|---|---|---|
| **T5a. Secure phone lock** | Lock Android screen (trigger PIN/password prompt). Attempt remote recovery by authorized owner **without weakening lock**. | Record recovery time (must be **≤ 10 min**). If `FLAG_SECURE` black screen requires physical touch, mark `Needs attention`, record failure for strict 24/7. | Time: `___` s / Pass/Fail: `___` |
| **T5b. Full Android restart** | Reboot Android phone completely (`adb reboot` or device reboot). Attempt remote recovery by authorized owner **without weakening lock**. | Record recovery time (must be **≤ 10 min**). If Direct Boot (BFU) blocks USB until physical unlock, record failure for strict 24/7 and hold deployment. | Time: `___` s / Pass/Fail: `___` |

### T6 — Meta Workflows & Dark Panel (R2, R3, R7)
- [ ] Run M1–M4 comparison (`docs/templates/meta-comparison-m1-m4.md`) locally on Android and remotely after disconnecting and reconnecting RustDesk.
- [ ] Confirm required audience area and placement match between local and remote drafts.
- [ ] Confirm Korean text entry and deletion work cleanly without clipboard transfer.
- [ ] Local observer confirms physical display stays **dark** throughout remote operation.
- [ ] Delete pilot drafts and confirm **KRW 0** spend and zero published/scheduled ads.

---

## Part B. 72-Hour Uninterrupted Trial

**Start (UTC / KST):** `___` / `___`  
**End (UTC / KST):** `___` / `___`  
**No person may touch the mini PC, USB cable, or phone during the 72-hour window.**

### 1. Component Health (Automated via Off-Site Monitor)
- Run `python cli/citctl.py trial-report <SITE_ALIAS> --start <START_UTC> --end <END_UTC> --format markdown`.
- Acceptance target: **≥ 4,299 / 4,320** healthy 1-minute UTC intervals (**≥ 99.5%**). Missing, duplicate-only, degraded, or maintenance intervals earn **0 credit**.

### 2. Twelve 6-Hour Live Control Checks
Start each check disconnected from RustDesk on another network. Time from clicking **Connect** through 2FA + Windows sign-in/unlock to a harmless tap on the phone with visible feedback. Record each check via `citctl.py live-check`. Include at least one check after a **6-hour Windows-locked** interval.

| Check # | Scheduled Hour | UTC Time | Windows Locked Prior? | Time to Control (sec) | ≤ 60 s? | Operator Alias |
|---:|---:|---|---|---:|---|---|
| 1 | +6 h | `___` | Yes / No | `___` | `___` | `___` |
| 2 | +12 h | `___` | Yes / No | `___` | `___` | `___` |
| 3 | +18 h | `___` | Yes / No | `___` | `___` | `___` |
| 4 | +24 h | `___` | Yes / No | `___` | `___` | `___` |
| 5 | +30 h | `___` | Yes / No | `___` | `___` | `___` |
| 6 | +36 h | `___` | Yes / No | `___` | `___` | `___` |
| 7 | +42 h | `___` | Yes / No | `___` | `___` | `___` |
| 8 | +48 h | `___` | Yes / No | `___` | `___` | `___` |
| 9 | +54 h | `___` | Yes / No | `___` | `___` | `___` |
| 10 | +60 h | `___` | Yes / No | `___` | `___` | `___` |
| 11 | +66 h | `___` | Yes / No | `___` | `___` | `___` |
| 12 | +72 h | `___` | Yes / No | `___` | `___` | `___` |

**Target:** `12 / 12` within `60` seconds.

### 3. Physical Checks (No Touching)
- [ ] **Hour 0 visual check:** Panel dark, charging indicator/telemetry healthy, cables secure, safe temperature/ventilation.
- [ ] **Hour 72 visual check:** Panel dark, charging healthy, zero unexpected illumination, zero safety issues, **0 unplanned site interventions**, **KRW 0 spend**.
