"""Unit and integration tests for hardened public web_console (TOTP 2FA, replay block, 429 rate limit, security headers, R2/R8/R9)."""

from __future__ import annotations

import io
import time
from PIL import Image
from fastapi.testclient import TestClient

from app.adb_bridge import (
    DeviceCheckResult,
    escape_adb_input_text,
    evaluate_paired_device,
    parse_adb_devices,
    sanitize_meta_open_url,
)
from app.auth import sign_cookie, verify_cookie
from app.config import StationManifest, WebConsoleSettings
from app.main import create_app
from app.totp import compute_totp, generate_totp_secret


class FakeBridge:
    def __init__(self, check: DeviceCheckResult) -> None:
        self.check = check
        self.actions: list[tuple] = []

    def check_device(self, max_cache_sec: float = 2.0) -> DeviceCheckResult:
        return self.check

    def capture_jpeg(self, max_width: int = 540, quality: int = 72) -> bytes:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        buf = io.BytesIO()
        Image.new("RGB", (108, 234), color=(15, 23, 42)).save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    def tap_norm(self, nx: float, ny: float) -> tuple[int, int]:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        px, py = int(round(nx * self.check.screen_width)), int(round(ny * self.check.screen_height))
        self.actions.append(("tap", px, py))
        return (px, py)

    def swipe_norm(self, nx1: float, ny1: float, nx2: float, ny2: float, duration_ms: int = 260) -> None:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        self.actions.append(("swipe", nx1, ny1, nx2, ny2, duration_ms))

    def send_key(self, name: str) -> None:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        self.actions.append(("key", name))

    def send_ascii_text(self, text: str) -> None:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        escaped = escape_adb_input_text(text)
        self.actions.append(("text", escaped))

    def launch_meta_app(self, app_key: str) -> str:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        self.actions.append(("launch", app_key))
        return f"pkg.{app_key}"

    def open_meta_url(self, url: str) -> tuple[str, str]:
        if not self.check.control_allowed:
            raise PermissionError("Control blocked")
        clean_url, pkg = sanitize_meta_open_url(url)
        self.actions.append(("open_url", clean_url, pkg))
        return (clean_url, pkg)


def _make_settings(
    require_totp: bool = False,
    totp_secrets: dict[str, str] | None = None,
    max_attempts: int = 5,
    bridge_service_token: str = "",
) -> WebConsoleSettings:
    return WebConsoleSettings(
        station_config_path="unused",
        bind_host="127.0.0.1",
        bind_port=8765,
        operator_tokens={"it-lead": "tok-it", "op-a": "tok-op"},
        operator_totp_secrets=totp_secrets or {},
        require_totp=require_totp,
        ui_session_secret="test-secret-key-for-web-console",
        ui_cookie_secure=False,
        session_max_age_seconds=3600,
        trust_proxy_headers=True,
        login_max_attempts=max_attempts,
        login_window_seconds=600,
        controller_lease_seconds=30,
        stream_max_width=540,
        stream_jpeg_quality=72,
        stream_target_fps=10.0,
        monitor_base_url="",
        monitor_operator_token="",
        bridge_service_token=bridge_service_token,
    )


def _make_manifest() -> StationManifest:
    return StationManifest(
        site_alias="CIT-01",
        phone_alias="CIT-01-V40",
        paired_serial="SERIAL123",
        expected_model="LM_V409N",
        adb_exe="adb",
        program_data_dir=".",
        android_user_home="",
        min_battery_pct=20,
    )


def _healthy_check(**overrides) -> DeviceCheckResult:
    base = dict(
        usb_device_state="authorized",
        is_authorized=True,
        reason="Paired USB phone verified and authorized.",
        power_ok=True,
        battery_level=100,
        keyguard_locked=False,
        maintenance_enabled=False,
        maintenance_by=None,
        maintenance_reason=None,
        blocker_active=False,
        blocker_category=None,
        screen_width=1080,
        screen_height=2340,
        checked_utc="2027-01-02T07:50:00Z",
    )
    base.update(overrides)
    return DeviceCheckResult(**base)


def test_parse_and_evaluate_paired_device():
    raw = "* daemon not running\n* daemon started successfully\nList of devices attached\nSERIAL123\tdevice model:LM_V409N transport_id:1\n"
    devs = parse_adb_devices(raw)
    assert len(devs) == 1
    assert evaluate_paired_device(devs, "SERIAL123", "LM_V409N")[1] is True
    assert evaluate_paired_device(devs, "OTHER", "LM_V409N")[0] == "mismatch"

    wireless = parse_adb_devices("List of devices attached\n192.168.1.2:5555\tdevice\n")
    assert evaluate_paired_device(wireless, "SERIAL123")[0] == "wireless_adb_detected"


