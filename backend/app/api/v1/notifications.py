"""
app/api/v1/notifications.py

Notification preference management + manual triggers.

GET  /notifications/preferences         — get current user prefs
PUT  /notifications/preferences         — update prefs
POST /notifications/test                — send a test email immediately
POST /notifications/digest              — manually trigger daily digest
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.signal import Signal, SignalStatus
from app.models.user import User
from app.services.notifications.email_service import EmailService
from app.services.notifications.email_templates import render_signal_alert, render_daily_digest
from app.services.notifications.notification_router import NotificationRouter

log = get_logger(__name__)
router = APIRouter(prefix="/notifications", tags=["notifications"])


# ── Schemas ───────────────────────────────────────────────────────────────────

class NotificationPrefs(BaseModel):
    email_notifications_enabled: bool
    notify_on_buy:               bool
    notify_on_sell:              bool
    notify_on_hold:              bool
    notify_on_reduce:            bool
    daily_digest_enabled:        bool
    min_confidence_for_email:    float


class NotificationPrefsUpdate(BaseModel):
    email_notifications_enabled: Optional[bool]  = None
    notify_on_buy:               Optional[bool]  = None
    notify_on_sell:              Optional[bool]  = None
    notify_on_hold:              Optional[bool]  = None
    notify_on_reduce:            Optional[bool]  = None
    daily_digest_enabled:        Optional[bool]  = None
    min_confidence_for_email:    Optional[float] = None


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/preferences", response_model=NotificationPrefs)
async def get_preferences(
    current_user: User = Depends(get_current_user),
) -> NotificationPrefs:
    """Get current notification preferences."""
    return NotificationPrefs(
        email_notifications_enabled = current_user.email_notifications_enabled,
        notify_on_buy               = current_user.notify_on_buy,
        notify_on_sell              = current_user.notify_on_sell,
        notify_on_hold              = current_user.notify_on_hold,
        notify_on_reduce            = current_user.notify_on_reduce,
        daily_digest_enabled        = current_user.daily_digest_enabled,
        min_confidence_for_email    = current_user.min_confidence_for_email,
    )


@router.put("/preferences", response_model=NotificationPrefs)
async def update_preferences(
    payload: NotificationPrefsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> NotificationPrefs:
    """Update notification preferences. Only provided fields are updated."""
    fields = payload.model_dump(exclude_none=True)
    for field, value in fields.items():
        setattr(current_user, field, value)
    await db.flush()
    log.info("notification_prefs_updated", user_id=str(current_user.id), fields=list(fields.keys()))
    return NotificationPrefs(
        email_notifications_enabled = current_user.email_notifications_enabled,
        notify_on_buy               = current_user.notify_on_buy,
        notify_on_sell              = current_user.notify_on_sell,
        notify_on_hold              = current_user.notify_on_hold,
        notify_on_reduce            = current_user.notify_on_reduce,
        daily_digest_enabled        = current_user.daily_digest_enabled,
        min_confidence_for_email    = current_user.min_confidence_for_email,
    )


@router.post("/test", summary="Send a test email to confirm delivery is working")
async def send_test_email(
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Sends a test signal alert email to the current user's email address.
    Useful for verifying Resend API key and email delivery before going live.
    """
    email_svc = EmailService()
    if not email_svc.enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email service not configured. Set RESEND_API_KEY in .env",
        )

    # Build a realistic-looking test signal
    test_signal = {
        "signal_id":       "test-signal-id",
        "ticker":          "AAPL",
        "company_name":    "Apple Inc.",
        "action":          "buy",
        "confidence_pct":  78.5,
        "signal_price":    213.45,
        "target_price":    224.80,
        "stop_loss":       207.20,
        "primary_reason":  "RSI oversold at 28 with bullish MACD crossover",
        "counter_argument": "Bears argue price momentum is still negative short-term.",
        "risk_flags":      ["High beta stock — moves amplify market swings"],
        "top_3_reasons": [
            {"rank": 1, "reason": "RSI at 28 — oversold, mean-reversion likely", "source": "analyst", "weight": 0.4, "bullish": True},
            {"rank": 2, "reason": "Positive news sentiment (avg 0.34)", "source": "sentiment", "weight": 0.3, "bullish": True},
            {"rank": 3, "reason": "Position within risk limits at 8% weight", "source": "risk", "weight": 0.2, "bullish": True},
        ],
        "agent_scores": [
            {"agent": "analyst",   "action": "buy",  "confidence_pct": 74.0},
            {"agent": "sentiment", "action": "buy",  "confidence_pct": 72.0},
            {"agent": "risk",      "action": "hold", "confidence_pct": 68.0},
            {"agent": "catalyst",  "action": "buy",  "confidence_pct": 65.0},
        ],
        "risk_reward_ratio":        2.1,
        "news_sentiment_score":     0.34,
        "social_sentiment_score":   0.18,
        "combined_sentiment_score": 0.27,
        "agent_agreement":          0.75,
        "rationale":               "",
        "rsi": 28.0, "macd_signal": "bullish", "sector": "Technology",
    }

    from app.core.config import settings
    subject, html = render_signal_alert(
        signal=test_signal,
        feedback_base_url=getattr(settings, "app_base_url", "http://localhost:8000/api/v1"),
        expiry_hours=settings.signal_expiry_hours,
    )

    ok = await email_svc.send(to=current_user.email, subject=subject, html=html)
    if ok:
        log.info("test_email_sent", user=current_user.email)
        return {"status": "sent", "to": current_user.email, "subject": subject}
    else:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Email delivery failed. Check RESEND_API_KEY and FROM address.",
        )


@router.post("/digest", summary="Manually trigger daily digest email")
async def send_digest(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Manually send today's daily digest to the current user.
    Fetches all signals generated today for this user.
    """
    from datetime import date
    today_start = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    result = await db.execute(
        select(Signal).where(
            Signal.user_id  == current_user.id,
            Signal.created_at >= today_start,
        ).order_by(Signal.created_at.desc())
    )
    signals = result.scalars().all()

    notification_router = NotificationRouter()
    date_str = datetime.now(timezone.utc).strftime("%A, %B %d %Y")
    ok = await notification_router.dispatch_daily_digest(
        user=current_user,
        signals=list(signals),
        date_str=date_str,
    )

    if ok:
        return {
            "status":       "sent",
            "to":           current_user.email,
            "signals_count": len(signals),
            "date":         date_str,
        }
    else:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Digest delivery failed or email notifications are disabled for this account.",
        )