"""Strict USB ADB bridge enforcing PRD R2, R6, R7, R8, R9."""

from __future__ import annotations

import io
import json
import os
import re
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image

from app.config import StationManifest

ALLOWED_PACKAGES: dict[str, str] = {
    "instagram": "com.instagram.android",
    "adsmanager": "com.facebook.adsmanager",
    "business_suite": "com.facebook.pages.app",
    "facebook": "com.facebook.katana",
}

SAFE_KEYEVENTS: dict[str, int] = {
    "back": 4,
    "home": 3,
    "recents": 187,
    "enter": 66,
    "backspace": 67,
    "delete": 112,
    "tab": 61,
    "escape": 111,
    "up": 19,
    "down": 20,
    "left": 21,
    "right": 22,
}


@dataclass(frozen=True)
class DeviceCheckResult:
    usb_device_state: str
    is_authorized: bool
    reason: str
    power_ok: bool
    battery_level: int | None
    keyguard_locked: bool | None
    maintenance_enabled: bool
    maintenance_by: str | None
    maintenance_reason: str | None
    blocker_active: bool
    blocker_category: str | None
    screen_width: int
    screen_height: int
    checked_utc: str

    @property
    def control_allowed(self) -> bool:
        return self.is_authorized and (not self.maintenance_enabled) and (not self.blocker_active)


def parse_adb_devices(output: str) -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices attached") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        has_usb = False
        for tok in parts[2:]:
            if tok.startswith("usb:"):
                has_usb = True
            elif tok.startswith("model:"):
                model = tok[6:]
        is_wireless = bool(re.match(r"^\d{1,3}(\.\d{1,3}){3}:\d+$", serial)) or (":" in serial) or ("_adb-tls-" in serial)
        is_usb = (not is_wireless) and (has_usb or not serial.startswith("emulator-"))
        devices.append(
            {
                "serial": serial,
                "state": state,
                "model": model,
                "is_usb": is_usb,
                "is_wireless": is_wireless,
            }
        )
    return devices


def evaluate_paired_device(devices: list[dict[str, Any]], paired_serial: str, expected_model: str = "") -> tuple[str, bool, str]:
    if any(d["is_wireless"] for d in devices):
        return ("wireless_adb_detected", False, "Wireless ADB detected; wireless debugging must remain OFF (R8).")
    usb = [d for d in devices if d["is_usb"]]
    if not usb:
        return ("absent", False, "Paired USB phone is not attached.")
    if len(usb) > 1:
        return ("multiple_devices", False, f"Multiple USB phones detected ({len(usb)}); refusing to auto-switch (R2).")
    dev = usb[0]
    if dev["serial"] != paired_serial:
        return ("mismatch", False, "Attached USB phone does not match paired_serial (R2).")
    if dev["state"] == "unauthorized":
        return ("unauthorized", False, "Paired USB phone reports unauthorized (USB debugging trust revoked/lost).")
    if dev["state"] != "device":
        return ("absent", False, f"Paired USB phone state is '{dev['state']}'.")
    if expected_model and dev["model"] and dev["model"] != expected_model:
        return ("mismatch", False, f"Device model '{dev['model']}' does not match expected_model '{expected_model}'.")
    return ("authorized", True, "Paired USB phone verified and authorized.")


def escape_adb_input_text(text: str) -> str:
    """Escape ASCII text safely for `adb shell input text` (reject non-ASCII so caller knows)."""
    if not text:
        raise ValueError("Text cannot be empty")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in text):
        raise ValueError("ADB input text supports ASCII only; use the phone's on-screen Korean keyboard (가/a) for Hangul.")
    # Escape shell metacharacters and spaces (%s)
    escaped = []
    for ch in text:
        if ch == " ":
            escaped.append("%s")
        elif ch in r'\&|;<>()$`"'"'\\*?[]#~=%":
            escaped.append("\\" + ch)
        else:
            escaped.append(ch)
    return "".join(escaped)


