"""Section 05 state machine, 2-check debounce, 10-min escalation, and live-check incident closure."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import Settings
from app.db import Database
from app.notifier import Notifier, format_alert_message
from app.schemas import ComponentFlags, HeartbeatRequest

BUCKET_SEVERITY: dict[str, int] = {
    "healthy": 0,
    "recovering": 1,
    "offline": 2,
    "needs_attention": 3,
    "maintenance": 4,
}

IMMEDIATE_ATTENTION_USB_STATES = {
    "mismatch",
    "unauthorized",
    "multiple_devices",
    "wireless_adb_detected",
}

CATEGORY_META: dict[str, tuple[str, str]] = {
    "host_offline": (
        "Host offline",
        "Check site power and internet before attempting remote recovery.",
    ),
    "usb_absent": (
        "USB offline",
        "Host reachable. IT should check the cable and device status.",
    ),
    "usb_adb_error": (
        "ADB error",
        "Host reachable. Inspect ADB daemon health and USB cable.",
    ),
    "usb_unauthorized": (
        "USB trust lost",
        "Pause ad work. Authorized owner must re-verify USB debugging trust.",
    ),
    "device_mismatch": (
        "Wrong USB device",
        "Control blocked. Verify only the paired handset is connected.",
    ),
    "multiple_devices": (
        "Multiple USB devices",
        "Control blocked. Disconnect any unapproved Android handset.",
    ),
    "wireless_adb_detected": (
        "Wireless ADB detected",
        "Pause ad work. Disable Android wireless debugging immediately.",
    ),
    "concurrent_controllers": (
        "Second controller detected",
        "Session locked. Audit RustDesk access and revoke unauthorized controller.",
    ),
    "rustdesk_stopped": (
        "RustDesk stopped",
        "Host reachable. Restart RustDesk service and verify remote access.",
    ),
    "user_signed_out": (
        "User signed out",
        "Host reachable. Authorized operator should sign in remotely if required.",
    ),
    "mirror_missing": (
        "Mirror missing",
        "Host reachable. R5 supervisor is retrying; verify scrcpy session.",
    ),
    "power_insufficient": (
        "Power insufficient",
        "Host reachable. Check USB charging cable and adapter under load.",
    ),
    "android_lock": (
        "Android lock reported",
        "Pause ad work. Authorized owner must perform normal authentication.",
    ),
    "black_screen": (
        "Black screen reported",
        "Pause ad work. Verify lock prompt or display state (black screen alone does not confirm lock).",
    ),
    "meta_challenge": (
        "Meta account challenge",
        "Pause ad work. Route challenge to the real account owner via Meta official process.",
    ),
    "other_blocker": (
        "Needs attention",
        "Pause ad work and inspect station before resuming.",
    ),
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def minute_epoch_of(dt: datetime) -> int:
    return (int(dt.astimezone(timezone.utc).timestamp()) // 60) * 60


class StationMonitorEngine:
    """Core state engine backed by SQLite."""

    def __init__(self, db: Database, settings: Settings, notifier: Notifier) -> None:
        self.db = db
        self.settings = settings
        self.notifier = notifier

    def _ensure_station(self, conn: sqlite3.Connection, station_alias: str, now_iso: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM stations WHERE station_alias = ?",
            (station_alias,),
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO stations (station_alias, state, updated_utc)
                VALUES (?, 'offline', ?)
                """,
                (station_alias, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM stations WHERE station_alias = ?",
                (station_alias,),
            ).fetchone()
        assert row is not None
        return row

    def _record_minute_bucket(
        self,
        conn: sqlite3.Connection,
        station_alias: str,
        at_utc: datetime,
        status: str,
    ) -> None:
        bucket = minute_epoch_of(at_utc)
        at_iso = iso_utc(at_utc)
        existing = conn.execute(
            """
            SELECT status, report_count FROM minute_buckets
            WHERE station_alias = ? AND minute_epoch = ?
            """,
            (station_alias, bucket),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO minute_buckets
                    (station_alias, minute_epoch, status, report_count, first_seen_utc, last_seen_utc)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (station_alias, bucket, status, at_iso, at_iso),
            )
            return

        # Degraded / paused intervals never earn healthy credit even if another healthy report arrives in same minute.
        old_rank = BUCKET_SEVERITY.get(existing["status"], 1)
        new_rank = BUCKET_SEVERITY.get(status, 1)
        chosen = status if new_rank > old_rank else existing["status"]
        conn.execute(
            """
            UPDATE minute_buckets
            SET status = ?, report_count = report_count + 1, last_seen_utc = ?
            WHERE station_alias = ? AND minute_epoch = ?
            """,
            (chosen, at_iso, station_alias, bucket),
        )

    def _log_event(
        self,
        conn: sqlite3.Connection,
        station_alias: str,
        utc_time: datetime,
        state: str,
        component_flags: dict[str, Any] | None,
        retries: int,
        error_category: str,
        action_code: str,
        operator_alias: str | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO events
                (station_alias, utc_time, state, component_flags_json, retries, error_category, action_code, operator_alias)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                station_alias,
                iso_utc(utc_time),
                state,
                json.dumps(component_flags, sort_keys=True) if component_flags is not None else None,
                retries,
                error_category,
                action_code,
                operator_alias,
            ),
        )

    def _classify_flags(self, flags: ComponentFlags) -> tuple[str, str]:
        """Return (state, category) from technical flags alone."""
        if flags.concurrent_controllers > 1:
            return ("needs_attention", "concurrent_controllers")
        if flags.usb_device_state in IMMEDIATE_ATTENTION_USB_STATES:
            cat = {
                "mismatch": "device_mismatch",
                "unauthorized": "usb_unauthorized",
                "multiple_devices": "multiple_devices",
                "wireless_adb_detected": "wireless_adb_detected",
            }[flags.usb_device_state]
            return ("needs_attention", cat)

        if flags.usb_device_state == "absent":
            return ("recovering", "usb_absent")
        if flags.usb_device_state == "adb_error":
            return ("recovering", "usb_adb_error")
        if not flags.rustdesk_service_ok:
            return ("recovering", "rustdesk_stopped")
        if not flags.user_signed_in:
            return ("recovering", "user_signed_out")
        if not flags.mirror_running:
            return ("recovering", "mirror_missing")
        if not flags.power_ok:
            return ("recovering", "power_insufficient")
        return ("healthy", "none")

    def _open_or_update_incident(
        self,
        conn: sqlite3.Connection,
        station: sqlite3.Row,
        category: str,
        state: str,
        trigger_detail: str,
        now_utc: datetime,
    ) -> tuple[int, str | None]:
        """Open an incident if none is open; return (incident_id, optional alert text to send)."""
        station_alias = station["station_alias"]
        active_id = station["active_incident_id"]
        title, guidance = CATEGORY_META.get(category, ("Station issue", "Inspect station health."))
        alert_text = format_alert_message(station_alias, title, trigger_detail, guidance)

        if active_id is not None:
            inc = conn.execute("SELECT * FROM incidents WHERE id = ?", (active_id,)).fetchone()
            if inc is not None and inc["closed_utc"] is None:
                should_send = False
                offline_flag = inc["offline_alert_sent"]
                if state == "offline" and not inc["offline_alert_sent"]:
                    should_send = True
                    offline_flag = 1
                elif state == "needs_attention" and inc["state"] != "needs_attention":
                    should_send = True

                conn.execute(
                    """
                    UPDATE incidents
                    SET state = ?, category = ?, summary = ?, healthy_streak_since_open = 0,
                        returned_healthy_utc = NULL, post_recovery_live_check_id = NULL,
                        offline_alert_sent = ?
                    WHERE id = ?
                    """,
                    (state, category, title, offline_flag, active_id),
                )
                return (active_id, alert_text if should_send else None)

        cursor = conn.execute(
            """
            INSERT INTO incidents
                (station_alias, opened_utc, category, state, summary, initial_alert_sent, offline_alert_sent)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (
                station_alias,
                iso_utc(now_utc),
                category,
                state,
                title,
                1 if state == "offline" else 0,
            ),
        )
        incident_id = int(cursor.lastrowid)
        return (incident_id, alert_text)

    def _try_close_incident(
        self,
        conn: sqlite3.Connection,
        station_alias: str,
        incident_id: int,
        now_utc: datetime,
    ) -> str | None:
        """Close incident only when >= 2 consecutive healthy checks AND post-recovery live check exist."""
        inc = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        station = conn.execute(
            "SELECT blocker_category, state FROM stations WHERE station_alias = ?",
            (station_alias,),
        ).fetchone()
        if inc is None or inc["closed_utc"] is not None or station is None:
            return None
        if station["blocker_category"] is not None or station["state"] != "healthy":
            return None
        if inc["healthy_streak_since_open"] < 2 or inc["post_recovery_live_check_id"] is None:
            return None

        now_iso = iso_utc(now_utc)
        conn.execute(
            """
            UPDATE incidents
            SET closed_utc = ?, closed_by_live_check_id = ?
            WHERE id = ?
            """,
            (now_iso, inc["post_recovery_live_check_id"], incident_id),
        )
        conn.execute(
            "UPDATE stations SET active_incident_id = NULL, updated_utc = ? WHERE station_alias = ?",
            (now_iso, station_alias),
        )
        return format_alert_message(
            station_alias,
            "Recovered",
            "Two healthy reports and live check verified",
            f"Incident #{incident_id} ({inc['summary']}) closed.",
        )

    def ingest_heartbeat(self, hb: HeartbeatRequest, received_utc: datetime | None = None) -> dict[str, Any]:
        now_utc = received_utc or utc_now()
        now_iso = iso_utc(now_utc)
        flags_dict = hb.component_flags.model_dump()
        alerts_to_send: list[tuple[str, str]] = []

        with self.db.transaction() as conn:
            station = self._ensure_station(conn, hb.station_alias, now_iso)
            server_maint = bool(station["maintenance"])
            is_maint = server_maint or hb.component_flags.maintenance

            active_incident_id = station["active_incident_id"]
            consec_bad = int(station["consecutive_bad_checks"])
            consec_healthy = int(station["consecutive_healthy_checks"])
            blocker = station["blocker_category"]

            if is_maint:
                new_state = "maintenance"
                eff_category = "maintenance"
                maint_by = station["maintenance_by"] or hb.operator_alias or "it"
                maint_reason = station["maintenance_reason"] or hb.maintenance_reason or "Host reported maintenance"
                maint_since = station["maintenance_since_utc"] or now_iso
                consec_bad = 0
                consec_healthy = 0
                self._record_minute_bucket(conn, hb.station_alias, now_utc, "maintenance")
                conn.execute(
                    """
                    UPDATE stations
                    SET phone_alias = COALESCE(?, phone_alias),
                        state = 'maintenance',
                        last_heartbeat_utc = ?,
                        last_component_flags_json = ?,
                        last_error_category = ?,
                        last_action_code = ?,
                        retries = ?,
                        consecutive_bad_checks = 0,
                        consecutive_healthy_checks = 0,
                        maintenance = 1,
                        maintenance_by = ?,
                        maintenance_reason = ?,
                        maintenance_since_utc = ?,
                        updated_utc = ?
                    WHERE station_alias = ?
                    """,
                    (
                        hb.phone_alias,
                        now_iso,
                        json.dumps(flags_dict, sort_keys=True),
                        hb.error_category,
                        hb.action_code,
                        hb.retries,
                        maint_by,
                        maint_reason,
                        maint_since,
                        now_iso,
                        hb.station_alias,
                    ),
                )
            else:
                classified_state, classified_cat = self._classify_flags(hb.component_flags)

                if blocker is not None:
                    new_state = "needs_attention"
                    eff_category = blocker
                else:
                    new_state = classified_state
                    eff_category = classified_cat

                self._record_minute_bucket(conn, hb.station_alias, now_utc, new_state)

                if new_state == "needs_attention":
                    consec_bad += 1
                    consec_healthy = 0
                    active_incident_id, alert_msg = self._open_or_update_incident(
                        conn,
                        station,
                        eff_category,
                        "needs_attention",
                        "Immediate attention trigger",
                        now_utc,
                    )
                    if alert_msg:
                        alerts_to_send.append(("incident", alert_msg))

                elif new_state == "recovering":
                    consec_bad += 1
                    consec_healthy = 0
                    if consec_bad >= 2:
                        active_incident_id, alert_msg = self._open_or_update_incident(
                            conn,
                            station,
                            eff_category,
                            "recovering",
                            "Two failed checks",
                            now_utc,
                        )
                        if alert_msg:
                            alerts_to_send.append(("incident", alert_msg))
                    elif active_incident_id is not None:
                        conn.execute(
                            """
                            UPDATE incidents
                            SET healthy_streak_since_open = 0,
                                returned_healthy_utc = NULL,
                                post_recovery_live_check_id = NULL
                            WHERE id = ? AND closed_utc IS NULL
                            """,
                            (active_incident_id,),
                        )

                else:  # healthy
                    consec_bad = 0
                    consec_healthy += 1
                    if active_incident_id is not None:
                        inc = conn.execute(
                            "SELECT * FROM incidents WHERE id = ? AND closed_utc IS NULL",
                            (active_incident_id,),
                        ).fetchone()
                        if inc is not None:
                            new_streak = int(inc["healthy_streak_since_open"]) + 1
                            ret_utc = inc["returned_healthy_utc"] or now_iso
                            conn.execute(
                                """
                                UPDATE incidents
                                SET healthy_streak_since_open = ?, returned_healthy_utc = ?
                                WHERE id = ?
                                """,
                                (new_streak, ret_utc, active_incident_id),
                            )

                conn.execute(
                    """
                    UPDATE stations
                    SET phone_alias = COALESCE(?, phone_alias),
                        state = ?,
                        last_heartbeat_utc = ?,
                        last_component_flags_json = ?,
                        last_error_category = ?,
                        last_action_code = ?,
                        retries = ?,
                        consecutive_bad_checks = ?,
                        consecutive_healthy_checks = ?,
                        active_incident_id = ?,
                        updated_utc = ?
                    WHERE station_alias = ?
                    """,
                    (
                        hb.phone_alias,
                        new_state,
                        now_iso,
                        json.dumps(flags_dict, sort_keys=True),
                        eff_category if eff_category != "none" else hb.error_category,
                        hb.action_code,
                        hb.retries,
                        consec_bad,
                        consec_healthy,
                        active_incident_id,
                        now_iso,
                        hb.station_alias,
                    ),
                )

                if new_state == "healthy" and active_incident_id is not None:
                    recovery_msg = self._try_close_incident(conn, hb.station_alias, active_incident_id, now_utc)
                    if recovery_msg:
                        alerts_to_send.append(("recovery", recovery_msg))

            self._log_event(
                conn,
                hb.station_alias,
                now_utc,
                new_state,
                flags_dict,
                hb.retries,
                eff_category if eff_category != "none" else hb.error_category,
                hb.action_code,
                hb.operator_alias,
            )

            updated = self._read_station_snapshot(conn, hb.station_alias)

        for kind, msg in alerts_to_send:
            self.notifier.send(hb.station_alias, kind, msg)

        return updated

    def evaluate_timeouts(self, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        """Periodic evaluator: detects Offline (2 missed reports), 10-min escalation, and 30d purge."""
        now_dt = now_utc or utc_now()
        now_iso = iso_utc(now_dt)
        actions: list[dict[str, Any]] = []
        alerts_to_send: list[tuple[str, str, str]] = []

        with self.db.transaction() as conn:
            stations = conn.execute("SELECT * FROM stations").fetchall()
            for st in stations:
                alias = st["station_alias"]
                if st["maintenance"]:
                    continue

                last_hb = parse_utc(st["last_heartbeat_utc"])
                if last_hb is not None:
                    elapsed = (now_dt - last_hb).total_seconds()
                    if elapsed >= self.settings.offline_threshold_seconds:
                        self._record_minute_bucket(conn, alias, now_dt, "offline")
                        incident_id, alert_msg = self._open_or_update_incident(
                            conn,
                            st,
                            "host_offline",
                            "offline",
                            "Two consecutive one-minute reports missing",
                            now_dt,
                        )
                        conn.execute(
                            """
                            UPDATE stations
                            SET state = 'offline',
                                last_error_category = 'host_offline',
                                consecutive_healthy_checks = 0,
                                active_incident_id = ?,
                                updated_utc = ?
                            WHERE station_alias = ?
                            """,
                            (incident_id, now_iso, alias),
                        )
                        if alert_msg:
                            self._log_event(
                                conn,
                                alias,
                                now_dt,
                                "offline",
                                None,
                                int(st["retries"]),
                                "host_offline",
                                "offline_detected",
                                None,
                            )
                            alerts_to_send.append((alias, "incident", alert_msg))
                            actions.append({"station_alias": alias, "event": "offline_alert", "incident_id": incident_id})

            # Escalate unacknowledged open incidents past 10 minutes
            open_incidents = conn.execute(
                """
                SELECT * FROM incidents
                WHERE closed_utc IS NULL AND acked_utc IS NULL AND escalated_utc IS NULL
                """
            ).fetchall()
            for inc in open_incidents:
                opened = parse_utc(inc["opened_utc"])
                if opened is None:
                    continue
                if (now_dt - opened).total_seconds() >= self.settings.escalation_seconds:
                    conn.execute(
                        "UPDATE incidents SET escalated_utc = ? WHERE id = ?",
                        (now_iso, inc["id"]),
                    )
                    esc_msg = format_alert_message(
                        inc["station_alias"],
                        f"ESCALATION ({self.settings.duty_owner_mention})",
                        f"Incident #{inc['id']} unacknowledged for 10+ minutes",
                        f"State: {inc['state']} ({inc['summary']}). Immediate duty owner review required.",
                    )
                    self._log_event(
                        conn,
                        inc["station_alias"],
                        now_dt,
                        inc["state"],
                        None,
                        0,
                        inc["category"],
                        "incident_escalated",
                        None,
                    )
                    alerts_to_send.append((inc["station_alias"], "escalation", esc_msg))
                    actions.append({"station_alias": inc["station_alias"], "event": "escalated", "incident_id": inc["id"]})

            # 30-day retention purge
            cutoff_dt = now_dt - timedelta(days=self.settings.retention_days)
            cutoff_iso = iso_utc(cutoff_dt)
            cutoff_epoch = minute_epoch_of(cutoff_dt)
            conn.execute("DELETE FROM events WHERE utc_time < ?", (cutoff_iso,))
            conn.execute("DELETE FROM minute_buckets WHERE minute_epoch < ?", (cutoff_epoch,))
            conn.execute("DELETE FROM incidents WHERE closed_utc IS NOT NULL AND closed_utc < ?", (cutoff_iso,))

        for alias, kind, msg in alerts_to_send:
            self.notifier.send(alias, kind, msg)

        return actions

    def acknowledge_incident(
        self,
        station_alias: str,
        operator_alias: str,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now_utc or utc_now()
        now_iso = iso_utc(now_dt)
        with self.db.transaction() as conn:
            station = self._ensure_station(conn, station_alias, now_iso)
            active_id = station["active_incident_id"]
            if active_id is None:
                raise LookupError(f"No open incident for station {station_alias}")
            conn.execute(
                """
                UPDATE incidents
                SET acked_utc = COALESCE(acked_utc, ?), acked_by = COALESCE(acked_by, ?)
                WHERE id = ? AND closed_utc IS NULL
                """,
                (now_iso, operator_alias, active_id),
            )
            self._log_event(
                conn,
                station_alias,
                now_dt,
                station["state"],
                None,
                int(station["retries"]),
                station["last_error_category"],
                "incident_acked",
                operator_alias,
            )
            return self._read_station_snapshot(conn, station_alias)

    def record_live_check(
        self,
        station_alias: str,
        operator_alias: str,
        time_to_control_sec: float,
        windows_locked_prior: bool,
        harmless_tap_ok: bool,
        clear_blocker: bool = False,
        notes_redacted: str = "",
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now_utc or utc_now()
        now_iso = iso_utc(now_dt)
        recovery_msg: str | None = None

        with self.db.transaction() as conn:
            station = self._ensure_station(conn, station_alias, now_iso)
            cur = conn.execute(
                """
                INSERT INTO live_checks
                    (station_alias, utc_time, operator_alias, time_to_control_sec, windows_locked_prior, harmless_tap_ok, notes_redacted)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    station_alias,
                    now_iso,
                    operator_alias,
                    time_to_control_sec,
                    1 if windows_locked_prior else 0,
                    1 if harmless_tap_ok else 0,
                    notes_redacted,
                ),
            )
            live_check_id = int(cur.lastrowid)

            if clear_blocker and station["blocker_category"] is not None:
                conn.execute(
                    """
                    UPDATE stations
                    SET blocker_category = NULL, blocker_reported_by = NULL, blocker_since_utc = NULL
                    WHERE station_alias = ?
                    """,
                    (station_alias,),
                )

            if harmless_tap_ok:
                conn.execute(
                    "UPDATE stations SET last_live_check_utc = ?, updated_utc = ? WHERE station_alias = ?",
                    (now_iso, now_iso, station_alias),
                )

            active_id = station["active_incident_id"]
            if active_id is not None and harmless_tap_ok:
                inc = conn.execute(
                    "SELECT * FROM incidents WHERE id = ? AND closed_utc IS NULL",
                    (active_id,),
                ).fetchone()
                refreshed = conn.execute(
                    "SELECT state, blocker_category FROM stations WHERE station_alias = ?",
                    (station_alias,),
                ).fetchone()
                if (
                    inc is not None
                    and refreshed is not None
                    and refreshed["blocker_category"] is None
                    and refreshed["state"] == "healthy"
                    and inc["returned_healthy_utc"] is not None
                ):
                    conn.execute(
                        "UPDATE incidents SET post_recovery_live_check_id = ? WHERE id = ?",
                        (live_check_id, active_id),
                    )
                    recovery_msg = self._try_close_incident(conn, station_alias, active_id, now_dt)

            self._log_event(
                conn,
                station_alias,
                now_dt,
                station["state"],
                None,
                int(station["retries"]),
                "none" if harmless_tap_ok else "live_check_failed",
                "live_check_recorded",
                operator_alias,
            )
            snapshot = self._read_station_snapshot(conn, station_alias)
            snapshot["recorded_live_check_id"] = live_check_id

        if recovery_msg:
            self.notifier.send(station_alias, "recovery", recovery_msg)

        return snapshot

    def report_attention(
        self,
        station_alias: str,
        category: str,
        operator_alias: str,
        action_code: str = "operator_report",
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now_utc or utc_now()
        now_iso = iso_utc(now_dt)
        alert_msg: str | None = None

        with self.db.transaction() as conn:
            station = self._ensure_station(conn, station_alias, now_iso)
            self._record_minute_bucket(conn, station_alias, now_dt, "needs_attention")
            incident_id, alert_msg = self._open_or_update_incident(
                conn,
                station,
                category,
                "needs_attention",
                f"Reported by {operator_alias}",
                now_dt,
            )
            conn.execute(
                """
                UPDATE stations
                SET state = 'needs_attention',
                    blocker_category = ?,
                    blocker_reported_by = ?,
                    blocker_since_utc = ?,
                    last_error_category = ?,
                    last_action_code = ?,
                    consecutive_healthy_checks = 0,
                    active_incident_id = ?,
                    updated_utc = ?
                WHERE station_alias = ?
                """,
                (
                    category,
                    operator_alias,
                    now_iso,
                    category,
                    action_code,
                    incident_id,
                    now_iso,
                    station_alias,
                ),
            )
            self._log_event(
                conn,
                station_alias,
                now_dt,
                "needs_attention",
                None,
                int(station["retries"]),
                category,
                action_code,
                operator_alias,
            )
            snapshot = self._read_station_snapshot(conn, station_alias)

        if alert_msg:
            self.notifier.send(station_alias, "incident", alert_msg)

        return snapshot

    def clear_attention(
        self,
        station_alias: str,
        operator_alias: str,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now_utc or utc_now()
        now_iso = iso_utc(now_dt)
        with self.db.transaction() as conn:
            station = self._ensure_station(conn, station_alias, now_iso)
            next_state = "maintenance" if station["maintenance"] else "recovering"
            conn.execute(
                """
                UPDATE stations
                SET blocker_category = NULL,
                    blocker_reported_by = NULL,
                    blocker_since_utc = NULL,
                    state = ?,
                    last_action_code = 'attention_cleared',
                    updated_utc = ?
                WHERE station_alias = ?
                """,
                (next_state, now_iso, station_alias),
            )
            self._log_event(
                conn,
                station_alias,
                now_dt,
                next_state,
                None,
                int(station["retries"]),
                "none",
                "attention_cleared",
                operator_alias,
            )
            return self._read_station_snapshot(conn, station_alias)

    def set_maintenance(
        self,
        station_alias: str,
        enabled: bool,
        operator_alias: str,
        reason: str = "",
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now_utc or utc_now()
        now_iso = iso_utc(now_dt)
        with self.db.transaction() as conn:
            station = self._ensure_station(conn, station_alias, now_iso)
            if enabled:
                self._record_minute_bucket(conn, station_alias, now_dt, "maintenance")
                conn.execute(
                    """
                    UPDATE stations
                    SET state = 'maintenance',
                        maintenance = 1,
                        maintenance_by = ?,
                        maintenance_reason = ?,
                        maintenance_since_utc = ?,
                        last_action_code = 'maintenance_enabled',
                        updated_utc = ?
                    WHERE station_alias = ?
                    """,
                    (operator_alias, reason or "IT maintenance", now_iso, now_iso, station_alias),
                )
                self._log_event(
                    conn,
                    station_alias,
                    now_dt,
                    "maintenance",
                    None,
                    int(station["retries"]),
                    "maintenance",
                    "maintenance_enabled",
                    operator_alias,
                )
            else:
                next_state = "needs_attention" if station["blocker_category"] else "recovering"
                conn.execute(
                    """
                    UPDATE stations
                    SET state = ?,
                        maintenance = 0,
                        maintenance_by = NULL,
                        maintenance_reason = NULL,
                        maintenance_since_utc = NULL,
                        last_action_code = 'maintenance_resumed',
                        updated_utc = ?
                    WHERE station_alias = ?
                    """,
                    (next_state, now_iso, station_alias),
                )
                self._log_event(
                    conn,
                    station_alias,
                    now_dt,
                    next_state,
                    None,
                    int(station["retries"]),
                    "none",
                    "maintenance_resumed",
                    operator_alias,
                )
            return self._read_station_snapshot(conn, station_alias)

    def _read_station_snapshot(self, conn: sqlite3.Connection, station_alias: str) -> dict[str, Any]:
        st = conn.execute("SELECT * FROM stations WHERE station_alias = ?", (station_alias,)).fetchone()
        if st is None:
            raise LookupError(f"Unknown station {station_alias}")
        active_inc = None
        if st["active_incident_id"] is not None:
            inc_row = conn.execute("SELECT * FROM incidents WHERE id = ?", (st["active_incident_id"],)).fetchone()
            if inc_row is not None:
                active_inc = dict(inc_row)
        flags = json.loads(st["last_component_flags_json"]) if st["last_component_flags_json"] else None
        return {
            "station_alias": st["station_alias"],
            "phone_alias": st["phone_alias"],
            "state": st["state"],
            "last_heartbeat_utc": st["last_heartbeat_utc"],
            "last_live_check_utc": st["last_live_check_utc"],
            "component_flags": flags,
            "last_error_category": st["last_error_category"],
            "last_action_code": st["last_action_code"],
            "retries": st["retries"],
            "consecutive_bad_checks": st["consecutive_bad_checks"],
            "consecutive_healthy_checks": st["consecutive_healthy_checks"],
            "blocker_category": st["blocker_category"],
            "blocker_reported_by": st["blocker_reported_by"],
            "blocker_since_utc": st["blocker_since_utc"],
            "maintenance": bool(st["maintenance"]),
            "maintenance_by": st["maintenance_by"],
            "maintenance_reason": st["maintenance_reason"],
            "maintenance_since_utc": st["maintenance_since_utc"],
            "awaiting_live_check": bool(active_inc is not None and st["state"] == "healthy"),
            "active_incident": active_inc,
            "updated_utc": st["updated_utc"],
        }

    def get_station(self, station_alias: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            return self._read_station_snapshot(conn, station_alias)

    def list_stations(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT station_alias FROM stations ORDER BY station_alias ASC").fetchall()
            return [self._read_station_snapshot(conn, row["station_alias"]) for row in rows]

    def list_incidents(self, station_alias: str, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM incidents
                WHERE station_alias = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (station_alias, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_events(self, station_alias: str, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE station_alias = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (station_alias, limit),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["component_flags"] = json.loads(d.pop("component_flags_json")) if d["component_flags_json"] else None
                result.append(d)
            return result
