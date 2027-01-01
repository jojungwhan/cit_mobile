"""Comprehensive unit and integration tests for the CIT off-site monitor."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.notifier import TelegramOutboundNotifier
from app.schemas import ComponentFlags, HeartbeatRequest
from app.trial_report import build_trial_report, render_trial_markdown


def _make_settings(db_path: str = ":memory:") -> Settings:
    return Settings(
        database_path=db_path,
        station_tokens={"CIT-01": "st-secret-1", "CIT-02": "st-secret-2"},
        operator_tokens={"it-lead": "op-secret-it", "op-a": "op-secret-a"},
        telegram_bot_token="",
        telegram_chat_id="",
        duty_owner_mention="@cit_duty",
        offline_threshold_seconds=125,
        escalation_seconds=600,
        retention_days=30,
        evaluator_interval_seconds=15,
        ui_session_secret="test-ui-signing-secret-1234567890",
        ui_cookie_secure=False,
    )


def _hb_payload(
    station: str = "CIT-01",
    utc: datetime | None = None,
    **flag_overrides,
) -> dict:
    flags = {
        "rustdesk_service_ok": True,
        "user_signed_in": True,
        "workstation_locked": False,
        "usb_device_state": "authorized",
        "power_ok": True,
        "battery_level": 85,
        "mirror_running": True,
        "android_keyguard_locked": False,
        "concurrent_controllers": 1,
        "maintenance": False,
    }
    flags.update(flag_overrides)
    return {
        "station_alias": station,
        "phone_alias": "CIT-01-PHONE-A",
        "utc_time": (utc or datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)).isoformat(),
        "component_flags": flags,
        "retries": 0,
        "error_category": "none",
        "action_code": "heartbeat",
    }


def _hb_model(utc: datetime, **flag_overrides) -> HeartbeatRequest:
    return HeartbeatRequest.model_validate(_hb_payload(utc=utc, **flag_overrides))


def test_auth_and_strict_schema_rejects_sensitive_fields():
    app = create_app(settings=_make_settings(), enable_background_loop=False)
    with TestClient(app) as client:
        # Missing bearer token -> 401
        r = client.post("/api/v1/heartbeat", json=_hb_payload())
        assert r.status_code == 401

        # Cross-station token -> 401
        r = client.post(
            "/api/v1/heartbeat",
            json=_hb_payload(station="CIT-01"),
            headers={"Authorization": "Bearer st-secret-2"},
        )
        assert r.status_code == 401

        # Extra forbidden field (privacy guard: no screenshots/coordinates/PII) -> 422
        bad = _hb_payload()
        bad["screenshot_b64"] = "illegal"
        r = client.post(
            "/api/v1/heartbeat",
            json=bad,
            headers={"Authorization": "Bearer st-secret-1"},
        )
        assert r.status_code == 422

        # Valid heartbeat succeeds
        r = client.post(
            "/api/v1/heartbeat",
            json=_hb_payload(),
            headers={"Authorization": "Bearer st-secret-1"},
        )
        assert r.status_code == 200
        data = r.json()
        assert data["state"] == "healthy"
        assert data["last_heartbeat_utc"] is not None
        assert data["last_live_check_utc"] is None


def test_two_check_debounce_and_prd_alert_format():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    t0 = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    # 1 bad USB check -> recovering, 0 alerts
    s1 = engine.ingest_heartbeat(_hb_model(t0, usb_device_state="absent"), received_utc=t0)
    assert s1["state"] == "recovering"
    assert len(notifier.sent_history) == 0

    # Immediate recovery -> 0 alerts
    s2 = engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=1)), received_utc=t0 + timedelta(minutes=1))
    assert s2["state"] == "healthy"
    assert len(notifier.sent_history) == 0

    # 2 consecutive USB absent checks -> 1 alert matching PRD example
    engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=2), usb_device_state="absent"), received_utc=t0 + timedelta(minutes=2))
    assert len(notifier.sent_history) == 0
    engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=3), usb_device_state="absent"), received_utc=t0 + timedelta(minutes=3))
    assert len(notifier.sent_history) == 1
    alert = notifier.sent_history[0]
    assert alert.kind == "incident"
    assert "CIT-01  |  USB offline  |  Two failed checks" in alert.message
    assert "Telegram alerts are outbound only." in alert.message

    # 3rd bad check does NOT duplicate alert
    engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=4), usb_device_state="absent"), received_utc=t0 + timedelta(minutes=4))
    assert len(notifier.sent_history) == 1


def test_offline_detection_escalation_and_recovery_requires_live_check():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    t0 = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    engine.ingest_heartbeat(_hb_model(t0), received_utc=t0)
    # 60s elapsed -> still healthy
    engine.evaluate_timeouts(t0 + timedelta(seconds=60))
    assert engine.get_station("CIT-01")["state"] == "healthy"
    assert len(notifier.sent_history) == 0

    # 125s elapsed (before minute 3 -> satisfies T3) -> Offline + 1 alert
    t_off = t0 + timedelta(seconds=125)
    engine.evaluate_timeouts(t_off)
    st = engine.get_station("CIT-01")
    assert st["state"] == "offline"
    assert st["active_incident"] is not None
    assert len(notifier.sent_history) == 1
    assert notifier.sent_history[0].kind == "incident"

    # 9m59s after incident open -> no escalation yet
    engine.evaluate_timeouts(t_off + timedelta(seconds=599))
    assert len(notifier.sent_history) == 1

    # 10m00s unacknowledged -> 1 escalation alert to duty owner
    engine.evaluate_timeouts(t_off + timedelta(seconds=600))
    assert len(notifier.sent_history) == 2
    assert notifier.sent_history[1].kind == "escalation"
    assert "@cit_duty" in notifier.sent_history[1].message

    # Further ticks do not re-escalate
    engine.evaluate_timeouts(t_off + timedelta(seconds=720))
    assert len(notifier.sent_history) == 2

    # 2 consecutive healthy heartbeats -> STILL open until live check!
    t_rec1 = t_off + timedelta(minutes=13)
    t_rec2 = t_off + timedelta(minutes=14)
    engine.ingest_heartbeat(_hb_model(t_rec1), received_utc=t_rec1)
    s_rec2 = engine.ingest_heartbeat(_hb_model(t_rec2), received_utc=t_rec2)
    assert s_rec2["state"] == "healthy"
    assert s_rec2["awaiting_live_check"] is True
    assert s_rec2["active_incident"] is not None
    assert len(notifier.sent_history) == 2  # No recovery notice yet

    # Human live check closes incident and sends exactly 1 recovery notice
    s_closed = engine.record_live_check(
        station_alias="CIT-01",
        operator_alias="op-a",
        time_to_control_sec=21.5,
        windows_locked_prior=True,
        harmless_tap_ok=True,
        now_utc=t_rec2 + timedelta(seconds=20),
    )
    assert s_closed["active_incident"] is None
    assert s_closed["last_live_check_utc"] is not None
    assert len(notifier.sent_history) == 3
    assert notifier.sent_history[2].kind == "recovery"


def test_ack_prevents_escalation_and_reverse_live_check_order():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    t0 = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    engine.ingest_heartbeat(_hb_model(t0), received_utc=t0)
    t_off = t0 + timedelta(seconds=130)
    engine.evaluate_timeouts(t_off)
    assert len(notifier.sent_history) == 1

    # Ack at +3 minutes -> stops 10-minute escalation
    engine.acknowledge_incident("CIT-01", "it-lead", now_utc=t_off + timedelta(minutes=3))
    engine.evaluate_timeouts(t_off + timedelta(minutes=15))
    assert len(notifier.sent_history) == 1  # No escalation sent

    # Reverse order: healthy #1 -> live check -> healthy #2 closes incident
    t1 = t_off + timedelta(minutes=16)
    engine.ingest_heartbeat(_hb_model(t1), received_utc=t1)
    s_mid = engine.record_live_check("CIT-01", "op-a", 18.0, False, True, now_utc=t1 + timedelta(seconds=15))
    assert s_mid["active_incident"] is not None  # Still needs 2nd healthy heartbeat
    assert len(notifier.sent_history) == 1

    s_done = engine.ingest_heartbeat(_hb_model(t1 + timedelta(minutes=1)), received_utc=t1 + timedelta(minutes=1))
    assert s_done["active_incident"] is None
    assert len(notifier.sent_history) == 2
    assert notifier.sent_history[1].kind == "recovery"


def test_needs_attention_immediate_and_operator_blocker_persistence():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    t0 = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    # Device mismatch alerts immediately (no 2-check wait)
    st = engine.ingest_heartbeat(_hb_model(t0, usb_device_state="mismatch"), received_utc=t0)
    assert st["state"] == "needs_attention"
    assert len(notifier.sent_history) == 1

    # Operator flags android_lock; healthy heartbeats cannot clear blocker until cleared
    engine.report_attention("CIT-01", "android_lock", "op-a", now_utc=t0 + timedelta(minutes=1))
    st2 = engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=2)), received_utc=t0 + timedelta(minutes=2))
    assert st2["state"] == "needs_attention"
    assert st2["blocker_category"] == "android_lock"

    engine.clear_attention("CIT-01", "op-a", now_utc=t0 + timedelta(minutes=3))
    engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=4)), received_utc=t0 + timedelta(minutes=4))
    engine.ingest_heartbeat(_hb_model(t0 + timedelta(minutes=5)), received_utc=t0 + timedelta(minutes=5))
    s_final = engine.record_live_check("CIT-01", "op-a", 30.0, False, True, now_utc=t0 + timedelta(minutes=6))
    assert s_final["state"] == "healthy"
    assert s_final["active_incident"] is None


def test_maintenance_suppresses_offline_alerts_and_earns_no_healthy_credit():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    t0 = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    engine.ingest_heartbeat(_hb_model(t0), received_utc=t0)
    engine.set_maintenance("CIT-01", True, "it-lead", "Cable swap", now_utc=t0 + timedelta(minutes=1))
    engine.evaluate_timeouts(t0 + timedelta(minutes=30))
    assert engine.get_station("CIT-01")["state"] == "maintenance"
    assert len(notifier.sent_history) == 0


def test_72h_trial_ledger_deduplication_and_thresholds():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    start = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    # Seed 4,299 healthy minutes directly via minute_buckets, plus duplicate & degraded minute tests via ingest
    with engine.db.transaction() as conn:
        for m in range(2, 4300):  # 4,298 healthy minutes
            ep = int((start + timedelta(minutes=m)).timestamp())
            iso = (start + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                "INSERT INTO minute_buckets (station_alias, minute_epoch, status, report_count, first_seen_utc, last_seen_utc) "
                "VALUES ('CIT-01', ?, 'healthy', 1, ?, ?)",
                (ep, iso, iso),
            )

    # Minute 0: TWO duplicate healthy reports in same minute -> must count as ONLY 1 healthy interval (total = 4,299)
    engine.ingest_heartbeat(_hb_model(start + timedelta(seconds=5)), received_utc=start + timedelta(seconds=5))
    engine.ingest_heartbeat(_hb_model(start + timedelta(seconds=45)), received_utc=start + timedelta(seconds=45))

    # Minute 1: healthy followed by recovering in same minute -> degraded wins (0 healthy credit!)
    m1 = start + timedelta(minutes=1)
    engine.ingest_heartbeat(_hb_model(m1 + timedelta(seconds=5)), received_utc=m1 + timedelta(seconds=5))
    engine.ingest_heartbeat(_hb_model(m1 + timedelta(seconds=35), mirror_running=False), received_utc=m1 + timedelta(seconds=35))

    # Record 12 live checks every 6 hours, all <= 60s, including 1 locked-prior check
    for idx in range(1, 13):
        engine.record_live_check(
            station_alias="CIT-01",
            operator_alias="op-a",
            time_to_control_sec=20.0 + idx,
            windows_locked_prior=(idx == 6),
            harmless_tap_ok=True,
            now_utc=start + timedelta(hours=idx * 6) - timedelta(seconds=10),
        )

    end = start + timedelta(hours=72)
    report = build_trial_report(engine.db, "CIT-01", start_utc=start, end_utc=end)
    assert report["total_intervals"] == 4320
    assert report["healthy_intervals"] == 4299
    assert report["interval_breakdown"]["recovering"] == 1
    assert report["interval_breakdown"]["missing"] == 20
    assert report["health_pass"] is True
    assert report["live_checks_within_60s"] == 12
    assert report["has_windows_locked_interval_check"] is True
    assert report["live_checks_pass"] is True

    md = render_trial_markdown(report)
    assert "4299 / 4320" in md
    assert "12 / 12" in md


def test_retention_purge_deletes_records_older_than_30_days():
    notifier = TelegramOutboundNotifier("", "")
    app = create_app(settings=_make_settings(), notifier=notifier, enable_background_loop=False)
    engine = app.state.engine
    old_t = datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc)
    recent_t = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    engine.ingest_heartbeat(_hb_model(old_t), received_utc=old_t)
    engine.ingest_heartbeat(_hb_model(recent_t), received_utc=recent_t)
    engine.evaluate_timeouts(recent_t + timedelta(seconds=30))

    with engine.db.transaction() as conn:
        buckets = conn.execute("SELECT COUNT(*) AS c FROM minute_buckets").fetchone()["c"]
        events = conn.execute("SELECT COUNT(*) AS c FROM events").fetchone()["c"]
    assert buckets == 1
    assert events == 1


def test_protected_ui_login_and_dashboard():
    app = create_app(settings=_make_settings(), enable_background_loop=False)
    with TestClient(app) as client:
        # Unauthenticated redirects to login
        r = client.get("/ui", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/ui/login"

        # Seed a station heartbeat
        client.post(
            "/api/v1/heartbeat",
            json=_hb_payload(),
            headers={"Authorization": "Bearer st-secret-1"},
        )

        # Sign in via operator token
        r_login = client.post("/ui/login", data={"token": "op-secret-it"}, follow_redirects=False)
        assert r_login.status_code == 303
        assert "cit_monitor_session" in r_login.cookies

        # Dashboard renders separate heartbeat and live check sections
        r_dash = client.get("/ui")
        assert r_dash.status_code == 200
        assert "CIT-01" in r_dash.text
        assert "Last Host Heartbeat" in r_dash.text
        assert "Last Human Live Check" in r_dash.text