def test_totp_2fa_replay_protection_and_bearer_disabled():
    sec = generate_totp_secret()
    settings = _make_settings(require_totp=True, totp_secrets={"it-lead": sec})
    app = create_app(settings=settings, manifest=_make_manifest(), bridge=FakeBridge(_healthy_check()))
    with TestClient(app) as client:
        # Static Bearer token MUST NOT bypass 2FA when REQUIRE_TOTP=true
        assert client.get("/api/status", headers={"Authorization": "Bearer tok-it"}).status_code == 401

        # Wrong 2FA code fails (PRD R1/T1)
        r_bad = client.post("/login", data={"token": "tok-it", "totp_code": "000000"}, follow_redirects=False)
        assert r_bad.status_code == 303
        assert "cit_webconsole_session" not in r_bad.cookies

        # Valid 2FA code succeeds
        code = compute_totp(sec)
        r_ok = client.post("/login", data={"token": "tok-it", "totp_code": code}, follow_redirects=False)
        assert r_ok.status_code == 303
        assert "cit_webconsole_session" in r_ok.cookies

        # Replaying the exact same 6-digit TOTP code in the same 30s window is REJECTED
        client.cookies.clear()
        r_replay = client.post("/login", data={"token": "tok-it", "totp_code": code}, follow_redirects=False)
        assert r_replay.status_code == 303
        assert "cit_webconsole_session" not in r_replay.cookies


def test_login_rate_limiter_locks_out_brute_force_and_security_headers():
    settings = _make_settings(require_totp=True, totp_secrets={"it-lead": generate_totp_secret()}, max_attempts=3)
    app = create_app(settings=settings, manifest=_make_manifest(), bridge=FakeBridge(_healthy_check()))
    with TestClient(app) as client:
        # Verify robots.txt and security headers
        rb = client.get("/robots.txt")
        assert rb.status_code == 200
        assert "Disallow: /" in rb.text
        assert rb.headers["x-frame-options"] == "DENY"
        assert rb.headers["x-content-type-options"] == "nosniff"
        assert "noindex" in rb.headers["x-robots-tag"]
        assert client.get("/docs").status_code == 404  # Swagger hidden on public surface

        # 3 failed attempts from same CF-Connecting-IP -> 4th returns 429 Too Many Requests
        hdr = {"CF-Connecting-IP": "203.0.113.55"}
        for _ in range(3):
            r = client.post("/login", data={"token": "wrong", "totp_code": "111111"}, headers=hdr, follow_redirects=False)
            assert r.status_code == 303
        r_blocked = client.post("/login", data={"token": "wrong", "totp_code": "111111"}, headers=hdr, follow_redirects=False)
        assert r_blocked.status_code == 429
        assert "Retry-After" in r_blocked.headers

        # Different IP is unaffected
        r_other = client.post("/login", data={"token": "wrong", "totp_code": "111111"}, headers={"CF-Connecting-IP": "198.51.100.7"}, follow_redirects=False)
        assert r_other.status_code == 303


def test_cookie_expiry_verification():
    settings = _make_settings()
    t0 = time.time()
    cookie = sign_cookie("it-lead", settings, now=t0)
    assert verify_cookie(cookie, settings, now=t0 + 100) == "it-lead"
    assert verify_cookie(cookie, settings, now=t0 + settings.session_max_age_seconds + 10) is None


def test_auth_and_r8_single_controller_enforcement():
    bridge = FakeBridge(_healthy_check())
    app = create_app(settings=_make_settings(require_totp=False), manifest=_make_manifest(), bridge=bridge)
    with TestClient(app) as client:
        assert client.get("/", follow_redirects=False).status_code == 303
        assert client.get("/api/status").status_code == 401

        h1 = {"Authorization": "Bearer tok-it"}
        h2 = {"Authorization": "Bearer tok-op"}
        r1 = client.post("/api/lease/acquire", json={}, headers=h1)
        assert r1.status_code == 200
        sid1 = r1.json()["session_id"]

        # Operator 2 is REJECTED with 409 Conflict (R8 single controller!)
        assert client.post("/api/lease/acquire", json={}, headers=h2).status_code == 409

        rf = client.get(f"/api/frame.jpg?session_id={sid1}", headers=h1)
        assert rf.status_code == 200
        assert rf.headers["content-type"] == "image/jpeg"

        assert client.post("/api/control/tap", json={"session_id": sid1, "nx": 0.5, "ny": 0.5}, headers=h1).status_code == 200
        assert client.post("/api/control/launch", json={"session_id": sid1, "app": "instagram"}, headers=h1).status_code == 200
        assert client.post("/api/control/text", json={"session_id": sid1, "text": "citcoding.com"}, headers=h1).status_code == 200
        assert client.post("/api/control/text", json={"session_id": sid1, "text": "압구정동"}, headers=h1).status_code == 400

        assert client.post("/api/lease/release", json={"session_id": sid1}, headers=h1).json()["released"] is True
        assert client.post("/api/lease/acquire", json={}, headers=h2).status_code == 200


