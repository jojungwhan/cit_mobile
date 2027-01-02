"""Auth cookies + R8 exclusive single-controller lease manager."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from fastapi import HTTPException, Request, status

from app.config import WebConsoleSettings

COOKIE_NAME = "cit_webconsole_session"


def resolve_operator(token: str | None, settings: WebConsoleSettings) -> str | None:
    if not token:
        return None
    for alias, expected in settings.operator_tokens.items():
        if hmac.compare_digest(token, expected):
            return alias
    return None


def sign_cookie(alias: str, settings: WebConsoleSettings) -> str:
    mac = hmac.new(
        settings.ui_session_secret.encode("utf-8"),
        alias.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{alias}:{mac}"


def verify_cookie(value: str | None, settings: WebConsoleSettings) -> str | None:
    if not value or ":" not in value:
        return None
    alias, _sig = value.split(":", 1)
    if alias not in settings.operator_tokens:
        return None
    if hmac.compare_digest(value, sign_cookie(alias, settings)):
        return alias
    return None


def require_operator(request: Request) -> str:
    settings: WebConsoleSettings = request.app.state.settings
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("X-Operator-Token")
    alias = resolve_operator(token, settings)
    if alias:
        return alias
    cookie_alias = verify_cookie(request.cookies.get(COOKIE_NAME), settings)
    if cookie_alias:
        return cookie_alias
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


@dataclass
class ActiveLease:
    session_id: str
    operator_alias: str
    acquired_at: float
    expires_at: float


class SingleControllerLease:
    """Enforces PRD R8 / T1: strictly one active remote controller at a time."""

    def __init__(self, ttl_seconds: int = 45) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._lease: ActiveLease | None = None

    def _prune_expired(self, now: float) -> None:
        if self._lease is not None and now >= self._lease.expires_at:
            self._lease = None

    def snapshot(self, now: float | None = None) -> dict | None:
        t = time.monotonic() if now is None else now
        with self._lock:
            self._prune_expired(t)
            if self._lease is None:
                return None
            return {
                "operator_alias": self._lease.operator_alias,
                "remaining_sec": max(0, int(self._lease.expires_at - t)),
            }

    def acquire(self, operator_alias: str, existing_session_id: str | None = None, now: float | None = None) -> ActiveLease:
        t = time.monotonic() if now is None else now
        with self._lock:
            self._prune_expired(t)
            if self._lease is not None:
                if existing_session_id and hmac.compare_digest(self._lease.session_id, existing_session_id):
                    self._lease.expires_at = t + self.ttl_seconds
                    return self._lease
                raise PermissionError(
                    f"Station already controlled by '{self._lease.operator_alias}' "
                    f"({max(1, int(self._lease.expires_at - t))}s remaining). "
                    "Only one active controller is allowed (PRD R8)."
                )
            lease = ActiveLease(
                session_id=secrets.token_urlsafe(24),
                operator_alias=operator_alias,
                acquired_at=t,
                expires_at=t + self.ttl_seconds,
            )
            self._lease = lease
            return lease

    def verify_and_touch(self, session_id: str | None, now: float | None = None) -> ActiveLease:
        t = time.monotonic() if now is None else now
        with self._lock:
            self._prune_expired(t)
            if self._lease is None or not session_id or not hmac.compare_digest(self._lease.session_id, session_id):
                raise PermissionError("Active control lease required. Click 'Take Control' first.")
            self._lease.expires_at = t + self.ttl_seconds
            return self._lease

    def release(self, session_id: str | None, force: bool = False) -> bool:
        with self._lock:
            if self._lease is None:
                return False
            if force or (session_id and hmac.compare_digest(self._lease.session_id, session_id)):
                self._lease = None
                return True
            return False