_IG_POST_PATH_RE = re.compile(r"^/(reel|reels|p|tv)/([A-Za-z0-9_-]{3,80})/?$")
_FB_SEG_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def sanitize_meta_open_url(raw_url: str) -> tuple[str, str]:
    """Validate and normalize an allowlisted Instagram/Facebook post URL for Android VIEW intent.

    Strips query strings and fragments and strictly forbids any shell metacharacters so
    `adb shell am start -d <url>` cannot be abused for arbitrary URLs or shell injection (PRD R8).
    """
    url = (raw_url or "").strip()
    if not url or len(url) > 512:
        raise ValueError("URL must be a non-empty Instagram or Facebook post link.")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("Only https:// Instagram or Facebook links are allowed.")
    host = parts.hostname.lower()
    if parts.username or parts.password or parts.port is not None:
        raise ValueError("URL credentials or custom ports are not allowed.")

    if host in ("instagram.com", "www.instagram.com", "m.instagram.com"):
        m = _IG_POST_PATH_RE.match(parts.path or "")
        if not m:
            raise ValueError("Only Instagram Reel/Post URLs (/reel/, /reels/, /p/, /tv/) are allowed.")
        kind, code = m.group(1), m.group(2)
        return (f"https://www.instagram.com/{kind}/{code}/", ALLOWED_PACKAGES["instagram"])

    if host in ("facebook.com", "www.facebook.com", "m.facebook.com"):
        segs = [s for s in (parts.path or "").split("/") if s]
        if not segs or len(segs) > 5 or any(s in (".", "..") or not _FB_SEG_RE.match(s) for s in segs):
            raise ValueError("Facebook URL path contains invalid or unsupported characters.")
        return (f"https://www.facebook.com/{'/'.join(segs)}/", ALLOWED_PACKAGES["facebook"])

    raise ValueError("Only Instagram or Facebook links may be opened on the station phone.")


