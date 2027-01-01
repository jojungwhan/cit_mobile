# Versioned Installation & Commissioning Checklist (Pilot 1.0)

**Checklist Version:** `1.0.0`  
**Owner:** IT (with Site Custodian for physical placement)  
**Target Scope:** 1 site, 1 Windows 11 mini PC, 1 dedicated Android handset, 1 off-site monitor instance.

> **Rollback Baseline Rule:** Before changing host or phone settings, record all baseline values in Section 1 below so `docs/rollback-runbook.md` can restore the machine cleanly.

---

## 1. Pre-Installation Baseline & Inventory Record

Record aliases and versions only (no credentials, no personal details):

| Field | Value |
|---|---|
| Site alias (e.g. `CIT-01`) | `___` |
| Phone alias (e.g. `CIT-01-PHONE-A`) | `___` |
| Mini PC model & Windows 11 build (`winver`) | `___` |
| Android phone model, OEM skin & OS build | `___` |
| Pinned RustDesk version | `___` |
| Pinned `scrcpy` & bundled `adb` version | `___` |
| Prior Windows sleep / power plan settings | `___` |
| Prior Windows user accounts present | `___` |
| Prior Android Developer Options / Lock / Location settings | `___` |
| Commissioning IT operator alias & UTC date | `___` |

---

## 2. Physical Site & Host Hardware Prep

- [ ] Place mini PC and Android phone in a physically restricted area with ventilation and cable strain relief.
- [ ] Connect mini PC via **Ethernet** (preferred over Wi-Fi).
- [ ] Connect mini PC and site router to a **UPS** (recommended).
- [ ] In BIOS/UEFI, enable **Restore on AC Power Loss = Power On** (where supported) and test a controlled power cycle during T4.
- [ ] In Windows Power Settings, disable sleep/hibernate on AC power (`powercfg /change standby-timeout-ac 0`, `powercfg /change hibernate-timeout-ac 0`).
- [ ] **Headless display check:** Disconnect the physical monitor and verify RustDesk still captures the Windows login screen and desktop cleanly. If GPU rendering freezes headless, install an **HDMI/DisplayPort EDID dummy plug** and re-verify.

---

## 3. Windows 11 Account & Security Hardening (R1, R4, R8)

- [ ] Create a dedicated local **IT Administrator** account (used only for setup, patching, and R9/rollback).
- [ ] Create a dedicated local security group: `CIT-Station-Operators`.
- [ ] Create a named **Standard User** (non-admin) Windows login for each authorized remote operator and add them to `CIT-Station-Operators`.
- [ ] Verify Windows Firewall is enabled on all profiles.
- [ ] Confirm automatic screen lock / sign-in requirement on wake or idle does not break RustDesk sign-in screen reachability.

---

## 4. RustDesk OSS Installation & Hardening (R1, R8, T1)

