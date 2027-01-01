# Remote Android Station for Meta Ads — Product Requirements (Pilot 1.0)

**Organization:** CIT AI & Code Academy  
**Document:** Product requirements | Pilot 1.0 | 1 January 2027 | Proposed

---

## 01. Pilot Brief

CIT needs to prepare local ads from another network at any hour. Test one Android phone connected by USB to a Windows mini PC at the target location.

**Control path:** Remote Windows PC -> RustDesk over the internet -> on-site Windows 11 mini PC -> `scrcpy` over USB -> dedicated Android phone running Meta apps on its real local connection and location. The mini PC sends health signals to an independent monitor outside the site.

**What the pilot must prove:** A CIT operator can reconnect from a separate network, use the assigned phone with its display dark, and check a local ad draft without anyone touching the station. The pilot also tests whether a desktop workflow would achieve the same result.

| Decision | Evidence required |
|---|---|
| **Use desktop** | A desktop draft meets the required campaign objective, audience area, and placement. Record the settings and avoid installing a station for that workflow. |
| **Approve one site** | A required mobile feature adds demonstrable value. The remote draft matches the on-site result, and all unattended access tests pass on this device. |
| **Hold deployment** | An account check is unresolved, a required action needs local assistance, or a security or reliability test fails. Keep a record of the blocker. |

**Ownership:** Marketing defines the local audience and required Meta actions. IT owns installation, security, monitoring, and recovery. The site custodian provides physical access for setup and exceptions. The CIT product owner reviews the evidence before any rollout.

**24/7 requirement:** Android can stay awake with the display dark. If a lock or restart requires someone at the phone to unlock it, the station fails the strict 24/7 requirement.

**Pilot scope:** One site, one dedicated Android phone, one Windows 11 host, and one remote operator at a time.

---

## 02. Meta Workflows (M1–M4)

Compare matching drafts on desktop, directly on Android, and through remote control using an authorized CIT account, an eligible existing Reel, a local inquiry goal, and an adult audience.

- **M1 Instagram Boost:** Open the same eligible Reel in the app and on Instagram.com. Inspect Local current-location center, radius, minimum radius, and manual location availability.
- **M2 Ads Manager:** Compare desktop and mobile ad set location controls (city, address, pin, radius, expansion settings, placement, goal, destination).
- **M3 Business Suite / Facebook:** Inspect local promotion in Business Suite (`M3a`) and the Page (`M3b`) separately. Identify whether center follows the Page, manual choice, or phone.
- **M4 Account checks:** Pause on any location, identity, or account challenge and route to the real account owner through Meta's official process. Record only check type and outcome.

**Pilot spending limit: KRW 0.** Stop at preview. Do not publish, schedule, change billing, or edit a live campaign. Remove only pilot drafts and confirm zero ads or charges.

---

## 03. Station Baseline & Commissioning

- **On-site host:** Windows 11 mini PC (8 GB RAM / 128 GB storage baseline), prefer Ethernet, disable sleep on AC power, test automatic power recovery, test headless operation if running without a monitor, consider UPS.
- **Dedicated phone:** Supported Android build, reliable USB data cable, sufficient charging under load, real site connection.
- **Commissioning sequence:**
  1. Secure Windows & RustDesk service (unique permanent password + 2FA, named Windows login, tested from another network).
  2. Install `scrcpy`, enable USB debugging, approve only this host while unlocked, bind launcher to approved device serial, keep wireless debugging off.
  3. Start mirror (`scrcpy --turn-screen-off --stay-awake --no-audio`), keep running when operator disconnects.
  4. Confirm dark panel, live updates, Korean input, and correct area; lock Windows, disconnect RustDesk, reconnect, and re-inspect draft.

---

## 04. Control, Recovery, and Security (R1–R9)

