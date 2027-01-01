#!/usr/bin/env python3
"""Lightweight operator/IT CLI for the CIT off-site station monitor.

Uses Python standard library only (zero third-party dependencies required on operator PCs).

Environment variables:
  CIT_MONITOR_URL     Base HTTPS URL (e.g. https://monitor.example.com)
  CIT_OPERATOR_TOKEN  Operator Bearer token
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def _request(
    base_url: str,
    token: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    expect_text: bool = False,
) -> Any:
    url = base_url.rstrip("/") + path
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return raw if expect_text else json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code}: {body}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"Connection error: {exc}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="CIT Remote Android Station Operator CLI")
    parser.add_argument("--url", default=os.environ.get("CIT_MONITOR_URL", ""), help="Monitor base URL")
    parser.add_argument("--token", default=os.environ.get("CIT_OPERATOR_TOKEN", ""), help="Operator Bearer token")

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Show station status (all stations if alias omitted)")
    p_status.add_argument("station", nargs="?", default=None)

    p_ack = sub.add_parser("ack", help="Acknowledge open incident to stop 10-minute escalation")
    p_ack.add_argument("station")
    p_ack.add_argument("--operator", required=True)

    p_live = sub.add_parser("live-check", help="Record a remote human live control check")
    p_live.add_argument("station")
    p_live.add_argument("--operator", required=True)
    p_live.add_argument("--seconds", type=float, required=True, help="Time to control in seconds")
    p_live.add_argument("--locked-prior", action="store_true", help="Windows was locked for prior interval")
    p_live.add_argument("--failed", action="store_true", help="Mark harmless tap as failed")
    p_live.add_argument("--clear-blocker", action="store_true", help="Clear open attention blocker")
    p_live.add_argument("--notes", default="", help="Short redacted note (no PII/secrets)")

    p_attn = sub.add_parser("attention", help="Report Needs attention blocker")
    p_attn.add_argument("station")
    p_attn.add_argument("--operator", required=True)
    p_attn.add_argument(
        "--category",
        required=True,
        choices=["android_lock", "black_screen", "meta_challenge", "other_blocker"],
    )

    p_clear = sub.add_parser("clear-attention", help="Clear operator-reported blocker")
    p_clear.add_argument("station")
    p_clear.add_argument("--operator", required=True)

    p_maint = sub.add_parser("maintenance", help="Enable or disable Maintenance state")
    p_maint.add_argument("station")
    p_maint.add_argument("mode", choices=["on", "off"])
    p_maint.add_argument("--operator", required=True)
    p_maint.add_argument("--reason", default="")

    p_report = sub.add_parser("trial-report", help="Export 72-hour trial evidence summary")
    p_report.add_argument("station")
    p_report.add_argument("--start", default=None, help="Start UTC ISO8601 (e.g. 2027-01-01T00:00:00Z)")
    p_report.add_argument("--end", default=None, help="End UTC ISO8601")
    p_report.add_argument("--format", choices=["json", "markdown"], default="markdown")

    args = parser.parse_args()
    if not args.url or not args.token:
        parser.error("Set CIT_MONITOR_URL and CIT_OPERATOR_TOKEN (or pass --url and --token).")

    if args.command == "status":
        path = f"/api/v1/stations/{args.station}" if args.station else "/api/v1/stations"
        res = _request(args.url, args.token, "GET", path)
        print(json.dumps(res, indent=2))
    elif args.command == "ack":
        res = _request(args.url, args.token, "POST", f"/api/v1/stations/{args.station}/ack", {"operator_alias": args.operator})
        print(json.dumps(res, indent=2))
    elif args.command == "live-check":
        res = _request(
            args.url,
            args.token,
            "POST",
            f"/api/v1/stations/{args.station}/live-check",
            {
                "operator_alias": args.operator,
                "time_to_control_sec": args.seconds,
                "windows_locked_prior": args.locked_prior,
                "harmless_tap_ok": not args.failed,
                "clear_blocker": args.clear_blocker,
                "notes_redacted": args.notes,
            },
        )
        print(json.dumps(res, indent=2))
    elif args.command == "attention":
        res = _request(
            args.url,
            args.token,
            "POST",
            f"/api/v1/stations/{args.station}/attention",
            {"operator_alias": args.operator, "category": args.category},
        )
        print(json.dumps(res, indent=2))
    elif args.command == "clear-attention":
        res = _request(
            args.url,
            args.token,
            "POST",
            f"/api/v1/stations/{args.station}/attention/clear",
            {"operator_alias": args.operator},
        )
        print(json.dumps(res, indent=2))
    elif args.command == "maintenance":
        res = _request(
            args.url,
            args.token,
            "POST",
            f"/api/v1/stations/{args.station}/maintenance",
            {"enabled": args.mode == "on", "operator_alias": args.operator, "reason": args.reason},
        )
        print(json.dumps(res, indent=2))
    elif args.command == "trial-report":
        params = {"format": args.format}
        if args.start:
            params["start_utc"] = args.start
        if args.end:
            params["end_utc"] = args.end
        qs = urllib.parse.urlencode(params)
        expect_text = args.format == "markdown"
        res = _request(args.url, args.token, "GET", f"/api/v1/stations/{args.station}/trial-report?{qs}", expect_text=expect_text)
        print(res if expect_text else json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
