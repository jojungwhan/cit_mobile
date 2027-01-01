"""Constant-time Bearer & signed UI cookie authentication helpers."""

from __future__ import annotations

import hashlib
import hmac
from fastapi import HTTPException, Request, status

from app.config import Settings

UI_COOKIE_NAME = "cit_monitor_session"


def _extract_bearer(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def verify_station_token(request: Request, station_alias: str, settings: Settings) -> None:
    """Require valid Bearer token bound to the specific station_alias."""
    provided = _extract_bearer(request)
    expected = settings.station_tokens.get(station_alias)
    if not provided or not expected or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or unauthorized station token",
        )


def resolve_operator_from_token(token: str | None, settings: Settings) -> str | None:
    if not token:
        return None
    for alias, expected in settings.operator_tokens.items():
        if hmac.compare_digest(token, expected):
            return alias
    return None


def sign_ui_cookie(operator_alias: str, settings: Settings) -> str:
    mac = hmac.new(
        settings.ui_session_secret.encode("utf-8"),
        operator_alias.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{operator_alias}:{mac}"


def verify_ui_cookie(cookie_value: str | None, settings: Settings) -> str | None:
    if not cookie_value or ":" not in cookie_value:
        return None
    alias, sig = cookie_value.split(":", 1)
    if alias not in settings.operator_tokens:
        return None
    expected = sign_ui_cookie(alias, settings)
    if hmac.compare_digest(cookie_value, expected):
        return alias
    return None


def require_operator(request: Request) -> str:
    """Authenticate an operator via Bearer token, X-Operator-Token, or signed UI cookie."""
    settings: Settings = request.app.state.settings
    token = _extract_bearer(request) or request.headers.get("X-Operator-Token")
    alias = resolve_operator_from_token(token, settings)
    if alias is not None:
        return alias
    cookie_alias = verify_ui_cookie(request.cookies.get(UI_COOKIE_NAME), settings)
    if cookie_alias is not None:
        return cookie_alias
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Operator authentication required",
    )
