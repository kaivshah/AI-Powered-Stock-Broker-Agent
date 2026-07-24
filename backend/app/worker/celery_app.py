"""
app/worker/celery_app.py

Celery application + scheduled tasks for Phase 1.

Scheduled tasks (Celery Beat):
  - expire_pending_signals   — every 30 min, marks stale signals as expired
  - poll_market_signals      — every 15 min during market hours (IST 9:15–15:30)
    NOTE: poll_market_signals is a stub in Phase 1. It logs a heartbeat and
    is wired to the signal generator. Full per-user fan-out arrives in Phase 3
    when notifications are built.

Market hours check uses IST (UTC+5:30). Adjust MARKET_OPEN/CLOSE for US markets.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta

import structlog
from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

log = structlog.get_logger(__name__)

# ── Celery app ────────────────────────────────────────────────────────────────

celery_app = Celery(
    "stock_broker_agent",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,           # Re-queue on worker crash
    worker_prefetch_multiplier=1,  # Fair dispatch for long-running tasks
    beat_schedule={
        # Run every 30 minutes to expire stale signals
        "expire-pending-signals": {
            "task": "app.worker.celery_app.expire_pending_signals",
            "schedule": crontab(minute="*/30"),
        },
        # Poll during Indian market hours: Mon-Fri 9:15–15:30 IST (3:45–10:00 UTC)
        "poll-market-signals": {
            "task": "app.worker.celery_app.poll_market_signals",
            "schedule": crontab(
                minute=f"*/{settings.signal_poll_interval_minutes}",
                hour="3-9",          # 3:45–9:59 UTC = 9:15–15:29 IST
                day_of_week="1-5",   # Monday–Friday
            ),
        },
        # Daily digest: 16:00 IST = 10:30 UTC, Mon–Fri
        "send-daily-digests": {
            "task": "app.worker.celery_app.send_daily_digests",
            "schedule": crontab(hour="10", minute="30", day_of_week="1-5"),
        },
        # Phase 4: evaluate matured signal outcomes every 30 min, market hours
        "evaluate-signal-outcomes": {
            "task": "app.worker.celery_app.evaluate_signal_outcomes",
            "schedule": crontab(minute="*/30", hour="3-11", day_of_week="1-5"),
        },
        # Phase 4: recompute per-user agent weights + thresholds, once daily
        # 17:00 IST = 11:30 UTC, after market close and outcome evaluation
        "update-personalization": {
            "task": "app.worker.celery_app.update_personalization",
            "schedule": crontab(hour="11", minute="30", day_of_week="1-5"),
        },
        # Phase 5: retry failed notifications hourly
        "retry-dead-letter-notifications": {
            "task": "app.worker.celery_app.retry_dead_letter_notifications",
            "schedule": crontab(minute="0"),
        },
    },
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _is_market_hours_ist() -> bool:
    """Returns True if current UTC time falls within NSE trading hours."""
    now_utc = datetime.now(timezone.utc)
    # IST = UTC + 5:30
    ist_offset = timedelta(hours=5, minutes=30)
    now_ist = now_utc + ist_offset
    market_open  = now_ist.replace(hour=9,  minute=15, second=0, microsecond=0)
    market_close = now_ist.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= now_ist <= market_close and now_ist.weekday() < 5


def _run_async(coro):
    """Run an async coroutine from a sync Celery task."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── Tasks ─────────────────────────────────────────────────────────────────────

