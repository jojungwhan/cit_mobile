"""Configuration loader for web_console (reads .env + station.json)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _parse_map(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item or ":" not in item:
            continue
        alias, val = item.split(":", 1)
        if alias.strip() and val.strip():
            out[alias.strip()] = val.strip()
    return out


@dataclass(frozen=True)
class StationManifest:
    site_alias: str
    phone_alias: str
    paired_serial: str
    expected_model: str
    adb_exe: str
    program_data_dir: str
    android_user_home: str
    min_battery_pct: int


@dataclass(frozen=True)
class WebConsoleSettings:
    station_config_path: str
    bind_host: str
    bind_port: int
    operator_tokens: dict[str, str]
    operator_totp_secrets: dict[str, str]
    require_totp: bool
    ui_session_secret: str
    ui_cookie_secure: bool
    session_max_age_seconds: int
    trust_proxy_headers: bool
    login_max_attempts: int
    login_window_seconds: int
    controller_lease_seconds: int
    stream_max_width: int
    stream_jpeg_quality: int
    stream_target_fps: float
    monitor_base_url: str
    monitor_operator_token: str
    bridge_service_token: str = ""

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> "WebConsoleSettings":
        _load_dotenv(dotenv_path or Path(".env"))
        return cls(
            station_config_path=os.environ.get(
                "STATION_CONFIG_PATH", r"C:\ProgramData\CITStation\config\station.json"
            ),
            bind_host=os.environ.get("BIND_HOST", "127.0.0.1").strip(),
            bind_port=int(os.environ.get("BIND_PORT", "8765")),
            operator_tokens=_parse_map(os.environ.get("OPERATOR_TOKENS", "")),
            operator_totp_secrets=_parse_map(os.environ.get("OPERATOR_TOTP_SECRETS", "")),
            require_totp=os.environ.get("REQUIRE_TOTP", "true").lower() in ("1", "true", "yes"),
            ui_session_secret=os.environ.get("UI_SESSION_SECRET", "dev-change-me"),
            ui_cookie_secure=os.environ.get("UI_COOKIE_SECURE", "true").lower() in ("1", "true", "yes"),
            session_max_age_seconds=int(os.environ.get("SESSION_MAX_AGE_SECONDS", "28800")),
            trust_proxy_headers=os.environ.get("TRUST_PROXY_HEADERS", "true").lower() in ("1", "true", "yes"),
            login_max_attempts=int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5")),
            login_window_seconds=int(os.environ.get("LOGIN_WINDOW_SECONDS", "600")),
            controller_lease_seconds=int(os.environ.get("CONTROLLER_LEASE_SECONDS", "45")),
            stream_max_width=int(os.environ.get("STREAM_MAX_WIDTH", "540")),
            stream_jpeg_quality=int(os.environ.get("STREAM_JPEG_QUALITY", "72")),
            stream_target_fps=float(os.environ.get("STREAM_TARGET_FPS", "8")),
            monitor_base_url=os.environ.get("MONITOR_BASE_URL", "").strip().rstrip("/"),
            monitor_operator_token=os.environ.get("MONITOR_OPERATOR_TOKEN", "").strip(),
            bridge_service_token=os.environ.get("BRIDGE_SERVICE_TOKEN", "").strip(),
        )


def load_station_manifest(path: str) -> StationManifest:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Station config not found: {path}")
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    serial = str(data.get("paired_serial", "")).strip()
    if not serial or serial == "REPLACE_WITH_EXACT_USB_SERIAL":
        raise ValueError("station.json paired_serial is missing or placeholder")
    return StationManifest(
        site_alias=str(data.get("site_alias", "CIT-01")),
        phone_alias=str(data.get("phone_alias", "CIT-PHONE")),
        paired_serial=serial,
        expected_model=str(data.get("expected_model", "") or ""),
        adb_exe=str(data.get("adb_exe", "adb")),
        program_data_dir=str(data.get("program_data_dir", r"C:\ProgramData\CITStation")),
        android_user_home=str(data.get("android_user_home", "")),
        min_battery_pct=int(data.get("min_battery_pct", 20)),
    )
