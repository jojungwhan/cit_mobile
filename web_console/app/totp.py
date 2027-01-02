"""Pure-stdlib RFC 6238 TOTP (Google Authenticator / Authy) with replay protection."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import threading
import time
import urllib.parse


def generate_totp_secret(num_bytes: int = 20) -> str:
    """Return an unpadded Base32 secret (160-bit default)."""
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def build_otpauth_uri(secret: str, account: str, issuer: str = "CIT Remote Phone") -> str:
    label = urllib.parse.quote(f"{issuer}:{account}")
    qs = urllib.parse.urlencode({"secret": secret, "issuer": issuer, "algorithm": "SHA1", "digits": "6", "period": "30"})
    return f"otpauth://totp/{label}?{qs}"


def compute_totp(secret: str, for_time: float | None = None, step_seconds: int = 30, digits: int = 6) -> str:
    norm = secret.strip().replace(" ", "").upper()
    pad = "=" * ((8 - len(norm) % 8) % 8)
    key = base64.b32decode(norm + pad, casefold=True)
    counter = int((time.time() if for_time is None else for_time) // step_seconds)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


class TotpVerifier:
    """Verifies 6-digit TOTP codes with +/-1 step drift tolerance and single-use replay prevention."""

    def __init__(self, step_seconds: int = 30, window: int = 1) -> None:
        self.step_seconds = step_seconds
        self.window = window
        self._lock = threading.Lock()
        self._last_used_step: dict[str, int] = {}

    def verify(self, alias: str, secret: str | None, code: str | None, now: float | None = None) -> bool:
        if not secret or not code:
            return False
        cleaned = code.strip().replace(" ", "")
        if len(cleaned) != 6 or not cleaned.isdigit():
            return False

        t = time.time() if now is None else now
        base_step = int(t // self.step_seconds)

        with self._lock:
            last_step = self._last_used_step.get(alias, -1)
            for delta in range(-self.window, self.window + 1):
                candidate_step = base_step + delta
                if candidate_step <= last_step:
                    continue
                expected = compute_totp(secret, for_time=candidate_step * self.step_seconds, step_seconds=self.step_seconds)
                if hmac.compare_digest(cleaned, expected):
                    self._last_used_step[alias] = candidate_step
                    return True
        return False
