"""Strict request/response schemas enforcing PRD Section 05 data minimization."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALIAS_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$"
STATION_PATTERN = r"^[A-Z0-9][A-Z0-9_-]{1,31}$"
SLUG_PATTERN = r"^[a-z0-9][a-z0-9_.-]{0,63}$"

UsbDeviceState = Literal[
    "authorized",
    "absent",
    "unauthorized",
    "mismatch",
    "multiple_devices",
    "wireless_adb_detected",
    "adb_error",
]

StationState = Literal[
    "healthy",
    "recovering",
    "needs_attention",
    "offline",
    "maintenance",
]

AttentionCategory = Literal[
    "android_lock",
    "black_screen",
    "meta_challenge",
    "device_mismatch",
    "usb_unauthorized",
    "concurrent_controllers",
    "wireless_adb_detected",
    "other_blocker",
]


class ComponentFlags(BaseModel):
    """Technical component flags only — no PII, screenshots, coordinates, or tokens."""

    model_config = ConfigDict(extra="forbid")

    rustdesk_service_ok: bool
    user_signed_in: bool
    workstation_locked: bool = False
    usb_device_state: UsbDeviceState
    power_ok: bool
    battery_level: Optional[int] = Field(default=None, ge=0, le=100)
    mirror_running: bool
    android_keyguard_locked: Optional[bool] = None
    concurrent_controllers: int = Field(default=0, ge=0, le=20)
    maintenance: bool = False


class HeartbeatRequest(BaseModel):
    """Strict Section 05 heartbeat payload."""

    model_config = ConfigDict(extra="forbid")

    station_alias: str = Field(..., pattern=STATION_PATTERN)
    phone_alias: Optional[str] = Field(default=None, pattern=ALIAS_PATTERN)
    utc_time: datetime
    component_flags: ComponentFlags
    retries: int = Field(default=0, ge=0, le=100000)
    error_category: str = Field(default="none", pattern=SLUG_PATTERN)
    action_code: str = Field(default="heartbeat", pattern=SLUG_PATTERN)
    operator_alias: Optional[str] = Field(default=None, pattern=ALIAS_PATTERN)
    maintenance_reason: Optional[str] = Field(default=None, max_length=160)

    @field_validator("utc_time")
    @classmethod
    def ensure_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class AckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator_alias: str = Field(..., pattern=ALIAS_PATTERN)


class LiveCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator_alias: str = Field(..., pattern=ALIAS_PATTERN)
    time_to_control_sec: float = Field(..., ge=0.0, le=3600.0)
    windows_locked_prior: bool = False
    harmless_tap_ok: bool = True
    clear_blocker: bool = False
    notes_redacted: str = Field(default="", max_length=200)


class AttentionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator_alias: str = Field(..., pattern=ALIAS_PATTERN)
    category: AttentionCategory
    action_code: str = Field(default="operator_report", pattern=SLUG_PATTERN)


class ClearAttentionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator_alias: str = Field(..., pattern=ALIAS_PATTERN)


class MaintenanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    operator_alias: str = Field(..., pattern=ALIAS_PATTERN)
    reason: str = Field(default="", max_length=160)