@celery_app.task(bind=True, name="app.worker.celery_app.expire_pending_signals", max_retries=3)
def expire_pending_signals(self):
    """
    Mark all signals past their expires_at timestamp as 'expired'.
    Also records a SignalOutcome with action_taken='expired' for evaluation.
    """
    async def _run():
        from sqlalchemy import select
        from app.core.database import AsyncSessionLocal
        from app.models.signal import Signal, SignalOutcome, SignalStatus, UserAction

        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db:
            try:
                # Find expired pending signals
                result = await db.execute(
                    select(Signal).where(
                        Signal.status == SignalStatus.pending,
                        Signal.expires_at <= now,
                    )
                )
                expired = result.scalars().all()

                count = 0
                for sig in expired:
                    sig.status = SignalStatus.expired
                    # Record auto-expiry outcome (for follow-through rate tracking)
                    existing = await db.execute(
                        select(SignalOutcome).where(SignalOutcome.signal_id == sig.id)
                    )
                    if not existing.scalar_one_or_none():
                        outcome = SignalOutcome(
                            signal_id=str(sig.id),
                            user_id=str(sig.user_id),
                            action_taken=UserAction.expired,
                        )
                        db.add(outcome)
                    count += 1

                await db.commit()
                log.info("signals_expired", count=count, run_at=now.isoformat())
                return {"expired": count}
            except Exception as exc:
                await db.rollback()
                log.error("expire_task_failed", error=str(exc))
                raise

    try:
        return _run_async(_run())
    except Exception as exc:
        log.error("expire_task_error", error=str(exc))
        raise self.retry(exc=exc, countdown=60)


@celery_app.task(bind=True, name="app.worker.celery_app.poll_market_signals", max_retries=2)
def poll_market_signals(self):
    """
    Phase 1 stub: heartbeat during market hours.
    Phase 3 will expand this to:
      1. Fetch all active snapshots
      2. Run signal generator per user
      3. Dispatch notifications
    """
    if not _is_market_hours_ist():
        log.debug("poll_skipped_outside_market_hours")
        return {"status": "skipped", "reason": "outside market hours"}

    log.info(
        "market_poll_heartbeat",
        time_utc=datetime.now(timezone.utc).isoformat(),
        message="Phase 3 will fan out signals to all users here",
    )
    return {"status": "ok", "phase": 1, "note": "notification fan-out added in Phase 3"}


@celery_app.task(bind=True, name="app.worker.celery_app.send_daily_digests", max_retries=2)
def send_daily_digests(self):
    """
    Phase 3: Send daily digest emails to all active users.
    Scheduled for 16:00 IST (10:30 UTC) — 30 min after market close.
    Fetches today's signals per user and dispatches digest email.
    """
    async def _run():
        from datetime import date
        from sqlalchemy import select
        from app.core.database import AsyncSessionLocal
        from app.models.user import User
        from app.models.signal import Signal
        from app.services.notifications.notification_router import NotificationRouter

        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        date_str = now.strftime("%A, %B %d %Y")
        router = NotificationRouter()
        total_sent = 0

        async with AsyncSessionLocal() as db:
            # Fetch all active users with email enabled
            users_result = await db.execute(
                select(User).where(
                    User.is_active == True,
                    User.email_notifications_enabled == True,
                    User.daily_digest_enabled == True,
                )
            )
            users = users_result.scalars().all()
            log.info("daily_digest_starting", user_count=len(users))

            for user in users:
                try:
                    signals_result = await db.execute(
                        select(Signal).where(
                            Signal.user_id   == user.id,
                            Signal.created_at >= today_start,
                        ).order_by(Signal.created_at.desc())
                    )
                    signals = signals_result.scalars().all()
                    ok = await router.dispatch_daily_digest(
                        user=user, signals=list(signals), date_str=date_str
                    )
                    if ok:
                        total_sent += 1
                except Exception as e:
                    log.error("daily_digest_user_failed",
                              user_id=str(user.id), error=str(e))

        log.info("daily_digest_complete", sent=total_sent, users=len(users))
        return {"sent": total_sent, "users": len(users)}

    try:
        return _run_async(_run())
    except Exception as exc:
        log.error("daily_digest_task_error", error=str(exc))
        raise self.retry(exc=exc, countdown=300)


@celery_app.task(bind=True, name="app.worker.celery_app.evaluate_signal_outcomes", max_retries=2)
def evaluate_signal_outcomes(self):
    """
    Phase 4: Evaluate matured signal outcomes.
    Fetches T+2d prices for traded signals, computes P&L vs baseline,
    writes SignalAccuracyLog rows for the personalization engine.
    """
    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.services.evaluation.outcome_tracker import evaluate_pending_outcomes

        async with AsyncSessionLocal() as db:
            try:
                result = await evaluate_pending_outcomes(db)
                await db.commit()
                log.info("evaluate_signal_outcomes_complete", **result)
                return result
            except Exception as exc:
                await db.rollback()
                log.error("evaluate_signal_outcomes_failed", error=str(exc))
                raise

    try:
        return _run_async(_run())
    except Exception as exc:
        log.error("evaluate_signal_outcomes_task_error", error=str(exc))
        raise self.retry(exc=exc, countdown=120)


