"""
app/main.py

FastAPI application factory.
All routes, middleware, exception handlers, and startup hooks are wired here.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.logging import get_logger

log = get_logger(__name__)


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown hooks."""
    from app.core.monitoring import init_sentry
    init_sentry()
    log.info(
        "app_starting",
        app_name=settings.app_name,
        env=settings.app_env,
        debug=settings.debug,
    )
    yield
    log.info("app_shutting_down")


# ── App factory ───────────────────────────────────────────────────────────────

def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        description=(
            "AI-powered stock broker agent — upload your holdings, "
            "get BUY/HOLD/SELL signals with plain-English rationale, "
            "and track signal accuracy via Path A feedback."
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    # ── CORS ──────────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Exception handlers ────────────────────────────────────────────────
    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        log.warning(
            "app_error",
            status_code=exc.status_code,
            detail=exc.detail,
            path=request.url.path,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
        )

    @app.exception_handler(Exception)
    async def generic_error_handler(request: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_exception", error=str(exc), path=request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected error occurred. Please try again."},
        )

    # ── Routes ────────────────────────────────────────────────────────────
    from app.api.v1 import auth, holdings, signals, notifications, evaluation, admin

    app.include_router(auth.router,          prefix="/api/v1")
    app.include_router(holdings.router,      prefix="/api/v1")
    app.include_router(signals.router,       prefix="/api/v1")
    app.include_router(notifications.router, prefix="/api/v1")
    app.include_router(evaluation.router,    prefix="/api/v1")
    app.include_router(admin.router,         prefix="/api/v1")

    # ── Health check ──────────────────────────────────────────────────────
    @app.get("/health", tags=["system"])
    async def health():
        return {
            "status": "ok",
            "app": settings.app_name,
            "env": settings.app_env,
            "version": "1.0.0",
        }

    @app.get("/", tags=["system"])
    async def root():
        return {
            "message": f"Welcome to {settings.app_name}",
            "docs": "/docs",
            "health": "/health",
        }

    return app


app = create_app()