"""FastAPI application for the Public HTTPS (Cloudflare Tunnel) Live Phone Web Console."""

from __future__ import annotations

import asyncio
import html
import logging
from pathlib import Path
from typing import Literal, Optional

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from app.adb_bridge import ALLOWED_PACKAGES, SAFE_KEYEVENTS, AdbPhoneBridge
from app.auth import (
    COOKIE_NAME,
    LoginRateLimiter,
    SingleControllerLease,
    client_ip_of,
    require_operator,
    resolve_operator,
    sign_cookie,
    verify_cookie,
)
from app.config import StationManifest, WebConsoleSettings, load_station_manifest
from app.totp import TotpVerifier

logger = logging.getLogger("cit.web_console")
STATIC_DIR = Path(__file__).parent / "static"


class LeaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: Optional[str] = None


class TapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    nx: float = Field(..., ge=0.0, le=1.0)
    ny: float = Field(..., ge=0.0, le=1.0)


class SwipeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    nx1: float = Field(..., ge=0.0, le=1.0)
    ny1: float = Field(..., ge=0.0, le=1.0)
    nx2: float = Field(..., ge=0.0, le=1.0)
    ny2: float = Field(..., ge=0.0, le=1.0)
    duration_ms: int = Field(default=260, ge=50, le=2000)


class KeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    key: str


class TextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    text: str = Field(..., min_length=1, max_length=200)


class LaunchAppRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    app: Literal["instagram", "adsmanager", "business_suite", "facebook"]


class OpenUrlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    url: str = Field(..., min_length=12, max_length=512)


class MonitorLiveCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time_to_control_sec: float = Field(..., ge=0.0, le=3600.0)
    windows_locked_prior: bool = False
    notes_redacted: str = Field(default="", max_length=160)


class MonitorAttentionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal["android_lock", "black_screen", "meta_challenge", "other_blocker"]


