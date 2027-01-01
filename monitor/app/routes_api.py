"""Authenticated JSON API routes for station heartbeats and operator actions."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.auth import require_operator, verify_station_token
from app.schemas import (
    AckRequest,
    AttentionRequest,
    ClearAttentionRequest,
    HeartbeatRequest,
    LiveCheckRequest,
    MaintenanceRequest,
)
from app.state_machine import StationMonitorEngine, parse_utc
from app.trial_report import build_trial_report, render_trial_markdown

router = APIRouter(prefix="/api/v1", tags=["api"])


def _engine(request: Request) -> StationMonitorEngine:
    return request.app.state.engine


@router.post("/heartbeat")
def post_heartbeat(hb: HeartbeatRequest, request: Request) -> dict:
    verify_station_token(request, hb.station_alias, request.app.state.settings)
    return _engine(request).ingest_heartbeat(hb)


@router.get("/stations")
def list_stations(request: Request, _op: str = Depends(require_operator)) -> dict:
    return {"stations": _engine(request).list_stations()}


@router.get("/stations/{station_alias}")
def get_station(station_alias: str, request: Request, _op: str = Depends(require_operator)) -> dict:
    try:
        return _engine(request).get_station(station_alias)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/stations/{station_alias}/incidents")
def get_incidents(
    station_alias: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    _op: str = Depends(require_operator),
) -> dict:
    return {"incidents": _engine(request).list_incidents(station_alias, limit=limit)}


@router.get("/stations/{station_alias}/events")
def get_events(
    station_alias: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    _op: str = Depends(require_operator),
) -> dict:
    return {"events": _engine(request).list_events(station_alias, limit=limit)}


@router.post("/stations/{station_alias}/ack")
def post_ack(
    station_alias: str,
    body: AckRequest,
    request: Request,
    _op: str = Depends(require_operator),
) -> dict:
    try:
        return _engine(request).acknowledge_incident(station_alias, body.operator_alias)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/stations/{station_alias}/live-check")
def post_live_check(
    station_alias: str,
    body: LiveCheckRequest,
    request: Request,
    _op: str = Depends(require_operator),
) -> dict:
    return _engine(request).record_live_check(
        station_alias=station_alias,
        operator_alias=body.operator_alias,
        time_to_control_sec=body.time_to_control_sec,
        windows_locked_prior=body.windows_locked_prior,
        harmless_tap_ok=body.harmless_tap_ok,
        clear_blocker=body.clear_blocker,
        notes_redacted=body.notes_redacted,
    )


@router.post("/stations/{station_alias}/attention")
def post_attention(
    station_alias: str,
    body: AttentionRequest,
    request: Request,
    _op: str = Depends(require_operator),
) -> dict:
    return _engine(request).report_attention(
        station_alias=station_alias,
        category=body.category,
        operator_alias=body.operator_alias,
        action_code=body.action_code,
    )


@router.post("/stations/{station_alias}/attention/clear")
def post_clear_attention(
    station_alias: str,
    body: ClearAttentionRequest,
    request: Request,
    _op: str = Depends(require_operator),
) -> dict:
    return _engine(request).clear_attention(
        station_alias=station_alias,
        operator_alias=body.operator_alias,
    )


@router.post("/stations/{station_alias}/maintenance")
def post_maintenance(
    station_alias: str,
    body: MaintenanceRequest,
    request: Request,
    _op: str = Depends(require_operator),
) -> dict:
    return _engine(request).set_maintenance(
        station_alias=station_alias,
        enabled=body.enabled,
        operator_alias=body.operator_alias,
        reason=body.reason,
    )


@router.get("/stations/{station_alias}/trial-report")
def get_trial_report(
    station_alias: str,
    request: Request,
    start_utc: Optional[str] = Query(default=None),
    end_utc: Optional[str] = Query(default=None),
    fmt: Literal["json", "markdown"] = Query(default="json", alias="format"),
    _op: str = Depends(require_operator),
):
    try:
        start_dt: datetime | None = parse_utc(start_utc) if start_utc else None
        end_dt: datetime | None = parse_utc(end_utc) if end_utc else None
        report = build_trial_report(
            _engine(request).db,
            station_alias=station_alias,
            start_utc=start_dt,
            end_utc=end_dt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if fmt == "markdown":
        return PlainTextResponse(render_trial_markdown(report), media_type="text/markdown")
    return report
