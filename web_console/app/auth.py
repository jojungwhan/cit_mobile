"""Expiring signed auth cookies, IP brute-force rate limiter, and R8 single-controller lease."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from fastapi import HTTPException, Request, status

from app.config import WebConsoleSettings

COOKIE_NAME = "cit_webconsole_session"
_ALIAS_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def client_ip_of(request: Request, settings: WebConsoleSettings) -> str:
    if settings.trust_proxy_headers:
        cf_ip = request.headers.get("CF-Connecting-IP")
        if cf_ip and cf_ip.strip():
            return cf_ip.strip()
        xff = request.headers.get("X-Forwarded-For")
        if xff and xff.strip():
            return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class LoginRateLimiter:
    """Sliding-window per-IP login failure limiter (protects public-facing /login)."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 600) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}

    def _prune(self, dq: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def is_blocked(self, ip: str, now: float | None = None) -> tuple[bool, int]:
        t = time.monotonic() if now is None else now
        with self._lock:
            dq = self._failures.get(ip)
            if not dq:
                return (False, 0)
            self._prune(dq, t)
            if len(dq) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (t - dq[0])))
                return (True, retry_after)
            return (False, 0)

    def record_failure(self, ip: str, now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        with self._lock:
            dq = self._failures.setdefault(ip, deque())
            self._prune(dq, t)
            dq.append(t)

    def reset(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)


def resolve_operator(token: str | None, settings: WebConsoleSettings) -> str | None:
    if not token:
        return None
    for alias, expected in settings.operator_tokens.items():
        if hmac.compare_digest(token, expected):
            return alias
    return None


def sign_cookie(alias: str, settings: WebConsoleSettings, now: float | None = None) -> str:
    exp = int((time.time() if now is None else now) + settings.session_max_age_seconds)
    payload = f"{alias}:{exp}"
    mac = hmac.new(
        settings.ui_session_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}:{mac}"


def verify_cookie(value: str | None, settings: WebConsoleSettings, now: float | None = None) -> str | None:
    if not value:
        return None
    parts = value.split(":")
    if len(parts) != 3:
        return None
    alias, exp_str, sig = parts
    if alias not in settings.operator_tokens or not exp_str.isdigit():
        return None
    exp = int(exp_str)
    current = time.time() if now is None else now
    if current > exp:
        return None
    payload = f"{alias}:{exp}"
    expected_mac = hmac.new(
        settings.ui_session_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if hmac.compare_digest(sig, expected_mac):
        return alias
    return None


def require_operator(request: Request) -> str:
    settings: WebConsoleSettings = request.app.state.settings
    cookie_alias = verify_cookie(request.cookies.get(COOKIE_NAME), settings)
    if cookie_alias:
        return cookie_alias
    # Dedicated server-to-server bridge token (for CIT Video Studio backend over private Tailscale).
    # Keeps public /login TOTP intact when REQUIRE_TOTP=true while letting Studio proxy API calls safely.
    if settings.bridge_service_token:
        bridge_hdr = request.headers.get("X-CIT-Bridge-Token", "").strip()
        if bridge_hdr and hmac.compare_digest(bridge_hdr, settings.bridge_service_token):
            req_alias = request.headers.get("X-Operator-Alias", "").strip()
            return req_alias if _ALIAS_RE.match(req_alias) else "cit-studio"
    # When REQUIRE_TOTP=true, API calls must use an interactive 2FA-authenticated session cookie
    # (preventing static bearer token bypass of 2FA on public-facing endpoints).
    if not settings.require_totp:
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("X-Operator-Token")
        alias = resolve_operator(token, settings)
        if alias:
            return alias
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