def _login_html(require_totp: bool, error: str = "") -> str:
    err = f'<div class="err">{html.escape(error)}</div>' if error else ""
    totp_field = (
        '<label for="totp">6-Digit Authenticator Code (2FA)</label>'
        '<input id="totp" type="text" name="totp_code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" '
        'autocomplete="one-time-code" placeholder="123456" required />'
        if require_totp
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="robots" content="noindex,nofollow" />
  <title>CIT Station Remote Phone — Sign In</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0b1120; color: #e5e7eb; display: flex; min-height: 100vh; align-items: center; justify-content: center; margin: 0; padding: 16px; }}
    .card {{ background: #111827; border: 1px solid #1f2937; border-radius: 12px; padding: 24px; max-width: 400px; width: 100%; box-shadow: 0 20px 40px rgba(0,0,0,0.4); }}
    h1 {{ margin: 0 0 8px; font-size: 1.25rem; }}
    p {{ color: #9ca3af; font-size: 0.9rem; margin: 0 0 16px; }}
    label {{ display: block; font-size: 0.8rem; color: #9ca3af; margin-bottom: 4px; }}
    input {{ width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 8px; border: 1px solid #374151; background: #1f2937; color: #fff; font-size: 1rem; margin-bottom: 12px; }}
    button {{ width: 100%; padding: 10px 14px; border-radius: 8px; border: none; background: #2563eb; color: #fff; font-weight: 600; font-size: 1rem; cursor: pointer; }}
    button:hover {{ background: #1d4ed8; }}
    .err {{ background: #7f1d1d; color: #fecaca; padding: 10px; border-radius: 8px; margin-bottom: 12px; font-size: 0.88rem; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>CIT Remote Phone Console</h1>
    <p>Authorized CIT operator sign-in ({'Token + TOTP 2FA required' if require_totp else 'Token required'}).</p>
    {err}
    <form method="post" action="/login">
      <label for="tok">Operator Token</label>
      <input id="tok" type="password" name="token" placeholder="Operator token" required autofocus />
      {totp_field}
      <button type="submit">Sign In</button>
    </form>
  </div>
</body>
</html>"""


def create_app(
    settings: WebConsoleSettings | None = None,
    manifest: StationManifest | None = None,
    bridge: AdbPhoneBridge | None = None,
) -> FastAPI:
    cfg = settings or WebConsoleSettings.from_env()
    man = manifest or load_station_manifest(cfg.station_config_path)
    adb = bridge or AdbPhoneBridge(man)
    lease_mgr = SingleControllerLease(ttl_seconds=cfg.controller_lease_seconds)
    limiter = LoginRateLimiter(max_attempts=cfg.login_max_attempts, window_seconds=cfg.login_window_seconds)
    totp_verifier = TotpVerifier()

    app = FastAPI(title="CIT Remote Phone Web Console", version="1.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.manifest = man
    app.state.bridge = adb
    app.state.lease = lease_mgr
    app.state.limiter = limiter
    app.state.totp = totp_verifier

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; connect-src 'self' ws: wss:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        if cfg.ui_cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots_txt() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(error: str = "") -> HTMLResponse:
        return HTMLResponse(_login_html(cfg.require_totp, error))

    @app.post("/login")
    def login_submit(request: Request, token: str = Form(...), totp_code: str = Form(default="")):
        ip = client_ip_of(request, cfg)
        blocked, retry_after = limiter.is_blocked(ip)
        if blocked:
            return HTMLResponse(
                _login_html(cfg.require_totp, f"Too many failed attempts. Try again in {retry_after}s."),
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after)},
            )

        alias = resolve_operator(token.strip(), cfg)
        if alias is None:
            limiter.record_failure(ip)
            return RedirectResponse(url="/login?error=Invalid+credentials", status_code=status.HTTP_303_SEE_OTHER)

        if cfg.require_totp:
            secret = cfg.operator_totp_secrets.get(alias)
            if not totp_verifier.verify(alias, secret, totp_code):
                limiter.record_failure(ip)
                return RedirectResponse(url="/login?error=Invalid+credentials+or+2FA+code", status_code=status.HTTP_303_SEE_OTHER)

        limiter.reset(ip)
        resp = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        resp.set_cookie(
            key=COOKIE_NAME,
            value=sign_cookie(alias, cfg),
            max_age=cfg.session_max_age_seconds,
            httponly=True,
            samesite="strict",
            secure=cfg.ui_cookie_secure,
        )
        return resp

    @app.post("/logout")
    def logout_submit():
        resp = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        resp.delete_cookie(COOKIE_NAME)
        return resp

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        op = verify_cookie(request.cookies.get(COOKIE_NAME), cfg)
        if op is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(page)

    @app.get("/api/status")
    def api_status(op: str = Depends(require_operator)) -> dict:
        chk = adb.check_device(max_cache_sec=1.5)
        return {
            "operator_alias": op,
            "site_alias": man.site_alias,
            "phone_alias": man.phone_alias,
            "usb_device_state": chk.usb_device_state,
            "is_authorized": chk.is_authorized,
            "control_allowed": chk.control_allowed,
            "reason": chk.reason,
            "power_ok": chk.power_ok,
            "battery_level": chk.battery_level,
            "keyguard_locked": chk.keyguard_locked,
            "maintenance_enabled": chk.maintenance_enabled,
            "maintenance_by": chk.maintenance_by,
            "maintenance_reason": chk.maintenance_reason,
            "blocker_active": chk.blocker_active,
            "blocker_category": chk.blocker_category,
            "screen_width": chk.screen_width,
            "screen_height": chk.screen_height,
            "checked_utc": chk.checked_utc,
            "active_controller": lease_mgr.snapshot(),
            "monitor_configured": bool(cfg.monitor_base_url and cfg.monitor_operator_token),
        }

    @app.post("/api/lease/acquire")
    def lease_acquire(body: LeaseRequest, op: str = Depends(require_operator)) -> dict:
        chk = adb.check_device(max_cache_sec=0.0)
        if not chk.control_allowed:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=f"Control blocked ({chk.usb_device_state}): {chk.reason}",
            )
        try:
            lease = lease_mgr.acquire(op, existing_session_id=body.session_id)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return {
            "session_id": lease.session_id,
            "operator_alias": lease.operator_alias,
            "ttl_seconds": cfg.controller_lease_seconds,
        }

    @app.post("/api/lease/release")
    def lease_release(body: LeaseRequest, op: str = Depends(require_operator)) -> dict:
        released = lease_mgr.release(body.session_id, force=False)
        return {"released": released, "operator_alias": op}

    @app.get("/api/frame.jpg")
    def get_frame(session_id: str = Query(...), _op: str = Depends(require_operator)):
        try:
            lease_mgr.verify_and_touch(session_id)
            jpg = adb.capture_jpeg(max_width=cfg.stream_max_width, quality=cfg.stream_jpeg_quality)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.websocket("/ws/stream")
    async def ws_stream(ws: WebSocket, session_id: str = Query(...)):
        op = verify_cookie(ws.cookies.get(COOKIE_NAME), cfg)
        if op is None:
            await ws.close(code=4401)
            return
        try:
            lease_mgr.verify_and_touch(session_id)
        except PermissionError:
            await ws.close(code=4409)
            return

        await ws.accept()
        min_period = 1.0 / max(1.0, cfg.stream_target_fps)
        try:
            while True:
                t0 = asyncio.get_running_loop().time()
                try:
                    lease_mgr.verify_and_touch(session_id)
                    jpg = await asyncio.to_thread(
                        adb.capture_jpeg, cfg.stream_max_width, cfg.stream_jpeg_quality
                    )
                    await ws.send_bytes(jpg)
                except PermissionError:
                    await ws.close(code=4409)
                    break
                except Exception as exc:
                    logger.warning("Stream capture error: %s", exc)
                    await asyncio.sleep(1.0)
                    continue

                elapsed = asyncio.get_running_loop().time() - t0
                if elapsed < min_period:
                    await asyncio.sleep(min_period - elapsed)
        except WebSocketDisconnect:
            pass

    def _guard_control(session_id: str) -> None:
        try:
            lease_mgr.verify_and_touch(session_id)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @app.post("/api/control/tap")
    def control_tap(body: TapRequest, _op: str = Depends(require_operator)) -> dict:
        _guard_control(body.session_id)
        try:
            px, py = adb.tap_norm(body.nx, body.ny)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        return {"ok": True, "x": px, "y": py}

    @app.post("/api/control/swipe")
    def control_swipe(body: SwipeRequest, _op: str = Depends(require_operator)) -> dict:
        _guard_control(body.session_id)
        try:
            adb.swipe_norm(body.nx1, body.ny1, body.nx2, body.ny2, body.duration_ms)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/control/key")
    def control_key(body: KeyRequest, _op: str = Depends(require_operator)) -> dict:
        _guard_control(body.session_id)
        if body.key not in SAFE_KEYEVENTS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported key: {body.key}")
        try:
            adb.send_key(body.key)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        return {"ok": True, "key": body.key}

    @app.post("/api/control/text")
    def control_text(body: TextRequest, _op: str = Depends(require_operator)) -> dict:
        _guard_control(body.session_id)
        try:
            adb.send_ascii_text(body.text)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        return {"ok": True, "length": len(body.text)}

    @app.post("/api/control/launch")
    def control_launch(body: LaunchAppRequest, _op: str = Depends(require_operator)) -> dict:
        _guard_control(body.session_id)
        if body.app not in ALLOWED_PACKAGES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported app")
        try:
            pkg = adb.launch_meta_app(body.app)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        return {"ok": True, "package": pkg}

    @app.post("/api/control/open-url")
    def control_open_url(body: OpenUrlRequest, _op: str = Depends(require_operator)) -> dict:
        _guard_control(body.session_id)
        try:
            clean_url, pkg = adb.open_meta_url(body.url)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        return {"ok": True, "url": clean_url, "package": pkg}

    @app.post("/api/monitor/live-check")
    def forward_live_check(body: MonitorLiveCheckRequest, op: str = Depends(require_operator)) -> dict:
        if not cfg.monitor_base_url or not cfg.monitor_operator_token:
            raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Off-site monitor forwarding not configured")
        url = f"{cfg.monitor_base_url}/api/v1/stations/{man.site_alias}/live-check"
        payload = {
            "operator_alias": op,
            "time_to_control_sec": body.time_to_control_sec,
            "windows_locked_prior": body.windows_locked_prior,
            "harmless_tap_ok": True,
            "notes_redacted": body.notes_redacted,
        }
        resp = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {cfg.monitor_operator_token}"}, timeout=10.0)
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

    @app.post("/api/monitor/attention")
    def forward_attention(body: MonitorAttentionRequest, op: str = Depends(require_operator)) -> dict:
        if not cfg.monitor_base_url or not cfg.monitor_operator_token:
            raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Off-site monitor forwarding not configured")
        url = f"{cfg.monitor_base_url}/api/v1/stations/{man.site_alias}/attention"
        payload = {"operator_alias": op, "category": body.category, "action_code": "web_console_report"}
        resp = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {cfg.monitor_operator_token}"}, timeout=10.0)
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

    return app


def main() -> None:
    import uvicorn

    cfg = WebConsoleSettings.from_env()
    if cfg.bind_host in ("0.0.0.0", "::"):
        raise SystemExit(
            "Refusing to bind web_console to 0.0.0.0/:: (R8). Bind strictly to 127.0.0.1 (for Cloudflare Tunnel) or your Tailscale IPv4."
        )
    if cfg.require_totp and not cfg.operator_totp_secrets:
        raise SystemExit(
            "REQUIRE_TOTP=true but OPERATOR_TOTP_SECRETS is empty. Run setup_totp.py or start-public-tunnel.ps1 to enroll 2FA first."
        )
    uvicorn.run(create_app(cfg), host=cfg.bind_host, port=cfg.bind_port)


if __name__ == "__main__":
    main()
