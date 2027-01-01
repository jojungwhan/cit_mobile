"""72-hour trial ledger (4,320 deduplicated 1-minute intervals & 12 live checks)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import Database
from app.state_machine import iso_utc, minute_epoch_of, utc_now


def build_trial_report(
    db: Database,
    station_alias: str,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
) -> dict[str, Any]:
    """Compute PRD Section 06B 72-hour health and live-check acceptance metrics."""
    end_dt = (end_utc or utc_now()).astimezone(timezone.utc)
    end_epoch = minute_epoch_of(end_dt)
    if start_utc is None:
        start_epoch = end_epoch - (4320 * 60)
        start_dt = datetime.fromtimestamp(start_epoch, tz=timezone.utc)
    else:
        start_dt = start_utc.astimezone(timezone.utc)
        start_epoch = minute_epoch_of(start_dt)

    if end_epoch <= start_epoch:
        raise ValueError("end_utc must be greater than start_utc by at least 1 minute")

    total_intervals = (end_epoch - start_epoch) // 60
    counts = {
        "healthy": 0,
        "recovering": 0,
        "needs_attention": 0,
        "offline": 0,
        "maintenance": 0,
        "missing": 0,
    }

    with db.transaction() as conn:
        rows = conn.execute(
            """
            SELECT minute_epoch, status, report_count
            FROM minute_buckets
            WHERE station_alias = ? AND minute_epoch >= ? AND minute_epoch < ?
            """,
            (station_alias, start_epoch, end_epoch),
        ).fetchall()
        bucket_map = {int(r["minute_epoch"]): r["status"] for r in rows}

        for i in range(total_intervals):
            ep = start_epoch + i * 60
            status = bucket_map.get(ep)
            if status is None:
                counts["missing"] += 1
            elif status in counts:
                counts[status] += 1
            else:
                counts["recovering"] += 1

        checks = conn.execute(
            """
            SELECT id, utc_time, operator_alias, time_to_control_sec, windows_locked_prior, harmless_tap_ok, notes_redacted
            FROM live_checks
            WHERE station_alias = ? AND utc_time >= ? AND utc_time <= ?
            ORDER BY utc_time ASC
            """,
            (station_alias, iso_utc(start_dt), iso_utc(end_dt)),
        ).fetchall()
        live_checks = [
            {
                "id": c["id"],
                "utc_time": c["utc_time"],
                "operator_alias": c["operator_alias"],
                "time_to_control_sec": round(float(c["time_to_control_sec"]), 2),
                "windows_locked_prior": bool(c["windows_locked_prior"]),
                "harmless_tap_ok": bool(c["harmless_tap_ok"]),
                "within_60s": bool(c["harmless_tap_ok"]) and float(c["time_to_control_sec"]) <= 60.0,
                "notes_redacted": c["notes_redacted"],
            }
            for c in checks
        ]

        incidents = conn.execute(
            """
            SELECT id, opened_utc, category, state, summary, acked_utc, escalated_utc, closed_utc
            FROM incidents
            WHERE station_alias = ? AND opened_utc >= ? AND opened_utc <= ?
            ORDER BY id ASC
            """,
            (station_alias, iso_utc(start_dt), iso_utc(end_dt)),
        ).fetchall()
        incident_list = [dict(i) for i in incidents]

    healthy_intervals = counts["healthy"]
    required_healthy = math.ceil(total_intervals * 0.995)
    health_pct = round((healthy_intervals / total_intervals) * 100.0, 3)
    checks_within_60s = sum(1 for c in live_checks if c["within_60s"])
    has_locked_interval = any(c["windows_locked_prior"] and c["within_60s"] for c in live_checks)

    return {
        "station_alias": station_alias,
        "window_start_utc": iso_utc(start_dt),
        "window_end_utc": iso_utc(datetime.fromtimestamp(end_epoch, tz=timezone.utc)),
        "total_intervals": total_intervals,
        "required_healthy_intervals": required_healthy,
        "healthy_intervals": healthy_intervals,
        "health_pct": health_pct,
        "health_pass": healthy_intervals >= required_healthy,
        "interval_breakdown": counts,
        "live_checks_total": len(live_checks),
        "live_checks_within_60s": checks_within_60s,
        "has_windows_locked_interval_check": has_locked_interval,
        "live_checks_pass": len(live_checks) >= 12 and checks_within_60s >= 12 and has_locked_interval,
        "live_checks": live_checks,
        "incidents_count": len(incident_list),
        "incidents": incident_list,
    }


def render_trial_markdown(report: dict[str, Any]) -> str:
    """Format trial metrics for Section 08 Pilot Decision Record."""
    readings = ", ".join(f"{c['time_to_control_sec']}s" for c in report["live_checks"]) or "none"
    b = report["interval_breakdown"]
    lines = [
        f"# 72-Hour Trial Evidence Summary — {report['station_alias']}",
        "",
        f"- **Window (UTC):** `{report['window_start_utc']}` to `{report['window_end_utc']}`",
        f"- **Healthy intervals:** `{report['healthy_intervals']} / {report['total_intervals']}` (`{report['health_pct']}%`, required ≥ `{report['required_healthy_intervals']}`) -> **{'PASS' if report['health_pass'] else 'FAIL'}**",
        f"- **Breakdown:** healthy={b['healthy']}, missing={b['missing']}, recovering={b['recovering']}, needs_attention={b['needs_attention']}, offline={b['offline']}, maintenance={b['maintenance']}",
        f"- **Live checks within 60 s:** `{report['live_checks_within_60s']} / {report['live_checks_total']}` (Windows-locked interval included: `{report['has_windows_locked_interval_check']}`) -> **{'PASS' if report['live_checks_pass'] else 'FAIL'}**",
        f"- **Time to control readings (order):** `{readings}`",
        f"- **Incidents in window:** `{report['incidents_count']}`",
    ]
    if report["incidents"]:
        lines.append("")
        lines.append("| Incident # | Opened UTC | Category | Acked UTC | Escalated UTC | Closed UTC |")
        lines.append("|---:|---|---|---|---|---|")
        for inc in report["incidents"]:
            lines.append(
                f"| {inc['id']} | {inc['opened_utc']} | {inc['category']} | "
                f"{inc['acked_utc'] or '-'} | {inc['escalated_utc'] or '-'} | {inc['closed_utc'] or 'OPEN'} |"
            )
    return "\n".join(lines) + "\n"