class AdbPhoneBridge:
    """Direct USB ADB bridge bound strictly to manifest.paired_serial."""

    def __init__(self, manifest: StationManifest) -> None:
        self.manifest = manifest
        self._cmd_lock = threading.Lock()
        self._screen_size: tuple[int, int] = (1080, 2340)
        self._last_check: DeviceCheckResult | None = None
        self._last_check_ts: float = 0.0

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        if self.manifest.android_user_home:
            env["ANDROID_USER_HOME"] = self.manifest.android_user_home
        return env

    def _run_adb(self, args: list[str], timeout: float = 8.0, binary: bool = False) -> subprocess.CompletedProcess:
        cmd = [self.manifest.adb_exe, *args]
        return subprocess.run(
            cmd,
            env=self._env(),
            capture_output=True,
            timeout=timeout,
            text=not binary,
            encoding=None if binary else "utf-8",
            errors=None if binary else "replace",
        )

    def _read_state_json(self, filename: str) -> dict[str, Any]:
        p = Path(self.manifest.program_data_dir) / "state" / filename
        if not p.is_file():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    def check_device(self, max_cache_sec: float = 2.0) -> DeviceCheckResult:
        now = time.monotonic()
        if self._last_check is not None and (now - self._last_check_ts) < max_cache_sec:
            return self._last_check

        maint = self._read_state_json("maintenance.json")
        blocker = self._read_state_json("blocker.json")
        maint_enabled = bool(maint.get("enabled", False))
        blocker_active = bool(blocker.get("active", False))

        checked_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            dev_res = self._run_adb(["devices", "-l"], timeout=6.0)
            if dev_res.returncode != 0:
                usb_state, is_auth, reason = ("adb_error", False, f"adb devices failed (exit {dev_res.returncode})")
            else:
                devs = parse_adb_devices(dev_res.stdout or "")
                usb_state, is_auth, reason = evaluate_paired_device(
                    devs, self.manifest.paired_serial, self.manifest.expected_model
                )
        except Exception as exc:
            usb_state, is_auth, reason = ("adb_error", False, f"ADB probe error: {exc}")

        power_ok = False
        battery_level: int | None = None
        keyguard_locked: bool | None = None

        if is_auth:
            s = self.manifest.paired_serial
            try:
                wifi = (self._run_adb(["-s", s, "shell", "settings", "get", "global", "adb_wifi_enabled"]).stdout or "").strip()
                tcp = (self._run_adb(["-s", s, "shell", "getprop", "service.adb.tcp.port"]).stdout or "").strip()
                if wifi == "1" or (tcp.isdigit() and int(tcp) > 0):
                    usb_state, is_auth, reason = (
                        "wireless_adb_detected",
                        False,
                        "Android wireless debugging or TCP ADB port is enabled (R8 violation).",
                    )
                else:
                    batt_out = self._run_adb(["-s", s, "shell", "dumpsys", "battery"]).stdout or ""
                    ac = bool(re.search(r"AC powered:\s*true", batt_out))
                    usb_p = bool(re.search(r"USB powered:\s*true", batt_out))
                    lvl_m = re.search(r"level:\s*(\d+)", batt_out)
                    battery_level = int(lvl_m.group(1)) if lvl_m else None
                    power_ok = (ac or usb_p) and (battery_level is None or battery_level >= self.manifest.min_battery_pct)

                    trust_out = self._run_adb(["-s", s, "shell", "dumpsys", "trust"]).stdout or ""
                    m_lock = re.search(r"deviceLocked=(0|1)", trust_out)
                    if m_lock:
                        keyguard_locked = m_lock.group(1) == "1"

                    size_out = self._run_adb(["-s", s, "shell", "wm", "size"]).stdout or ""
                    m_size = re.search(r"(\d+)x(\d+)", size_out)
                    if m_size:
                        self._screen_size = (int(m_size.group(1)), int(m_size.group(2)))
            except Exception:
                pass

        res = DeviceCheckResult(
            usb_device_state=usb_state,
            is_authorized=is_auth,
            reason=reason,
            power_ok=power_ok,
            battery_level=battery_level,
            keyguard_locked=keyguard_locked,
            maintenance_enabled=maint_enabled,
            maintenance_by=maint.get("operator_alias"),
            maintenance_reason=maint.get("reason"),
            blocker_active=blocker_active,
            blocker_category=blocker.get("category"),
            screen_width=self._screen_size[0],
            screen_height=self._screen_size[1],
            checked_utc=checked_utc,
        )
        self._last_check = res
        self._last_check_ts = now
        return res

    def _ensure_control_allowed(self) -> DeviceCheckResult:
        chk = self.check_device(max_cache_sec=2.0)
        if not chk.control_allowed:
            if chk.maintenance_enabled:
                raise PermissionError(f"Station paused in Maintenance ({chk.maintenance_by}: {chk.maintenance_reason}).")
            if chk.blocker_active:
                raise PermissionError(f"Station blocked ({chk.blocker_category}); clear blocker before resuming.")
            raise PermissionError(f"Control blocked (R2): {chk.usb_device_state} — {chk.reason}")
        return chk

    def capture_jpeg(self, max_width: int = 540, quality: int = 72) -> bytes:
        """Capture current screen frame directly via USB ADB raw screencap (works even when Windows is locked!)."""
        self._ensure_control_allowed()
        s = self.manifest.paired_serial
        # Uncompressed raw framebuffer (`screencap` without `-p`) is ~4x faster than on-device PNG compression.
        res = self._run_adb(["-s", s, "exec-out", "screencap"], timeout=8.0, binary=True)
        if res.returncode != 0 or not res.stdout or len(res.stdout) < 16:
            # Fallback to PNG screencap
            res_png = self._run_adb(["-s", s, "exec-out", "screencap", "-p"], timeout=10.0, binary=True)
            if res_png.returncode != 0 or not res_png.stdout:
                raise RuntimeError("Failed to capture Android screen via ADB")
            img = Image.open(io.BytesIO(res_png.stdout)).convert("RGB")
        else:
            raw = res.stdout
            w, h, fmt = struct.unpack_from("<III", raw, 0)
            # Android 8+ raw screencap header is 16 bytes (w, h, fmt, colorspace); older is 12 bytes
            expected_rgba = w * h * 4
            if w <= 0 or h <= 0 or w > 8000 or h > 8000:
                raise RuntimeError(f"Invalid screencap header: {w}x{h}")
            header_len = 16 if len(raw) >= expected_rgba + 16 else 12
            if len(raw) < header_len + expected_rgba:
                raise RuntimeError("Truncated raw screencap payload")
            self._screen_size = (w, h)
            img = Image.frombuffer("RGBA", (w, h), memoryview(raw)[header_len : header_len + expected_rgba], "raw", "RGBA", 0, 1).convert("RGB")

        if img.width > max_width:
            new_h = max(1, int(round(img.height * (max_width / img.width))))
            img = img.resize((max_width, new_h), Image.Resampling.BILINEAR)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        return buf.getvalue()

    def tap_norm(self, nx: float, ny: float) -> tuple[int, int]:
        chk = self._ensure_control_allowed()
        px = max(0, min(chk.screen_width - 1, int(round(nx * chk.screen_width))))
        py = max(0, min(chk.screen_height - 1, int(round(ny * chk.screen_height))))
        with self._cmd_lock:
            self._run_adb(["-s", self.manifest.paired_serial, "shell", "input", "tap", str(px), str(py)], timeout=5.0)
        return (px, py)

    def swipe_norm(self, nx1: float, ny1: float, nx2: float, ny2: float, duration_ms: int = 260) -> None:
        chk = self._ensure_control_allowed()
        x1 = max(0, min(chk.screen_width - 1, int(round(nx1 * chk.screen_width))))
        y1 = max(0, min(chk.screen_height - 1, int(round(ny1 * chk.screen_height))))
        x2 = max(0, min(chk.screen_width - 1, int(round(nx2 * chk.screen_width))))
        y2 = max(0, min(chk.screen_height - 1, int(round(ny2 * chk.screen_height))))
        dur = max(50, min(2000, int(duration_ms)))
        with self._cmd_lock:
            self._run_adb(
                ["-s", self.manifest.paired_serial, "shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(dur)],
                timeout=6.0,
            )

    def send_key(self, name: str) -> None:
        self._ensure_control_allowed()
        if name not in SAFE_KEYEVENTS:
            raise ValueError(f"Unsupported key: {name}")
        code = SAFE_KEYEVENTS[name]
        with self._cmd_lock:
            self._run_adb(["-s", self.manifest.paired_serial, "shell", "input", "keyevent", str(code)], timeout=5.0)

    def send_ascii_text(self, text: str) -> None:
        self._ensure_control_allowed()
        escaped = escape_adb_input_text(text)
        with self._cmd_lock:
            self._run_adb(["-s", self.manifest.paired_serial, "shell", "input", "text", escaped], timeout=5.0)

    def launch_meta_app(self, app_key: str) -> str:
        self._ensure_control_allowed()
        if app_key not in ALLOWED_PACKAGES:
            raise ValueError(f"Unknown app key: {app_key}")
        pkg = ALLOWED_PACKAGES[app_key]
        with self._cmd_lock:
            self._run_adb(
                [
                    "-s",
                    self.manifest.paired_serial,
                    "shell",
                    "monkey",
                    "-p",
                    pkg,
                    "-c",
                    "android.intent.category.LAUNCHER",
                    "1",
                ],
                timeout=8.0,
            )
        return pkg

    def open_meta_url(self, url: str) -> tuple[str, str]:
        self._ensure_control_allowed()
        clean_url, pkg = sanitize_meta_open_url(url)
        with self._cmd_lock:
            res = self._run_adb(
                [
                    "-s",
                    self.manifest.paired_serial,
                    "shell",
                    "am",
                    "start",
                    "-W",
                    "-a",
                    "android.intent.action.VIEW",
                    "-d",
                    clean_url,
                    pkg,
                ],
                timeout=10.0,
            )
            if res.returncode != 0:
                raise RuntimeError(f"Failed to open URL in {pkg}: {(res.stderr or res.stdout or '').strip()}")
        return (clean_url, pkg)
