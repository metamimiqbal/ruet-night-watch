"""Night Watch HTTP service (Phase 3: boundary, ordering, gap handling, replay)."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .coordinator import ProcessorFn, SessionManager
from .validation import ApiError, parse_body, validate_event


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def create_app(
    db_path: str | None = None,
    processor: ProcessorFn | None = None,
) -> FastAPI:
    resolved_db = db_path or os.environ.get("NIGHT_WATCH_DB", "night_watch.db")
    manager = SessionManager(resolved_db, processor=processor)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        try:
            yield
        finally:
            application.state.manager.close()

    application = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    application.state.manager = manager

    @application.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @application.post("/decide")
    async def decide(request: Request) -> JSONResponse:
        raw = await request.body()
        try:
            event = parse_body(raw)
            etype = validate_event(event)
            status, body = await request.app.state.manager.dispatch(event, etype)
            return JSONResponse(body, status_code=status)
        except ApiError as e:
            return _error(e.status, e.code)

    return application


app = create_app()