- [ ] Install the pinned RustDesk version on both the on-site Windows 11 mini PC and the remote operator Windows PC.
- [ ] On the mini PC, open RustDesk -> **Settings -> General -> Install Service** so `RustDesk` runs before Windows sign-in.
- [ ] Set a strong, unique **Permanent Password** (store in CIT's secret manager — never in Git).
- [ ] Enable **Two-Factor Authentication (TOTP)** under **Settings -> Security** and enroll IT/authorized authenticator (store recovery seed only in CIT's secret manager).
- [ ] Disable **Trusted Devices** (`enable-trusted-devices = 'N'`) so 2FA is verified on every session.
- [ ] Disable unneeded capabilities under **Settings -> Security -> Permissions**:
  - [ ] Uncheck **Enable clipboard** (`enable-clipboard = 'N'`)
  - [ ] Uncheck **Enable file transfer** (`enable-file-transfer = 'N'`)
  - [ ] Uncheck **Enable audio** (`enable-audio = 'N'`)
  - [ ] Uncheck **Enable TCP tunneling** (`enable-tunnel = 'N'`)
- [ ] **Verify Service Profile Config:** Stop `RustDesk` service (`Stop-Service RustDesk`), inspect `C:\Windows\ServiceProfiles\LocalService\AppData\Roaming\RustDesk\config\RustDesk2.toml` against `config/rustdesk-hardening.example.toml`, confirm 2FA + permission keys are present in the **service** config (not only the interactive user's `%APPDATA%`), then run `Start-Service RustDesk`.
- [ ] **Single-Controller Enforcement (R8 / T1):**
  - [ ] Check whether the pinned RustDesk build supports `allow-only-one-remote-session = 'Y'`; enable if available.
  - [ ] Recommended: Enable **IP Whitelisting** (`Settings -> Security -> Use IP Whitelisting`) limited to authorized operator static/VPN IPs (or self-hosted `hbbs`/`hbbr` behind CIT's VPN).
  - [ ] Leave `rustdesk_guard_enabled = true` in `station.json` as an active host-side defense that stops `scrcpy` and locks Windows if `> 1` incoming controller session is detected.
- [ ] **Test from a separate network (R1):** Connect via RustDesk from an off-site PC, confirm wrong 2FA is denied, authenticate with valid 2FA, sign into the named Windows operator account, reboot Windows remotely, and confirm you reach the Windows sign-in screen again.

---

## 5. Pinned `scrcpy` + Shared `ANDROID_USER_HOME` Setup (R2, R4, R8)

- [ ] Install `scrcpy` using winget:
  ```powershell
  winget install --exact Genymobile.scrcpy
  ```
- [ ] Copy the installed `scrcpy` folder (including its exact bundled `adb.exe` and DLLs) into a machine-wide read-only directory `C:\Program Files\CITStation\scrcpy\` so BOTH Session 0 (`SYSTEM`) and Session 1 (operator) execute the exact same pinned binary without user-profile path conflicts.
- [ ] Verify no second conflicting `adb.exe` is in system `PATH`.
- [ ] Create `C:\ProgramData\CITStation\adb` and set machine environment variable `ANDROID_USER_HOME=C:\ProgramData\CITStation\adb` (automated by `host/install-tasks.ps1`).
- [ ] Ensure no old `adbkey` exists in `%USERPROFILE%\.android` or `C:\Windows\System32\config\systemprofile\.android`.

---

## 6. Dedicated Android Phone Pairing (R2, R3, R6, R8)

- [ ] Confirm Android OS is up to date and security lock (PIN/password) remains enabled — **never disable or weaken the device lock**.
- [ ] Connect the phone to a rear motherboard USB port on the mini PC using a verified high-quality USB data + power cable.
- [ ] Confirm phone charges reliably under screen-off mirroring load.
- [ ] Enable **Developer Options -> USB debugging**.
- [ ] Confirm **Wireless debugging** is **OFF** and stays OFF.
- [ ] On the mini PC (with `ANDROID_USER_HOME=C:\ProgramData\CITStation\adb` set), run:
  ```powershell
  & "C:\Program Files\CITStation\scrcpy\adb.exe" kill-server
  & "C:\Program Files\CITStation\scrcpy\adb.exe" devices -l
  ```
- [ ] Unlock the phone, verify the RSA fingerprint, check **Always allow from this computer**, and tap **Allow**.
- [ ] Record the exact `serial` and `model` from `adb devices -l` into your local `station.local.json` (never commit this file).
- [ ] Confirm the phone uses the real site connection and shows the expected real location inside the target Meta app.
- [ ] **Early T5 Hardware Gate (Recommended before full rollout):** Test a lock screen and full Android reboot now with a local observer present to confirm whether the handset's OEM `FLAG_SECURE` / Direct Boot (BFU) behavior satisfies strict 24/7 or requires holding deployment.

---

## 7. Off-Site Independent Monitor Deployment (Section 05)

- [ ] Provision a small off-site VPS/VM (outside the station's site network and power domain) with Docker and TLS reverse proxy (Caddy/Nginx + HTTPS certificate).
- [ ] Create a dedicated Telegram Bot via BotFather and add it to CIT's private IT alert channel. **Do not configure any webhook or polling** (outbound `sendMessage` only).
- [ ] Copy `monitor/.env.example` to `monitor/.env`, generate high-entropy random tokens for `STATION_TOKENS` (per station) and `OPERATOR_TOKENS`, set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DUTY_OWNER_MENTION`, and set `RUSTDESK_RELAY_HOST` to your VPS public domain or static IP.
- [ ] **Self-Hosted RustDesk Relay (Recommended for 24/7 pilot — avoids RustDesk public server login walls):**
  - [ ] Open VPS firewall ports: `21115/tcp`, `21116/tcp`, `21116/udp`, `21117/tcp` (plus `443/tcp` for HTTPS monitor).
  - [ ] Launch both the monitor and key-locked (`-k _`) RustDesk `hbbs`/`hbbr` containers together:
    ```bash
    cd monitor
    docker compose --profile rustdesk up -d --build
    ```
  - [ ] Read your private relay public key (`cat ./rustdesk-data/id_ed25519.pub`) — never commit `./rustdesk-data/`.
  - [ ] On **both** the on-site Windows 11 mini PC (in `LocalService` RustDesk config / Settings -> Network -> ID/Relay server) **and** every remote operator PC, enter:
    - **ID Server:** `<RUSTDESK_RELAY_HOST>`
    - **Relay Server:** `<RUSTDESK_RELAY_HOST>`
    - **Key:** `<contents of id_ed25519.pub>`
- [ ] Verify `GET https://<monitor>/healthz` returns `{"status":"ok"}`.
- [ ] Verify `/ui` requires authentication and `cli/citctl.py status CIT-01` connects cleanly.

---

## 8. Host Agent, Launcher & Task Provisioning (R2, R4, R5, R9)

- [ ] Copy `config/station.example.json` to a local untracked file (e.g., `C:\Temp\station.local.json`) and populate `site_alias`, `phone_alias`, `paired_serial`, `expected_model`, `monitor_base_url`, and binary paths.
- [ ] Run the installer from an **elevated Administrator PowerShell**:
  ```powershell
  .\host\install-tasks.ps1 -ConfigSource C:\Temp\station.local.json -HeartbeatToken "<station-bearer-token>"
  ```
- [ ] Delete `C:\Temp\station.local.json` once copied into `C:\ProgramData\CITStation\config\station.json`.
- [ ] Confirm `install-tasks.ps1` completed:
  - [ ] NTFS ACLs locked on `C:\ProgramData\CITStation\secrets` and `C:\ProgramData\CITStation\adb`
  - [ ] Local Windows Firewall rule blocking external TCP `5037` (ADB localhost-only)
  - [ ] Scheduled Task `CIT-Station-Monitor` registered at Startup as `SYSTEM` (no stored user password)
  - [ ] Scheduled Task `CIT-Station-Launcher` registered at Logon for `CIT-Station-Operators` (no stored password)
- [ ] Verify `CIT-Station-Monitor` sends healthy heartbeats to the off-site monitor **before** any interactive user signs in.

---

## 9. Live Mirror & Korean Input Confirmation (Commissioning 03–04, R3)

- [ ] Sign into the authorized named Windows operator account over RustDesk from another network.
- [ ] Confirm `station-launcher.ps1` displays the **Preflight Banner** (site alias, phone alias, last check UTC/KST, battery/power) and launches exactly **one** `scrcpy` window.
- [ ] Confirm with a local observer that the physical phone display is **dark** while live video updates remotely.
- [ ] Test taps, swipes, Back, Home, and **Korean text entry** (enter and clear a test draft in Meta without publishing):
  - [ ] If default `--keyboard=sdk` splits Hangul jamo on this handset, set `"scrcpy_keyboard_mode": "uhid"` in `C:\ProgramData\CITStation\config\station.json`, configure the physical Korean keyboard layout in Android Settings -> System -> Languages & input -> Physical keyboard, and re-test. (Because clipboard sync is disabled per R8, do not rely on clipboard paste.)
- [ ] Leave `scrcpy` running, lock Windows (`Win+L`), disconnect RustDesk, wait 60 seconds, reconnect from the remote network, unlock Windows, and confirm the phone view and draft are still intact without replaying any inputs.

---

## 10. Daily Operator Routine

1. Authenticate via RustDesk (permanent password + 2FA) and sign into your named Windows account.
2. Verify the Preflight Banner (`site_alias`, `phone_alias`, last check time, no open blockers).
3. Inspect or edit the authorized Meta draft (never exceed approved spend/scope; KRW 0 during pilot).
4. Close any sensitive view on the phone.
5. Record a live control check in `citctl` or `/ui` if closing an incident or running a scheduled check.
6. Leave `scrcpy` running, **lock Windows**, and disconnect RustDesk. Never leave the workstation unlocked.
