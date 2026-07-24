"""
app/core/rate_limit.py

Phase 5: Lightweight Redis-backed rate limiting via FastAPI dependencies.

Implemented as plain closure functions (not class instances with __call__).
This is the most universally-supported FastAPI dependency pattern -- some
FastAPI/Starlette version combinations do not introspect a class instance's
__call__ signature identically to a real function, which can cause FastAPI
to misidentify the `request: Request` parameter as a required body field
instead of the special injected Request object. A plain closure function
sidesteps that ambiguity entirely.

We also do NOT use slowapi's @limiter.limit(...) decorator: wrapping a
route that has a Pydantic request body with a decorator can corrupt
FastAPI's body-parameter introspection in some version combinations,
producing spurious 422 errors unrelated to the actual client request.
A Depends()-based limiter never touches the route's own signature.
"""
from __future__ import annotations

from typing import Callable

from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)

_redis = None


async def _get_redis():
    """Lazily create a shared Redis client for rate-limit counters."""
    global _redis
    if _redis is None:
        import redis.asyncio as aioredis
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def _client_key(request: Request) -> str:
    """
    Prefer the authenticated user's ID (from the Bearer token) so limits
    are per-account. Falls back to client IP for unauthenticated routes
    like /auth/login and /auth/register.
    """
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        token = auth.removeprefix("Bearer ").strip()
        try:
            from app.core.security import decode_access_token
            payload = decode_access_token(token)
            if payload and payload.get("sub"):
                return f"user:{payload['sub']}"
        except Exception:
            pass
    client_ip = request.client.host if request.client else "unknown"
    return f"ip:{client_ip}"


def make_rate_limiter(times: int, seconds: int, scope: str) -> Callable:
    """
    Factory returning a plain async dependency function -- NOT a class
    instance. FastAPI introspects this exactly like any other dependency
    function it already handles correctly throughout the app (get_db,
    get_current_user, etc.), so there is no special-case ambiguity around
    the `request: Request` parameter.

    Usage:
        rate_limit_auth_login = make_rate_limiter(times=10, seconds=60, scope="auth_login")

        @router.post("/login", dependencies=[Depends(rate_limit_auth_login)])
        async def login(payload: UserLogin, db: AsyncSession = Depends(get_db)):
            ...

    Fails OPEN if Redis is unreachable (an infra hiccup should never
    block legitimate traffic).
    """

    async def limiter(request: Request) -> None:
        try:
            redis = await _get_redis()
            key = f"ratelimit:{scope}:{_client_key(request)}"
            current = await redis.incr(key)
            if current == 1:
                await redis.expire(key, seconds)
            if current > times:
                ttl = await redis.ttl(key)
                retry_after = max(ttl, 1)
                log.warning(
                    "rate_limit_exceeded",
                    scope=scope,
                    key=key,
                    current=current,
                    limit=times,
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        f"Rate limit exceeded: {times} requests per "
                        f"{seconds}s. Try again in {retry_after}s."
                    ),
                    headers={"Retry-After": str(retry_after)},
                )
        except HTTPException:
            raise
        except Exception as e:
            log.warning("rate_limit_check_failed_failing_open", error=str(e))
            return

    return limiter


# ── Named limiter dependencies — attach via dependencies=[Depends(...)] ───────
rate_limit_auth_login        = make_rate_limiter(times=10, seconds=60,   scope="auth_login")
rate_limit_auth_register     = make_rate_limiter(times=5,  seconds=3600, scope="auth_register")
rate_limit_holdings_upload   = make_rate_limiter(times=20, seconds=3600, scope="holdings_upload")
rate_limit_signal_generate   = make_rate_limiter(times=15, seconds=3600, scope="signal_generate")
rate_limit_notification_test = make_rate_limiter(times=5,  seconds=3600, scope="notification_test")