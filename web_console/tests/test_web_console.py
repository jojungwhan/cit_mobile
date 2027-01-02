"""Unit and integration tests for web_console (auth, single-controller R8, R2/R9 blocks, ADB bridge)."""

from __future__ import annotations

import io
from PIL import Image
from fastapi.testclient import TestClient

from app.adb_bridge import (
    DeviceCheckResult,
    escape_adb_input_text,
    evaluate_paired_device,
    parse_adb_devices,
)
from app.config import StationManifest, WebConsoleSettings
from app.main import create_app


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


def _make_settings() -> WebConsoleSettings:
    return WebConsoleSettings(
        station_config_path="unused",
        bind_host="127.0.0.1",
        bind_port=8765,
        operator_tokens={"it-lead": "tok-it", "op-a": "tok-op"},
        ui_session_secret="test-secret-key-for-web-console",
        ui_cookie_secure=False,
        controller_lease_seconds=30,
        stream_max_width=540,
        stream_jpeg_quality=72,
        stream_target_fps=10.0,
        monitor_base_url="",
        monitor_operator_token="",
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


def test_auth_and_r8_single_controller_enforcement():
    bridge = FakeBridge(_healthy_check())
    app = create_app(settings=_make_settings(), manifest=_make_manifest(), bridge=bridge)
    with TestClient(app) as client:
        # Unauthenticated redirects to /login and API returns 401
        assert client.get("/", follow_redirects=False).status_code == 303
        assert client.get("/api/status").status_code == 401

        # Operator 1 acquires exclusive lease
        h1 = {"Authorization": "Bearer tok-it"}
        h2 = {"Authorization": "Bearer tok-op"}
        r1 = client.post("/api/lease/acquire", json={}, headers=h1)
        assert r1.status_code == 200
        sid1 = r1.json()["session_id"]

        # Operator 2 is REJECTED with 409 Conflict (R8 single controller!)
        r2 = client.post("/api/lease/acquire", json={}, headers=h2)
        assert r2.status_code == 409

        # Operator 1 can fetch frame, tap, launch Instagram, send ASCII text
        rf = client.get(f"/api/frame.jpg?session_id={sid1}", headers=h1)
        assert rf.status_code == 200
        assert rf.headers["content-type"] == "image/jpeg"

        assert client.post("/api/control/tap", json={"session_id": sid1, "nx": 0.5, "ny": 0.5}, headers=h1).status_code == 200
        assert client.post("/api/control/launch", json={"session_id": sid1, "app": "instagram"}, headers=h1).status_code == 200
        assert client.post("/api/control/text", json={"session_id": sid1, "text": "citcoding.com"}, headers=h1).status_code == 200
        # Non-ASCII cleanly returns 400 guiding user to on-screen Korean keyboard
        assert client.post("/api/control/text", json={"session_id": sid1, "text": "압구정동"}, headers=h1).status_code == 400

        # Release allows Operator 2 to take over cleanly
        assert client.post("/api/lease/release", json={"session_id": sid1}, headers=h1).json()["released"] is True
        r2_ok = client.post("/api/lease/acquire", json={}, headers=h2)
        assert r2_ok.status_code == 200


def test_r2_and_r9_block_control_when_mismatched_or_maintenance():
    # Mismatched phone blocks acquiring lease (423 Locked)
    app_bad = create_app(
        settings=_make_settings(),
        manifest=_make_manifest(),
        bridge=FakeBridge(_healthy_check(usb_device_state="mismatch", is_authorized=False)),
    )
    with TestClient(app_bad) as client:
        r = client.post("/api/lease/acquire", json={}, headers={"Authorization": "Bearer tok-it"})
        assert r.status_code == 423

    # Maintenance mode blocks acquiring lease (423 Locked)
    app_maint = create_app(
        settings=_make_settings(),
        manifest=_make_manifest(),
        bridge=FakeBridge(_healthy_check(maintenance_enabled=True, maintenance_by="it-lead", maintenance_reason="Paused")),
    )
    with TestClient(app_maint) as client:
        r = client.post("/api/lease/acquire", json={}, headers={"Authorization": "Bearer tok-it"})
        assert r.status_code == 423


def test_ui_cookie_login_and_websocket_stream():
    bridge = FakeBridge(_healthy_check())
    app = create_app(settings=_make_settings(), manifest=_make_manifest(), bridge=bridge)
    with TestClient(app) as client:
        r_login = client.post("/login", data={"token": "tok-it"}, follow_redirects=False)
        assert r_login.status_code == 303
        assert "cit_webconsole_session" in r_login.cookies

        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "CIT Remote Phone Console" in r_home.text

        sid = client.post("/api/lease/acquire", json={}).json()["session_id"]
        with client.websocket_connect(f"/ws/stream?session_id={sid}") as ws:
            frame = ws.receive_bytes()
            assert frame[:2] == b"\xff\xd8"  # Valid JPEG header