| ID | Requirement | Acceptance condition |
|---|---|---|
| **R1** | Remote access | Reach Windows sign-in screen from a different network, including after Windows restart. Failed 2FA denies access. |
| **R2** | Correct device | Show site alias, phone alias, and last check time before each session. Block control if paired USB device is absent, unauthorized, or different. Do not auto-switch. |
| **R3** | Usable phone | Fresh view, taps, swipes, typing, Back, Home. Confirm Korean draft can be entered and cleared. Local observer verifies dark display in initial trial. |
| **R4** | Session lifecycle | Run monitoring at system startup. Start one `scrcpy` window only in the authorized interactive user session at sign-in. Allow remote Windows login after reboot. Never store login credentials in a task. |
| **R5** | Retry and stop | After unexpected exit (including codes 1 or 2), check paired phone every 15s for 2 minutes, then every 60s. Relaunch only when authorized. Stop on clean exit, maintenance, revoked trust, or device mismatch. |
| **R6** | Locked states | When a secure prompt blocks control, mark session as `Needs attention`. Authorized owner handles normal authentication. Never record, script, or replay unlock codes. |
| **R7** | Safe failure | Reconnection restores mirror only. Never replay taps, duplicate ad actions, or resume submission. |
| **R8** | Restricted access | Least-privilege Windows role and Meta permissions. Keep ADB off public networks. Disable unneeded clipboard and file transfers. Test revocation and reject a second controller. |
| **R9** | Manual shutdown | IT can pause retries, close mirror, and disable remote access. Record operator alias, reason, and time. Resuming requires explicit action and fresh device check. |

---

## 05. Monitoring, States, and Alerting

- Independent off-site monitor expects an authenticated outbound heartbeat every 60 seconds, even before Windows sign-in. Maintain last successful human live check separately.
- **States:** `Offline` (2 missed 60s reports), `Needs attention` (wrong device, lost USB trust, or operator-reported Android lock / black screen / Meta challenge), `Recovering` (USB unavailable, RustDesk stopped, user signed out, mirror missing, or power insufficient — alert after 2 consecutive bad checks), `Healthy` (all flags OK + no blocker), `Maintenance` (explicit IT suspension; keeps reporting, suppresses retries).
- **Alerts:** Outbound-only Telegram to CIT private IT channel (1 alert per incident; escalate to duty owner after 10 minutes unacknowledged; 1 recovery notice after 2 healthy reports **and** a successful live check).
- **Data retention & privacy:** Log only `station_alias`, `utc_time`, `state`, `component_flags`, `retries`, `error_category`, `action_code`, `operator_alias`. 30-day retention. Exclude screenshots, ad content, coordinates, PII, typed input, auth codes, and tokens.

---

## 06. Validation (T1–T6 & 72-Hour Trial)

- **T1 Security:** Incorrect 2FA, unapproved phone, two controllers, revoked user -> all denied/blocked, no live data leaked.
- **T2 Session:** Clean close persists; forced exit / USB unplug returns single mirror within 2 minutes of restored USB; zero action replay.
- **T3 Network:** 3-minute host internet outage & separate monitor-client stop -> off-site alert by minute 3; resume control within 5 minutes of restoration + 1 recovery notice.
- **T4 Host:** Remote Windows restart & controlled power cycle -> regain control within 10 minutes; confirm USB & charging.
- **T5 Android:** Secure phone lock & full Android restart separately -> remote owner regains control within 10 minutes for both without weakening lock. Any required local touch fails strict 24/7.
- **T6 Ads:** M1–M4 local vs remote draft after disconnect/reconnect -> match, Korean works, dark panel, KRW 0 spend.
- **72-Hour Trial:** ≥ 4,299 of 4,320 deduplicated 1-minute healthy intervals (≥ 99.5%); 12/12 six-hour remote live checks within 60 seconds (including a 6-hour Windows-locked interval); dark panel verified at start/finish with zero unplanned local interventions and KRW 0 spend.

---

## 07. Release, Handoff, and Rollback

- **Milestones:** 1 Compare (Marketing) -> 2 Implement (IT) -> 3 Validate (IT + Marketing) -> 4 Operate (CIT owner).
- **Release rule:** Approve one site only if mobile adds value, R1–R9 & T1–T6 pass, all 72-hour targets pass, and no account issue remains open.
- **Rollback:** Stop launcher and monitor, revoke RustDesk access and USB debugging trust, remove stored device credentials, sign out of Meta, restore recorded host settings, confirm remote access closed and live campaigns unchanged.