@celery_app.task(bind=True, name="app.worker.celery_app.update_personalization", max_retries=2)
def update_personalization(self):
    """
    Phase 4: Recompute per-user agent weights and confidence thresholds.
    Runs once daily after outcome evaluation has had time to populate
    SignalAccuracyLog. Iterates all active users with enough evaluated
    signal history.
    """
    async def _run():
        from sqlalchemy import select
        from app.core.database import AsyncSessionLocal
        from app.models.user import User
        from app.services.evaluation.personalization import (
            update_user_weights,
            update_confidence_threshold,
        )

        updated_weights = 0
        updated_thresholds = 0

        async with AsyncSessionLocal() as db:
            users_result = await db.execute(select(User).where(User.is_active == True))
            users = users_result.scalars().all()
            log.info("update_personalization_starting", user_count=len(users))

            for user in users:
                try:
                    w_result = await update_user_weights(user.id, db)
                    if w_result.get("updated"):
                        updated_weights += 1

                    t_result = await update_confidence_threshold(user.id, db)
                    if t_result.get("updated"):
                        updated_thresholds += 1

                except Exception as e:
                    log.error("update_personalization_user_failed",
                              user_id=str(user.id), error=str(e))

            await db.commit()

        log.info(
            "update_personalization_complete",
            users=len(users),
            weights_updated=updated_weights,
            thresholds_updated=updated_thresholds,
        )
        return {
            "users": len(users),
            "weights_updated": updated_weights,
            "thresholds_updated": updated_thresholds,
        }

    try:
        return _run_async(_run())
    except Exception as exc:
        log.error("update_personalization_task_error", error=str(exc))
        raise self.retry(exc=exc, countdown=300)


@celery_app.task(bind=True, name="app.worker.celery_app.retry_dead_letter_notifications", max_retries=1)
def retry_dead_letter_notifications(self):
    """
    Phase 5: Retry notifications stuck in the dead-letter queue.
    Runs hourly. Exponential-ish backoff by retry_count (skips entries
    retried too recently). Entries exceeding max_retries are marked
    'abandoned' for manual review via GET /admin/dead-letters.
    """
    async def _run():
        from sqlalchemy import select
        from app.core.database import AsyncSessionLocal
        from app.models.notification_dlq import NotificationDeadLetter
        from app.services.notifications.email_service import EmailService

        now = datetime.now(timezone.utc)
        retried = delivered = abandoned = 0

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(NotificationDeadLetter).where(
                    NotificationDeadLetter.status.in_(["pending", "retrying"]),
                )
            )
            rows = result.scalars().all()
            email_svc = EmailService()

            for row in rows:
                # Backoff: wait at least retry_count * 15 minutes since last attempt
                if row.last_retry_at:
                    wait_minutes = row.retry_count * 15
                    elapsed = (now - row.last_retry_at).total_seconds() / 60
                    if elapsed < wait_minutes:
                        continue

                if row.retry_count >= row.max_retries:
                    row.status = "abandoned"
                    abandoned += 1
                    continue

                ok = await email_svc.send(
                    to=row.recipient_email, subject=row.subject, html=row.html_body
                )
                row.retry_count += 1
                row.last_retry_at = now

                if ok:
                    row.status = "delivered"
                    row.resolved_at = now
                    delivered += 1
                    log.info("dlq_retry_delivered", id=str(row.id), to=row.recipient_email)
                else:
                    row.status = "retrying"
                    retried += 1

            await db.commit()

        log.info("dlq_retry_complete", retried=retried, delivered=delivered, abandoned=abandoned)
        return {"retried": retried, "delivered": delivered, "abandoned": abandoned}

    try:
        return _run_async(_run())
    except Exception as exc:
        log.error("dlq_retry_task_error", error=str(exc))
        raise self.retry(exc=exc, countdown=300)