def test_r2_and_r9_block_control_when_mismatched_or_maintenance():
    app_bad = create_app(
        settings=_make_settings(require_totp=False),
        manifest=_make_manifest(),
        bridge=FakeBridge(_healthy_check(usb_device_state="mismatch", is_authorized=False)),
    )
    with TestClient(app_bad) as client:
        assert client.post("/api/lease/acquire", json={}, headers={"Authorization": "Bearer tok-it"}).status_code == 423

    app_maint = create_app(
        settings=_make_settings(require_totp=False),
        manifest=_make_manifest(),
        bridge=FakeBridge(_healthy_check(maintenance_enabled=True, maintenance_by="it-lead", maintenance_reason="Paused")),
    )
    with TestClient(app_maint) as client:
        assert client.post("/api/lease/acquire", json={}, headers={"Authorization": "Bearer tok-it"}).status_code == 423


def test_ui_cookie_login_and_websocket_stream():
    sec = generate_totp_secret()
    bridge = FakeBridge(_healthy_check())
    app = create_app(
        settings=_make_settings(require_totp=True, totp_secrets={"it-lead": sec}),
        manifest=_make_manifest(),
        bridge=bridge,
    )
    with TestClient(app) as client:
        r_login = client.post("/login", data={"token": "tok-it", "totp_code": compute_totp(sec)}, follow_redirects=False)
        assert r_login.status_code == 303
        assert "cit_webconsole_session" in r_login.cookies

        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "CIT Remote Phone Console" in r_home.text

        sid = client.post("/api/lease/acquire", json={}).json()["session_id"]
        with client.websocket_connect(f"/ws/stream?session_id={sid}") as ws:
            frame = ws.receive_bytes()
            assert frame[:2] == b"\xff\xd8"


def test_open_meta_url_allowlist_and_studio_bridge_auth():
    import pytest

    # Unit allowlist checks
    assert sanitize_meta_open_url("https://www.instagram.com/reel/DT_abc123-/?igsh=xyz#top") == (
        "https://www.instagram.com/reel/DT_abc123-/",
        "com.instagram.android",
    )
    assert sanitize_meta_open_url("https://instagram.com/p/C9xyz_123") == (
        "https://www.instagram.com/p/C9xyz_123/",
        "com.instagram.android",
    )
    assert sanitize_meta_open_url("https://www.facebook.com/reel/987654321/?s=share") == (
        "https://www.facebook.com/reel/987654321/",
        "com.facebook.katana",
    )
    for bad in (
        "http://www.instagram.com/reel/abc123/",
        "https://evil.example/reel/abc123/",
        "https://www.instagram.com/reel/abc;rm -rf /",
        "https://www.instagram.com/accounts/login/",
        "javascript:alert(1)",
    ):
        with pytest.raises(ValueError):
            sanitize_meta_open_url(bad)

    # Server-to-server bridge token works even when REQUIRE_TOTP=true, while normal Bearer stays blocked
    sec = generate_totp_secret()
    bridge = FakeBridge(_healthy_check())
    settings = _make_settings(
        require_totp=True,
        totp_secrets={"it-lead": sec},
        bridge_service_token="bridge-secret-xyz",
    )
    app = create_app(settings=settings, manifest=_make_manifest(), bridge=bridge)
    with TestClient(app) as client:
        assert client.get("/api/status", headers={"Authorization": "Bearer tok-it"}).status_code == 401
        assert client.get("/api/status", headers={"X-CIT-Bridge-Token": "wrong"}).status_code == 401

        hdr = {"X-CIT-Bridge-Token": "bridge-secret-xyz", "X-Operator-Alias": "studio-op"}
        st = client.get("/api/status", headers=hdr)
        assert st.status_code == 200
        assert st.json()["operator_alias"] == "studio-op"

        sid = client.post("/api/lease/acquire", json={}, headers=hdr).json()["session_id"]

        ok = client.post(
            "/api/control/open-url",
            json={"session_id": sid, "url": "https://www.instagram.com/reel/DT_abc123/?igsh=1"},
            headers=hdr,
        )
        assert ok.status_code == 200
        assert ok.json() == {
            "ok": True,
            "url": "https://www.instagram.com/reel/DT_abc123/",
            "package": "com.instagram.android",
        }

        bad_req = client.post(
            "/api/control/open-url",
            json={"session_id": sid, "url": "https://evil.example/reel/abc123/"},
            headers=hdr,
        )
        assert bad_req.status_code == 400
