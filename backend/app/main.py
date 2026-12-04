"""Verity QA API.

Local-first by default: SQLite in the data directory, an in-process browser
worker, and no authentication (single local owner). See README for what must be
added before exposing this beyond localhost.
"""

from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.ai.router import seed_routes
from app.api.routers import (
    artifacts,
    findings,
    funnel,
    projects,
    reports,
    requirements,
    runs,
    seo,
    test_cases,
    visual,
)
from app.api.routers import (
    settings as settings_router,
)
from app.browser.runner import WORKER, reap_abandoned_jobs
from app.config import get_settings
from app.db import create_all, session_scope
from app.errors import register_error_handlers
from app.logging_setup import setup_logging

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = get_settings()
    setup_logging(config.log_level)
    config.ensure_dirs()
    create_all()
    with session_scope() as session:
        seed_routes(session)
    # Nothing in the in-memory queue survived the last shutdown.
    reap_abandoned_jobs()
    # Start on the loop that serves requests: enqueue happens on threadpool
    # threads, which cannot create the task or wake the queue themselves.
    WORKER.start()
    try:
        yield
    finally:
        await WORKER.stop()


def create_app() -> FastAPI:
    config = get_settings()
    app = FastAPI(
        title="Verity QA",
        version="0.1.0",
        description="Local-first AI-assisted QA platform.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # A hosted instance drives a real browser and stores real evidence, so it
    # must not answer strangers. Unset locally, where the owner is the only user.
    @app.middleware("http")
    async def require_api_token(request: Request, call_next):  # type: ignore[no-untyped-def]
        token = config.api_token
        if token and request.method != "OPTIONS" and request.url.path.startswith(API_PREFIX):
            header = request.headers.get("authorization", "")
            sent = header[7:].strip() if header[:7].lower() == "bearer " else ""
            # Image and export URLs are plain links and cannot carry a header.
            sent = sent or request.query_params.get("access_token", "")
            if not secrets.compare_digest(sent, token):
                return JSONResponse(
                    status_code=401,
                    content={"error": {
                        "code": "UNAUTHORIZED",
                        "message": "This Verity QA server requires an access token.",
                        "details": [],
                    }},
                )
        return await call_next(request)

    register_error_handlers(app)

    for module in (projects, requirements, test_cases, runs, findings, visual, reports,
                   settings_router, artifacts, seo, funnel):
        app.include_router(module.router, prefix=API_PREFIX)

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app_env": config.app_env,
            "providers_configured": [
                name for name in ("gemini", "nvidia", "groq", "openrouter")
                if config.provider_key(name)
            ],
            "worker": WORKER.status(),
        }

    return app


app = create_app()
