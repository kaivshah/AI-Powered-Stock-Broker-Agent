"""
app/api/v1/evaluation.py

Phase 4 endpoints:
  GET  /evaluation/accuracy          — full accuracy report for current user
  GET  /evaluation/weights           — current per-user agent weights
  POST /evaluation/weights/reset     — reset weights to global defaults
  GET  /evaluation/signals/history   — paginated evaluated signal history
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.evaluation import SignalAccuracyLog, UserAgentWeight
from app.models.user import User
from app.services.agents.meta_agent import AGENT_WEIGHTS
from app.services.evaluation.signal_accuracy import compute_accuracy_report
from app.services.evaluation.personalization import (
    ensure_default_weights,
    update_confidence_threshold,
    update_user_weights,
)

log = get_logger(__name__)
router = APIRouter(prefix="/evaluation", tags=["evaluation"])


@router.get("/accuracy", summary="Full accuracy report for current user")
async def get_accuracy_report(
    lookback_days: int = Query(default=90, ge=7, le=365),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Returns rolling accuracy stats broken down by agent, sector,
    confidence band, and action type. Also shows skip patterns
    that drive confidence threshold adjustments.
    """
    report = await compute_accuracy_report(current_user.id, db, lookback_days)
    return report.to_dict()


@router.get("/weights", summary="Current per-user agent weights")
async def get_agent_weights(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Returns current agent weights for this user alongside global defaults.
    Shows how much each agent has drifted from the baseline.
    """
    weights = await ensure_default_weights(current_user.id, db)

    result = await db.execute(
        select(UserAgentWeight).where(UserAgentWeight.user_id == current_user.id)
    )
    rows = {r.agent_name: r for r in result.scalars().all()}

    breakdown = {}
    for agent, current_w in weights.items():
        row = rows.get(agent)
        breakdown[agent] = {
            "current_weight":  round(current_w, 4),
            "default_weight":  round(AGENT_WEIGHTS.get(agent, 0.25), 4),
            "drift":           round(current_w - AGENT_WEIGHTS.get(agent, 0.25), 4),
            "sample_size":     row.sample_size if row else 0,
            "rolling_accuracy": round(row.rolling_accuracy, 3) if row and row.rolling_accuracy else None,
            "last_updated":    row.last_updated.isoformat() if row else None,
        }

    return {
        "user_id":              str(current_user.id),
        "min_confidence_threshold": current_user.min_confidence_threshold,
        "weights":              breakdown,
        "weights_sum":          round(sum(weights.values()), 4),
    }


@router.post("/weights/reset", summary="Reset agent weights to global defaults")
async def reset_agent_weights(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Resets all per-user agent weights back to global defaults."""
    result = await db.execute(
        select(UserAgentWeight).where(UserAgentWeight.user_id == current_user.id)
    )
    rows = result.scalars().all()
    for row in rows:
        row.weight = AGENT_WEIGHTS.get(row.agent_name, 0.25)
        row.sample_size = 0
        row.rolling_accuracy = None
        row.cumulative_alpha = None

    await db.flush()
    log.info("agent_weights_reset", user_id=str(current_user.id))
    return {"status": "reset", "weights": AGENT_WEIGHTS}


@router.post("/weights/update", summary="Manually trigger weight update from accuracy data")
async def trigger_weight_update(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Manually trigger the personalization engine for current user."""
    weight_result = await update_user_weights(current_user.id, db)
    threshold_result = await update_confidence_threshold(current_user.id, db)
    return {
        "weight_update":    weight_result,
        "threshold_update": threshold_result,
    }


@router.get("/signals/history", summary="Paginated evaluated signal history")
async def get_signal_history(
    limit: int = Query(default=20, le=100),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Returns evaluated signals with P&L, alpha, and correctness for review."""
    result = await db.execute(
        select(SignalAccuracyLog).where(
            SignalAccuracyLog.user_id == current_user.id,
        ).order_by(SignalAccuracyLog.signal_created_at.desc())
        .offset(offset).limit(limit)
    )
    rows = result.scalars().all()

    return {
        "total":   len(rows),
        "offset":  offset,
        "signals": [
            {
                "signal_id":       str(r.signal_id),
                "ticker":          r.ticker,
                "action":          r.action,
                "confidence_pct":  r.confidence_pct,
                "signal_price":    r.signal_price,
                "sector":          r.sector,
                "action_taken":    r.action_taken,
                "skip_reason":     r.skip_reason,
                "pnl_pct":         round(r.pnl_pct * 100, 2) if r.pnl_pct is not None else None,
                "alpha_pct":       round(r.alpha * 100, 2) if r.alpha is not None else None,
                "was_correct":     r.was_correct,
                "confidence_band": r.confidence_band,
                "agent_agreement": r.agent_agreement,
                "created_at":      r.signal_created_at.isoformat() if r.signal_created_at else None,
                "evaluated_at":    r.evaluated_at.isoformat(),
            }
            for r in rows
        ],
    }