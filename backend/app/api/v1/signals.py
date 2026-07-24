"""
app/api/v1/signals.py

Signal endpoints:
  POST /signals/generate/{snapshot_id}  -- run signal engine on a snapshot
  GET  /signals/                        -- list all signals for current user
  GET  /signals/{signal_id}             -- get one signal
  POST /signals/{signal_id}/feedback    -- Path A: record Traded / Skipped
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, parse_uuid
from app.core.database import get_db
from app.core.logging import get_logger
from app.core.rate_limit import rate_limit_signal_generate
from app.core.security import decode_feedback_token
from app.models.holding import Holding, HoldingsSnapshot
from app.models.signal import Signal, SignalOutcome, SignalStatus, SkipReason, UserAction
from app.models.user import User
from app.schemas.schemas import (
    HoldingLine,
    SignalFeedbackIn,
    SignalFeedbackOut,
    SignalListOut,
    SignalOut,
)
from app.services.market.market_data import MarketDataService
from app.services.signals.signal_orchestrator import SignalOrchestrator

log = get_logger(__name__)
router = APIRouter(prefix="/signals", tags=["signals"])


@router.post(
    "/generate/{snapshot_id}",
    response_model=SignalListOut,
    status_code=status.HTTP_201_CREATED,
    summary="Generate BUY/HOLD/SELL signals for a holdings snapshot",
    dependencies=[Depends(rate_limit_signal_generate)],
)
async def generate_signals(
    snapshot_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SignalListOut:
    """
    Runs the signal generation engine against the given snapshot.
    Fetches fresh market data, computes RSI/MACD/VWAP, generates signals.
    Each holding gets at most one signal per run, gated by the user's
    personal min_confidence_threshold.
    """
    snap_uuid = parse_uuid(snapshot_id, "snapshot_id")

    snap_result = await db.execute(
        select(HoldingsSnapshot).where(
            HoldingsSnapshot.id == snap_uuid,
            HoldingsSnapshot.user_id == current_user.id,
        )
    )
    snapshot = snap_result.scalar_one_or_none()
    if not snapshot:
        raise HTTPException(status_code=404, detail="Snapshot not found.")

    holdings_result = await db.execute(select(Holding).where(Holding.snapshot_id == snap_uuid))
    holdings = holdings_result.scalars().all()

    if not holdings:
        raise HTTPException(
            status_code=422,
            detail="Snapshot has no holdings. Please upload a holdings document first.",
        )

    holding_lines = [
        HoldingLine(
            ticker=h.ticker,
            company_name=h.company_name,
            quantity=h.quantity,
            avg_cost_price=h.average_cost,
            sector=h.sector,
            exchange=h.exchange,
        )
        for h in holdings
    ]

    market_svc = MarketDataService()
    quotes = await market_svc.fetch_quotes(holdings=holding_lines)

    for h in holdings:
        q = quotes.get(h.ticker)
        if q and q.current_price:
            h.current_price = q.current_price
            h.current_value = round(h.quantity * q.current_price, 2)
            if h.invested_value:
                h.pnl = round(h.current_value - h.invested_value, 2)
                h.pnl_pct = round(h.pnl / h.invested_value, 6)

    orchestrator = SignalOrchestrator()
    signal_objs, structured_outputs = await orchestrator.generate(
        holdings=list(holdings),
        quotes=quotes,
        snapshot_id=snapshot.id,
        user_id=current_user.id,
        portfolio_metrics=None,
        min_confidence_pct=current_user.min_confidence_threshold,
        db=db,
    )

    for sig in signal_objs:
        db.add(sig)
    await db.flush()

    # Attach signal_id to structured outputs now that IDs are assigned
    for sig, out in zip(signal_objs, structured_outputs):
        out.signal_id = str(sig.id)

    log.info(
        "signals_generated_via_api",
        user_id=str(current_user.id),
        snapshot_id=str(snap_uuid),
        count=len(signal_objs),
    )

    # Phase 3: dispatch email notifications immediately after generation
    if signal_objs:
        try:
            from app.services.notifications.notification_router import NotificationRouter
            router = NotificationRouter()
            structured_by_id = {
                str(sig.id): out.model_dump()
                for sig, out in zip(signal_objs, structured_outputs)
            }
            await router.dispatch_signal_alerts(
                signals=signal_objs,
                structured_by_signal_id=structured_by_id,
                db=db,
            )
        except Exception as e:
            log.error("notification_dispatch_failed", error=str(e))
            # Never block signal response due to notification failure

    return SignalListOut(
        signals=[SignalOut.model_validate(s) for s in signal_objs],
        structured=[o.model_dump() for o in structured_outputs],
        generated_at=datetime.now(timezone.utc),
        snapshot_id=snapshot.id,
        total_count=len(signal_objs),
    )


@router.get("/", response_model=SignalListOut, summary="List all signals for the current user")
async def list_signals(
    status_filter: Optional[SignalStatus] = Query(default=None, alias="status"),
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SignalListOut:
    """Returns signals, optionally filtered by status. Most recent first."""
    query = select(Signal).where(Signal.user_id == current_user.id)
    if status_filter:
        query = query.where(Signal.status == status_filter)
    query = query.order_by(Signal.created_at.desc()).limit(min(limit, 200))

    result = await db.execute(query)
    signals = result.scalars().all()

    return SignalListOut(
        signals=[SignalOut.model_validate(s) for s in signals],
        generated_at=datetime.now(timezone.utc),
        snapshot_id=signals[0].snapshot_id if signals else None,
        total_count=len(signals),
    )


# ── Phase 5: one-click email feedback ────────────────────────────────────────

_CONFIRMATION_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Feedback recorded</title>
</head>
<body style="margin:0;padding:0;background:#F9FAFB;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="padding:60px 20px;">
<tr><td align="center">
<table width="420" cellpadding="0" cellspacing="0" style="background:#FFFFFF;border-radius:12px;box-shadow:0 1px 3px rgba(0,0,0,0.1);overflow:hidden;">
<tr><td style="padding:36px 32px;text-align:center;">
<div style="width:48px;height:48px;border-radius:50%;background:{icon_bg};margin:0 auto 16px;display:flex;align-items:center;justify-content:center;font-size:24px;line-height:48px;">{icon}</div>
<h1 style="margin:0 0 8px;font-size:18px;color:#111827;">{title}</h1>
<p style="margin:0;font-size:14px;color:#6B7280;line-height:1.5;">{message}</p>
<p style="margin:20px 0 0;font-size:12px;color:#9CA3AF;">You can close this tab now.</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>"""


