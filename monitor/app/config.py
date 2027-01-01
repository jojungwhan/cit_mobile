"""Configuration loader for the off-site monitor service."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv_if_present(dotenv_path: Path) -> None:
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _parse_token_map(raw: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item or ":" not in item:
            continue
        alias, token = item.split(":", 1)
        alias = alias.strip()
        token = token.strip()
        if alias and token:
            mapping[alias] = token
    return mapping


@dataclass(frozen=True)
class Settings:
    database_path: str
    station_tokens: dict[str, str]
    operator_tokens: dict[str, str]
    telegram_bot_token: str
    telegram_chat_id: str
    duty_owner_mention: str
    offline_threshold_seconds: int
    escalation_seconds: int
    retention_days: int
    evaluator_interval_seconds: int
    ui_session_secret: str
    ui_cookie_secure: bool

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> "Settings":
        if dotenv_path is not None:
            _load_dotenv_if_present(dotenv_path)
        else:
            _load_dotenv_if_present(Path(".env"))

        return cls(
            database_path=os.environ.get("DATABASE_PATH", "./data/monitor.db"),
            station_tokens=_parse_token_map(os.environ.get("STATION_TOKENS", "")),
            operator_tokens=_parse_token_map(os.environ.get("OPERATOR_TOKENS", "")),
            telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
            duty_owner_mention=os.environ.get("DUTY_OWNER_MENTION", "@duty_owner").strip(),
            offline_threshold_seconds=int(os.environ.get("OFFLINE_THRESHOLD_SECONDS", "125")),
            escalation_seconds=int(os.environ.get("ESCALATION_SECONDS", "600")),
            retention_days=int(os.environ.get("RETENTION_DAYS", "30")),
            evaluator_interval_seconds=int(os.environ.get("EVALUATOR_INTERVAL_SECONDS", "15")),
            ui_session_secret=os.environ.get("UI_SESSION_SECRET", "dev-insecure-change-me"),
            ui_cookie_secure=os.environ.get("UI_COOKIE_SECURE", "true").lower() in ("1", "true", "yes"),
        )
