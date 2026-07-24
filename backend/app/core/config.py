"""
app/core/config.py
Central settings loaded from environment / .env file.
"""
from __future__ import annotations

from functools import lru_cache
from typing import List, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ────────────────────────────────────────────────────────
    app_name: str = "Stock Broker Agent"
    app_env: Literal["development", "staging", "production"] = "development"
    secret_key: str = "dev-secret-key-change-in-production-min-32-chars"
    access_token_expire_minutes: int = 60 * 24
    debug: bool = True

    # ── Database ───────────────────────────────────────────────────────────
    database_url: str = "postgresql+asyncpg://postgres:password@localhost:5432/stock_agent"
    database_url_sync: str = "postgresql://postgres:password@localhost:5432/stock_agent"

    @field_validator("database_url", mode="before")
    @classmethod
    def fix_async_database_url(cls, v: str) -> str:
        """
        Auto-fix common DATABASE_URL mistakes:
          'postgresql://postgres+asyncpg:pass@host' (wrong)
          -> 'postgresql+asyncpg://postgres:pass@host' (correct)
        """
        if not isinstance(v, str):
            return v
        # Wrong pattern: driver appended to username instead of scheme
        if v.startswith("postgresql://postgres+asyncpg:"):
            v = v.replace(
                "postgresql://postgres+asyncpg:",
                "postgresql+asyncpg://postgres:",
                1,
            )
        # Plain postgresql:// without asyncpg driver
        elif v.startswith("postgresql://") and "+asyncpg" not in v:
            v = v.replace("postgresql://", "postgresql+asyncpg://", 1)
        # Heroku/Railway style
        elif v.startswith("postgres://"):
            v = v.replace("postgres://", "postgresql+asyncpg://", 1)
        return v

    # ── Redis / Celery ─────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    # ── Anthropic ──────────────────────────────────────────────────────────
    anthropic_api_key: str = ""
    claude_sonnet_model: str = "claude-sonnet-4-6"
    claude_haiku_model: str = "claude-haiku-4-5-20251001"
    anthropic_parse_model: str = "claude-sonnet-4-6"
    anthropic_signal_model: str = "claude-haiku-4-5-20251001"

    # ── Email (Resend) ─────────────────────────────────────────────────────
    resend_api_key: str = ""

    # ── Monitoring (Phase 5) ────────────────────────────────────────────────
    sentry_dsn: str = ""
    email_from_address: str = "signals@yourdomain.com"
    email_from_name: str = "Stock Broker Agent"
    email_enabled: bool = True
    app_base_url: str = "http://localhost:8000/api/v1"

    # ── Market Data ────────────────────────────────────────────────────────
    market_data_cache_ttl: int = 300
    market_cache_ttl_seconds: int = 300

    # ── Signal Generation ──────────────────────────────────────────────────
    signal_generation_hour: int = 9
    signal_generation_minute: int = 20
    signal_poll_interval_minutes: int = 15
    signal_min_confidence: float = 0.65
    signal_expiry_hours: int = 4

    # ── CORS ───────────────────────────────────────────────────────────────
    cors_origins: List[str] = ["http://localhost:3000", "http://localhost:8000"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors(cls, v):
        if isinstance(v, str):
            import json
            return json.loads(v)
        return v

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def app_secret_key(self) -> str:
        """Alias so both APP_SECRET_KEY and SECRET_KEY work."""
        return self.secret_key


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()