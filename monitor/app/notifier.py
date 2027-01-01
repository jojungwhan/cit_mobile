"""Outbound-only Telegram alert notifier (PRD Section 05)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

logger = logging.getLogger("cit.monitor.notifier")


@dataclass(frozen=True)
class AlertRecord:
    station_alias: str
    kind: str  # incident | escalation | recovery
    message: str
    delivered: bool


class Notifier(Protocol):
    def send(self, station_alias: str, kind: str, message: str) -> AlertRecord: ...


class TelegramOutboundNotifier:
    """Strictly outbound Telegram sendMessage notifier (no webhooks, no getUpdates)."""

    def __init__(self, bot_token: str, chat_id: str, timeout_sec: float = 10.0) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.timeout_sec = timeout_sec
        self.sent_history: list[AlertRecord] = []

    def send(self, station_alias: str, kind: str, message: str) -> AlertRecord:
        if not self.bot_token or not self.chat_id:
            logger.info("[DRY-RUN TELEGRAM] (%s/%s) %s", station_alias, kind, message)
            record = AlertRecord(
                station_alias=station_alias,
                kind=kind,
                message=message,
                delivered=False,
            )
            self.sent_history.append(record)
            return record

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": message,
            "disable_web_page_preview": True,
        }
        delivered = False
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                delivered = True
        except Exception as exc:  # pragma: no cover - network failure path
            logger.error("Telegram outbound delivery failed for %s: %s", station_alias, exc)

        record = AlertRecord(
            station_alias=station_alias,
            kind=kind,
            message=message,
            delivered=delivered,
        )
        self.sent_history.append(record)
        return record


def format_alert_message(
    station_alias: str,
    issue_title: str,
    trigger_detail: str,
    guidance: str,
) -> str:
    """Matches PRD Section 05 example alert layout."""
    return (
        f"{station_alias}  |  {issue_title}  |  {trigger_detail}  |  "
        f"{guidance} Telegram alerts are outbound only."
    )
