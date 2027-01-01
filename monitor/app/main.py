"""FastAPI application factory and background timeout evaluator."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app.config import Settings
from app.db import Database
from app.notifier import Notifier, TelegramOutboundNotifier
from app.routes_api import router as api_router
from app.routes_ui import router as ui_router
from app.state_machine import StationMonitorEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("cit.monitor")


def create_app(
    settings: Settings | None = None,
    notifier: Notifier | None = None,
    enable_background_loop: bool = True,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    db = Database(cfg.database_path)
    notif = notifier or TelegramOutboundNotifier(cfg.telegram_bot_token, cfg.telegram_chat_id)
    engine = StationMonitorEngine(db=db, settings=cfg, notifier=notif)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = asyncio.Event()
        task: asyncio.Task | None = None

        async def _evaluator_loop() -> None:
            while not stop_event.is_set():
                try:
                    engine.evaluate_timeouts()
                except Exception:
                    logger.exception("Error during periodic station evaluation")
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=cfg.evaluator_interval_seconds)
                except asyncio.TimeoutError:
                    continue

        if enable_background_loop:
            task = asyncio.create_task(_evaluator_loop())
        try:
            yield
        finally:
            stop_event.set()
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            db.close()

    app = FastAPI(
        title="CIT Remote Android Station Monitor",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.notifier = notif
    app.state.engine = engine

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse(url="/ui")

    app.include_router(api_router)
    app.include_router(ui_router)
    return app


app = create_app()
