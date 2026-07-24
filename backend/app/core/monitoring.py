"""
app/core/monitoring.py

Phase 5: Sentry error monitoring.
Safe no-op if SENTRY_DSN is not set (local dev doesn't need Sentry).
"""
from __future__ import annotations

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)


def init_sentry() -> bool:
    dsn = getattr(settings, "sentry_dsn", "")
    if not dsn:
        log.info("sentry_disabled_no_dsn")
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.celery import CeleryIntegration
        from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

        sentry_sdk.init(
            dsn=dsn,
            environment=settings.app_env,
            traces_sample_rate=0.1,
            profiles_sample_rate=0.1,
            integrations=[FastApiIntegration(), CeleryIntegration(), SqlalchemyIntegration()],
            send_default_pii=False,
        )
        log.info("sentry_initialized", environment=settings.app_env)
        return True
    except ImportError:
        log.warning("sentry_sdk_not_installed", hint="pip install sentry-sdk")
        return False
    except Exception as e:
        log.error("sentry_init_failed", error=str(e))
        return False