"""
app/services/notifications/notification_router.py

Phase 3 notification dispatch layer.

Responsibilities:
  - Per-user filtering (action prefs, min confidence for email)
  - Build email payload from signal + structured output
  - Call EmailService to deliver
  - Record delivery in logs

Used by:
  - poll_market_signals Celery task (scheduled fan-out)
  - POST /api/v1/notifications/test (manual trigger)
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import create_feedback_token
from app.models.signal import Signal, UserAction
from app.models.user import User
from app.services.notifications.email_service import EmailService
from app.services.notifications.email_templates import (
    render_daily_digest,
    render_signal_alert,
)

log = get_logger(__name__)

FEEDBACK_BASE_URL = "http://localhost:8000/api/v1"


class NotificationRouter:
    """Routes signals to users via email based on notification preferences."""

    def __init__(self):
        self.email_svc    = EmailService()
        self.feedback_url = getattr(settings, "app_base_url", FEEDBACK_BASE_URL)

    async def dispatch_signal_alerts(
        self,
        signals: List[Signal],
        structured_by_signal_id: dict,
        db: AsyncSession,
    ) -> dict:
        """
        Send individual signal alert emails immediately after signal generation.
        structured_by_signal_id: {str(signal.id): StructuredSignalOutput.model_dump()}
        Returns {"sent": N, "skipped": N, "failed": N}
        """
        sent = skipped = failed = 0

        for signal in signals:
            try:
                result = await db.execute(select(User).where(User.id == signal.user_id))
                user = result.scalar_one_or_none()
                if not user:
                    skipped += 1
                    continue

                if not user.email_notifications_enabled:
                    skipped += 1
                    continue

                if not self._user_wants_action(user, signal.action):
                    log.debug("action_filtered", ticker=signal.ticker,
                              action=self._action_str(signal.action))
                    skipped += 1
                    continue

                if (signal.confidence_pct or 0) < user.min_confidence_for_email:
                    log.debug("confidence_below_email_threshold",
                              ticker=signal.ticker, confidence=signal.confidence_pct,
                              threshold=user.min_confidence_for_email)
                    skipped += 1
                    continue

                structured = structured_by_signal_id.get(str(signal.id), {})
                signal_dict = self._build_signal_dict(signal, structured)

                subject, html = render_signal_alert(
                    signal=signal_dict,
                    feedback_base_url=self.feedback_url,
                    expiry_hours=settings.signal_expiry_hours,
                )

                ok = await self.email_svc.send(to=user.email, subject=subject, html=html)
                if ok:
                    sent += 1
                    log.info("signal_alert_sent", ticker=signal.ticker,
                             user=user.email, action=signal_dict["action"])
                else:
                    failed += 1

            except Exception as e:
                log.error("dispatch_signal_error", signal_id=str(signal.id), error=str(e))
                failed += 1

        log.info("signal_alerts_dispatched", sent=sent, skipped=skipped, failed=failed)
        return {"sent": sent, "skipped": skipped, "failed": failed}

    async def dispatch_daily_digest(
        self,
        user: User,
        signals: List[Signal],
        date_str: Optional[str] = None,
    ) -> bool:
        """Send end-of-day digest email to one user."""
        if not user.email_notifications_enabled or not user.daily_digest_enabled:
            return False

        if not date_str:
            date_str = datetime.now(timezone.utc).strftime("%A, %B %d %Y")

        signal_dicts = [self._build_signal_dict(s, {}) for s in signals]
        subject, html = render_daily_digest(signals=signal_dicts, date_str=date_str)
        ok = await self.email_svc.send(to=user.email, subject=subject, html=html)
        if ok:
            log.info("daily_digest_sent", user=user.email, signals=len(signals))
        return ok

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _action_str(action) -> str:
        return action.value if hasattr(action, "value") else str(action)

    def _user_wants_action(self, user: User, action) -> bool:
        val = self._action_str(action)
        return {
            "buy":    user.notify_on_buy,
            "sell":   user.notify_on_sell,
            "reduce": user.notify_on_reduce,
            "hold":   user.notify_on_hold,
        }.get(val, True)

    def _build_signal_dict(self, signal: Signal, structured: dict) -> dict:
        """Merge Signal ORM + structured output into template-ready dict."""
        top_3 = []
        if signal.top_3_reasons_json:
            try:
                top_3 = json.loads(signal.top_3_reasons_json)
            except Exception:
                pass

        agent_scores = structured.get("agent_scores", [])
        if not agent_scores and signal.agent_votes:
            try:
                votes = json.loads(signal.agent_votes)
                agent_scores = [
                    {
                        "agent":          v.get("agent", ""),
                        "action":         v.get("action", "hold"),
                        "confidence_pct": round(v.get("confidence", 0) * 100, 1),
                    }
                    for v in votes
                ]
            except Exception:
                pass

        # Phase 5: signed one-click tokens for the email Traded/Skipped buttons.
        # These are GET-clickable links (no login, no POST body) -- see
        # GET /signals/feedback-link and app/core/security.py for details.
        traded_token = create_feedback_token(
            signal_id=str(signal.id),
            user_id=str(signal.user_id),
            action=UserAction.traded.value,
        )
        skipped_token = create_feedback_token(
            signal_id=str(signal.id),
            user_id=str(signal.user_id),
            action=UserAction.skipped.value,
        )

        return {
            "signal_id":                str(signal.id),
            "ticker":                   signal.ticker,
            "company_name":             signal.company_name,
            "action":                   self._action_str(signal.action),
            "confidence_pct":           signal.confidence_pct or 0,
            "signal_price":             signal.signal_price or 0,
            "target_price":             signal.target_price,
            "stop_loss":                signal.stop_loss,
            "primary_reason":           signal.primary_reason or "",
            "rationale":                signal.rationale or "",
            "counter_argument":         signal.counter_argument or "",
            "risk_flags":               [f for f in (signal.risk_flags or "").split("\n") if f],
            "top_3_reasons":            top_3,
            "agent_scores":             agent_scores,
            "rsi":                      signal.rsi,
            "macd_signal":              signal.macd_signal,
            "sector":                   signal.sector,
            "risk_reward_ratio":        structured.get("risk_reward_ratio"),
            "news_sentiment_score":     structured.get("news_sentiment_score"),
            "social_sentiment_score":   structured.get("social_sentiment_score"),
            "combined_sentiment_score": structured.get("combined_sentiment_score"),
            "agent_agreement":          structured.get("agent_agreement"),
            "traded_token":             traded_token,
            "skipped_token":            skipped_token,
        }