def _render_confirmation(title: str, message: str, ok: bool = True) -> str:
    icon = "&#10003;" if ok else "&#9888;"
    icon_bg = "#D1FAE5" if ok else "#FEF3C7"
    return _CONFIRMATION_HTML.format(
        title=title, message=message, icon=icon, icon_bg=icon_bg
    )


@router.get(
    "/feedback-link",
    response_class=HTMLResponse,
    summary="One-click feedback from an email link -- no login required",
)
async def feedback_from_email_link(
    token: str = Query(..., description="Signed token embedded in the email button URL"),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """
    Handles clicks on the [Traded] / [Skipped] buttons in signal alert emails.

    Email buttons are plain <a href> links -- a browser click can only ever
    fire a GET request with no Authorization header and no JSON body, so
    they cannot call the authenticated POST /feedback endpoint directly.
    This route instead verifies a short-lived signed token (embedded in the
    link at send-time by the email templates) and records the same
    SignalOutcome the dashboard's Traded/Skipped buttons would.

    For "traded" clicks from email, qty_traded is left null (unknown from
    a single click) and price_traded defaults to the signal's price at
    generation time -- the user can add exact fill details later via the
    dashboard if they want richer follow-up data.
    """
    decoded = decode_feedback_token(token)
    if not decoded:
        return HTMLResponse(
            _render_confirmation(
                "Link expired or invalid",
                "This feedback link is no longer valid. Please use the "
                "dashboard to record your response instead.",
                ok=False,
            ),
            status_code=400,
        )

    try:
        sig_uuid = uuid.UUID(decoded["signal_id"])
        user_uuid = uuid.UUID(decoded["user_id"])
    except (ValueError, TypeError, KeyError):
        return HTMLResponse(
            _render_confirmation(
                "Invalid link", "This feedback link could not be read.", ok=False
            ),
            status_code=400,
        )

    sig_result = await db.execute(
        select(Signal).where(Signal.id == sig_uuid, Signal.user_id == user_uuid)
    )
    signal = sig_result.scalar_one_or_none()
    if not signal:
        return HTMLResponse(
            _render_confirmation(
                "Signal not found",
                "This signal no longer exists or the link is invalid.",
                ok=False,
            ),
            status_code=404,
        )

    existing_result = await db.execute(
        select(SignalOutcome).where(SignalOutcome.signal_id == sig_uuid)
    )
    if existing_result.scalar_one_or_none():
        return HTMLResponse(
            _render_confirmation(
                "Already recorded",
                f"You've already submitted feedback for {signal.ticker}. "
                "No changes were made.",
                ok=True,
            )
        )

    if signal.expires_at:
        expires_at = signal.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        cutoff = expires_at + timedelta(hours=20)
        if datetime.now(timezone.utc) > cutoff:
            return HTMLResponse(
                _render_confirmation(
                    "Signal expired",
                    f"This {signal.ticker} signal has expired and is no "
                    "longer accepting feedback.",
                    ok=False,
                ),
                status_code=410,
            )

    action = decoded.get("action")
    if action not in (UserAction.traded.value, UserAction.skipped.value):
        return HTMLResponse(
            _render_confirmation(
                "Invalid action", "This feedback link is malformed.", ok=False
            ),
            status_code=400,
        )

    skip_reason_raw = decoded.get("skip_reason")
    skip_reason = None
    if skip_reason_raw:
        try:
            skip_reason = SkipReason(skip_reason_raw)
        except ValueError:
            skip_reason = None

    outcome = SignalOutcome(
        signal_id=sig_uuid,
        user_id=user_uuid,
        action_taken=UserAction(action),
        skip_reason=skip_reason,
        qty_traded=None,
        price_traded=signal.signal_price if action == UserAction.traded.value else None,
        trade_timestamp=datetime.now(timezone.utc) if action == UserAction.traded.value else None,
    )
    db.add(outcome)
    signal.status = SignalStatus.acknowledged
    await db.flush()

    log.info(
        "signal_feedback_recorded_via_email",
        signal_id=str(sig_uuid),
        user_id=str(user_uuid),
        action_taken=action,
        ticker=signal.ticker,
    )

    if action == UserAction.traded.value:
        return HTMLResponse(
            _render_confirmation(
                "Marked as traded",
                f"Recorded that you traded {signal.ticker} @ "
                f"${signal.signal_price:.2f}. Visit the dashboard to add "
                "exact quantity or price if you'd like.",
                ok=True,
            )
        )
    else:
        return HTMLResponse(
            _render_confirmation(
                "Marked as skipped",
                f"Recorded that you skipped the {signal.ticker} signal. "
                "This helps personalize future recommendations.",
                ok=True,
            )
        )


@router.get("/{signal_id}", response_model=SignalOut, summary="Get a single signal by ID")
async def get_signal(
    signal_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SignalOut:
    sig_uuid = parse_uuid(signal_id, "signal_id")
    result = await db.execute(
        select(Signal).where(Signal.id == sig_uuid, Signal.user_id == current_user.id)
    )
    signal = result.scalar_one_or_none()
    if not signal:
        raise HTTPException(status_code=404, detail="Signal not found.")
    return SignalOut.model_validate(signal)


@router.post(
    "/{signal_id}/feedback",
    response_model=SignalFeedbackOut,
    status_code=status.HTTP_201_CREATED,
    summary="Path A feedback -- record whether the signal was traded or skipped",
)
async def record_signal_feedback(
    signal_id: str,
    payload: SignalFeedbackIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SignalFeedbackOut:
    """
    Path A explicit feedback endpoint.

    Called when the user taps [Traded] or [Skipped] on a notification.
      traded:  records qty, price, timestamp for outcome evaluation later.
      skipped: records skip_reason for agent personalization.

    A signal can only have one outcome recorded (unique constraint on signal_id).
    Feedback is still accepted up to 20 hours after the signal's expiry window
    closes, to tolerate users who respond from a notification after the fact.
    """
    sig_uuid = parse_uuid(signal_id, "signal_id")

    sig_result = await db.execute(
        select(Signal).where(Signal.id == sig_uuid, Signal.user_id == current_user.id)
    )
    signal = sig_result.scalar_one_or_none()
    if not signal:
        raise HTTPException(status_code=404, detail="Signal not found.")

    existing_result = await db.execute(select(SignalOutcome).where(SignalOutcome.signal_id == sig_uuid))
    if existing_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Feedback already recorded for this signal.",
        )

    if signal.expires_at:
        # SQLite stores datetimes as naive; Postgres stores them as tz-aware.
        # Normalise to UTC-aware before comparing to avoid TypeError.
        expires_at = signal.expires_at
        if expires_at.tzinfo is None:
            from datetime import timezone as _tz
            expires_at = expires_at.replace(tzinfo=_tz.utc)
        cutoff = expires_at + timedelta(hours=20)
        if datetime.now(timezone.utc) > cutoff:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="This signal has expired and is no longer accepting feedback.",
            )

    outcome = SignalOutcome(
        signal_id=sig_uuid,
        user_id=current_user.id,
        action_taken=payload.action_taken,
        skip_reason=payload.skip_reason,
        qty_traded=payload.qty_traded,
        price_traded=payload.price_traded,
        trade_timestamp=payload.trade_timestamp
        or (datetime.now(timezone.utc) if payload.action_taken == UserAction.traded else None),
    )
    db.add(outcome)

    signal.status = SignalStatus.acknowledged
    await db.flush()

    log.info(
        "signal_feedback_recorded",
        signal_id=str(sig_uuid),
        user_id=str(current_user.id),
        action_taken=payload.action_taken.value,
        skip_reason=payload.skip_reason.value if payload.skip_reason else None,
        ticker=signal.ticker,
    )

    return SignalFeedbackOut(
        signal_id=signal.id,
        action_taken=outcome.action_taken,
        skip_reason=outcome.skip_reason,
        responded_at=outcome.responded_at,
    )