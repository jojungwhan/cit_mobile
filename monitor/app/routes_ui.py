"""Minimal token-protected status & operator action web view (/ui)."""

from __future__ import annotations

import html
from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.auth import (
    UI_COOKIE_NAME,
    resolve_operator_from_token,
    sign_ui_cookie,
    verify_ui_cookie,
)
from app.state_machine import StationMonitorEngine

router = APIRouter(prefix="/ui", tags=["ui"])

STATE_COLORS = {
    "healthy": "#166534",
    "recovering": "#9a3412",
    "needs_attention": "#991b1b",
    "offline": "#7f1d1d",
    "maintenance": "#1e3a8a",
}


def _page_shell(title: str, body: str) -> HTMLResponse:
    content = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px auto; max-width: 960px; padding: 0 16px; color: #111827; background: #f9fafb; }}
    header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #d1d5db; padding-bottom: 12px; margin-bottom: 20px; }}
    .card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 16px; margin-bottom: 16px; }}
    .badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; color: #fff; font-weight: 600; font-size: 0.85rem; text-transform: uppercase; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 12px 0; }}
    .kv {{ background: #f3f4f6; padding: 10px; border-radius: 6px; font-size: 0.9rem; }}
    .kv strong {{ display: block; font-size: 0.75rem; text-transform: uppercase; color: #4b5563; }}
    form.inline {{ display: inline-flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 6px 0; }}
    input, select, button {{ padding: 6px 10px; border-radius: 5px; border: 1px solid #d1d5db; font-size: 0.9rem; }}
    button {{ background: #111827; color: #fff; border-color: #111827; cursor: pointer; }}
    button.secondary {{ background: #fff; color: #111827; }}
    .warn {{ background: #fef2f2; border-left: 4px solid #dc2626; padding: 10px; margin: 10px 0; }}
    .muted {{ color: #6b7280; font-size: 0.85rem; }}
  </style>
</head>
<body>
{body}
</body>
</html>"""
    return HTMLResponse(content=content)


def _current_operator(request: Request) -> str | None:
    return verify_ui_cookie(request.cookies.get(UI_COOKIE_NAME), request.app.state.settings)


@router.get("/login", response_class=HTMLResponse)
def login_page(error: str = "") -> HTMLResponse:
    err_html = f'<div class="warn">{html.escape(error)}</div>' if error else ""
    body = f"""
    <header><h1>CIT Station Monitor — Sign In</h1></header>
    <div class="card">
      {err_html}
      <p>Enter your assigned operator token to view station status and record actions.</p>
      <form method="post" action="/ui/login" class="inline">
        <input type="password" name="token" placeholder="Operator token" required style="min-width: 280px;" />
        <button type="submit">Sign In</button>
      </form>
      <p class="muted">Telegram alerts are outbound only. Use this page or <code>citctl.py</code> to acknowledge alerts and log live checks.</p>
    </div>
    """
    return _page_shell("CIT Station Monitor — Sign In", body)


@router.post("/login")
def login_submit(request: Request, token: str = Form(...)):
    settings = request.app.state.settings
    alias = resolve_operator_from_token(token.strip(), settings)
    if alias is None:
        return RedirectResponse(url="/ui/login?error=Invalid+operator+token", status_code=status.HTTP_303_SEE_OTHER)
    resp = RedirectResponse(url="/ui", status_code=status.HTTP_303_SEE_OTHER)
    resp.set_cookie(
        key=UI_COOKIE_NAME,
        value=sign_ui_cookie(alias, settings),
        httponly=True,
        samesite="strict",
        secure=settings.ui_cookie_secure,
    )
    return resp


@router.post("/logout")
def logout_submit():
    resp = RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(UI_COOKIE_NAME)
    return resp


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request):
    op = _current_operator(request)
    if op is None:
        return RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)

    engine: StationMonitorEngine = request.app.state.engine
    stations = engine.list_stations()
    cards: list[str] = []

    if not stations:
        cards.append('<div class="card"><p class="muted">No stations have reported yet.</p></div>')

    for st in stations:
        alias = html.escape(st["station_alias"])
        state = st["state"]
        color = STATE_COLORS.get(state, "#374151")
        inc = st["active_incident"]
        flags = st["component_flags"] or {}
        inc_html = ""
        if inc is not None:
            inc_html = f"""
            <div class="warn">
              <strong>Open Incident #{inc['id']}:</strong> {html.escape(inc['summary'])}
              (opened {html.escape(inc['opened_utc'])},
              acked: {html.escape(inc['acked_utc'] or 'NO')},
              healthy streak: {inc['healthy_streak_since_open']}/2,
              awaiting live check: {'YES' if st['awaiting_live_check'] else 'NO'})
              <form method="post" action="/ui/stations/{alias}/ack" class="inline" style="margin-left: 10px;">
                <button type="submit">Acknowledge</button>
              </form>
            </div>
            """

        maint_note = ""
        if st["maintenance"]:
            maint_note = (
                f'<p><strong>Maintenance:</strong> paused by {html.escape(str(st["maintenance_by"] or "-"))} '
                f'— {html.escape(str(st["maintenance_reason"] or "-"))} '
                f'(since {html.escape(str(st["maintenance_since_utc"] or "-"))})</p>'
            )

        cards.append(f"""
        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <h2 style="margin:0;">{alias} <span class="muted">({html.escape(str(st['phone_alias'] or 'unpaired'))})</span></h2>
            <span class="badge" style="background:{color};">{html.escape(state)}</span>
          </div>
          {inc_html}
          {maint_note}
          <div class="grid">
            <div class="kv"><strong>Last Host Heartbeat (UTC)</strong>{html.escape(str(st['last_heartbeat_utc'] or 'never'))}</div>
            <div class="kv"><strong>Last Human Live Check (UTC)</strong>{html.escape(str(st['last_live_check_utc'] or 'never'))}</div>
            <div class="kv"><strong>USB / Power / Mirror</strong>{html.escape(str(flags.get('usb_device_state', '-')))} / power={html.escape(str(flags.get('power_ok', '-')))} ({html.escape(str(flags.get('battery_level', '-')))}%) / mirror={html.escape(str(flags.get('mirror_running', '-')))}</div>
            <div class="kv"><strong>RustDesk / Signed-In / Retries</strong>rd={html.escape(str(flags.get('rustdesk_service_ok', '-')))} / user={html.escape(str(flags.get('user_signed_in', '-')))} / retries={st['retries']}</div>
          </div>

          <h3>Record Live Control Check</h3>
          <form method="post" action="/ui/stations/{alias}/live-check" class="inline">
            <input type="number" step="0.1" min="0" name="time_to_control_sec" placeholder="Seconds to control" required />
            <label><input type="checkbox" name="windows_locked_prior" value="true" /> Locked prior</label>
            <label><input type="checkbox" name="clear_blocker" value="true" /> Clear blocker</label>
            <input type="text" name="notes_redacted" placeholder="Short redacted note" maxlength="160" />
            <button type="submit">Log Live Check</button>
          </form>

          <h3>Report / Clear Needs Attention</h3>
          <form method="post" action="/ui/stations/{alias}/attention" class="inline">
            <select name="category">
              <option value="android_lock">android_lock</option>
              <option value="black_screen">black_screen</option>
              <option value="meta_challenge">meta_challenge</option>
              <option value="other_blocker">other_blocker</option>
            </select>
            <button type="submit">Flag Needs Attention</button>
          </form>
          <form method="post" action="/ui/stations/{alias}/attention/clear" class="inline">
            <button type="submit" class="secondary">Clear Blocker</button>
          </form>

          <h3>Maintenance Control (R9)</h3>
          <form method="post" action="/ui/stations/{alias}/maintenance" class="inline">
            <input type="hidden" name="enabled" value="{'false' if st['maintenance'] else 'true'}" />
            <input type="text" name="reason" placeholder="Reason (required to pause)" maxlength="140" />
            <button type="submit" class="secondary">{'Resume Station' if st['maintenance'] else 'Pause (Maintenance)'}</button>
          </form>

          <p class="muted" style="margin-top:12px;">
            <a href="/api/v1/stations/{alias}/trial-report?format=markdown">Download 72-Hour Trial Markdown Report</a>
          </p>
        </div>
        """)

    body = f"""
    <header>
      <div>
        <h1 style="margin:0;">CIT Station Monitor</h1>
        <span class="muted">Signed in as <strong>{html.escape(op)}</strong> | Telegram alerts are outbound only</span>
      </div>
      <form method="post" action="/ui/logout"><button type="submit" class="secondary">Sign Out</button></form>
    </header>
    {''.join(cards)}
    """
    return _page_shell("CIT Station Monitor", body)


@router.post("/stations/{station_alias}/ack")
def ui_ack(station_alias: str, request: Request):
    op = _current_operator(request)
    if op is None:
        return RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    try:
        request.app.state.engine.acknowledge_incident(station_alias, op)
    except LookupError:
        pass
    return RedirectResponse(url="/ui", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/stations/{station_alias}/live-check")
def ui_live_check(
    station_alias: str,
    request: Request,
    time_to_control_sec: float = Form(...),
    windows_locked_prior: bool = Form(default=False),
    clear_blocker: bool = Form(default=False),
    notes_redacted: str = Form(default=""),
):
    op = _current_operator(request)
    if op is None:
        return RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    request.app.state.engine.record_live_check(
        station_alias=station_alias,
        operator_alias=op,
        time_to_control_sec=time_to_control_sec,
        windows_locked_prior=windows_locked_prior,
        harmless_tap_ok=True,
        clear_blocker=clear_blocker,
        notes_redacted=notes_redacted[:160],
    )
    return RedirectResponse(url="/ui", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/stations/{station_alias}/attention")
def ui_attention(station_alias: str, request: Request, category: str = Form(...)):
    op = _current_operator(request)
    if op is None:
        return RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    request.app.state.engine.report_attention(
        station_alias=station_alias,
        category=category,
        operator_alias=op,
    )
    return RedirectResponse(url="/ui", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/stations/{station_alias}/attention/clear")
def ui_clear_attention(station_alias: str, request: Request):
    op = _current_operator(request)
    if op is None:
        return RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    request.app.state.engine.clear_attention(station_alias=station_alias, operator_alias=op)
    return RedirectResponse(url="/ui", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/stations/{station_alias}/maintenance")
def ui_maintenance(
    station_alias: str,
    request: Request,
    enabled: bool = Form(...),
    reason: str = Form(default=""),
):
    op = _current_operator(request)
    if op is None:
        return RedirectResponse(url="/ui/login", status_code=status.HTTP_303_SEE_OTHER)
    request.app.state.engine.set_maintenance(
        station_alias=station_alias,
        enabled=enabled,
        operator_alias=op,
        reason=reason[:160],
    )
    return RedirectResponse(url="/ui", status_code=status.HTTP_303_SEE_OTHER)
