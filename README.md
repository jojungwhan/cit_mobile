# CIT Remote Android Station — Milestone 2 (Pilot 1.0)

Versioned IT implementation for the **CIT AI & Code Academy — Remote Android Station for Meta Ads (Pilot 1.0)** pilot.

> **Security Policy:** Never commit credentials, bearer tokens, Telegram bot tokens, device serial numbers, operator passwords, TOTP secrets, screenshots, or ad account identifiers to this repository.

## Repository Structure

| Path | Purpose |
|---|---|
| `config/` | Non-secret templates (`station.example.json`, `rustdesk-hardening.example.toml`). |
| `host/` | Windows 11 mini PC PowerShell modules, Session 0 startup monitor, Session 1 preflight & `scrcpy` supervisor, IT local CLI (`cit-station.ps1`), installer & rollback scripts, and Pester tests. |
| `monitor/` | Independent off-site Python (`FastAPI` + `SQLite`) monitoring service, 5-state machine, outbound-only Telegram notifier, 72-hour 4,320-minute interval ledger, protected `/ui` dashboard, Dockerfile, and pytest suite. |
| `cli/` | Operator/IT CLI (`citctl.py`) for monitor status/acks/live-checks/72h export, plus DPI-aware Windows remote control helper (`remote_control.ps1`) for driving an authenticated RustDesk session. |
| `web_console/` | Private Tailscale-only Live Phone Remote-Control Webpage (`FastAPI` + HTML5 Canvas/WebSocket + direct USB ADB, strict single-controller R8 lease, desktop mouse & mobile touch). |
| `docs/` | Pilot 1.0 PRD, versioned installation checklist, Section 07 rollback runbook, T1–T6 + 72-hour test protocol, and Milestone 1 / Section 08 templates. |

## Quickstart

### 1. Off-Site Monitor + Self-Hosted RustDesk Relay (VPS / Docker)
```bash
cd monitor
cp .env.example .env   # Fill in Telegram bot token, chat ID, tokens, and RUSTDESK_RELAY_HOST
# Start monitor only:
docker compose up -d --build
# Or start monitor + private key-locked RustDesk Server (hbbs/hbbr, recommended for 24/7):
docker compose --profile rustdesk up -d --build
cat ./rustdesk-data/id_ed25519.pub   # Configure ID/Relay Server + Key on host & operator RustDesk clients
```
Or run directly with Python 3.11+:
```powershell
cd monitor
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

### 2. Operator / IT CLI (`cli/citctl.py`)
```powershell
$env:CIT_MONITOR_URL = "https://monitor.example.com"
$env:CIT_OPERATOR_TOKEN = "<operator-token>"
python cli/citctl.py status CIT-01
python cli/citctl.py ack CIT-01 --operator it-lead
python cli/citctl.py live-check CIT-01 --operator op-a --seconds 24 --locked-prior
python cli/citctl.py trial-report CIT-01 --format markdown
```

### 3. On-Site Windows 11 Host (`host/`)
Follow [docs/install-checklist.md](docs/install-checklist.md) completely before provisioning:
```powershell
# Run from an elevated Administrator PowerShell on the on-site Windows 11 mini PC
.\host\install-tasks.ps1 -ConfigSource .\config\station.local.json -HeartbeatToken "<station-token>"
```
Local IT operations:
```powershell
.\host\cit-station.ps1 status
.\host\cit-station.ps1 pause -Operator it-lead -Reason "Scheduled maintenance" -DisableRemote
.\host\cit-station.ps1 resume -Operator it-lead
```

### 4. Automated Verification
- Off-site monitor tests: `cd monitor; pytest -v`
- Windows host tests: `Invoke-Pester .\host\tests`
- Secret hygiene check: ensure `git status` contains no `.env`, `station.json`, `*.dpapi`, or `adbkey*` files.

## Key Runbooks & Templates
- [Pilot 1.0 PRD Reference](docs/prd-pilot-1.0.md)
- [Versioned Installation Checklist](docs/install-checklist.md)
- [Rollback Runbook (Section 07)](docs/rollback-runbook.md)
- [Failure Tests T1–T6 & 72-Hour Trial Protocol](docs/test-protocol-t1-t6.md)
- [Meta Workflow Comparison Worksheet (M1–M4)](docs/templates/meta-comparison-m1-m4.md)
- [Pilot Decision Record Template (Section 08)](docs/templates/pilot-decision-record.md)
