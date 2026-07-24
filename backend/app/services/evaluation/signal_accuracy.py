"""
app/services/evaluation/signal_accuracy.py

Phase 4: Computes rolling accuracy metrics from SignalAccuracyLog.

Metrics computed per user:
  - Overall hit rate (% signals directionally correct)
  - Hit rate by agent (which agent is most accurate for this user)
  - Hit rate by sector
  - Hit rate by confidence band
  - Follow-through rate (% signals the user actually traded)
  - Average alpha vs index baseline
  - Rolling 30-day trend

These metrics are returned by the accuracy API endpoint and
consumed by the personalization engine to adjust weights.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.evaluation import SignalAccuracyLog
from app.models.signal import SignalOutcome, UserAction

log = get_logger(__name__)


class AccuracyReport:
    """Structured accuracy report for one user."""

    def __init__(self, user_id: str):
        self.user_id                 = user_id
        self.total_signals           = 0
        self.total_traded            = 0
        self.total_skipped           = 0
        self.total_expired           = 0
        self.follow_through_rate     = 0.0
        self.overall_accuracy        = 0.0
        self.avg_alpha               = None
        self.avg_pnl_pct             = None
        self.by_agent: Dict[str, dict] = {}
        self.by_sector: Dict[str, dict] = {}
        self.by_confidence_band: Dict[str, dict] = {}
        self.by_action: Dict[str, dict] = {}
        self.skip_reasons: Dict[str, int] = {}
        self.rolling_30d_accuracy    = None
        self.rolling_30d_alpha       = None
        self.computed_at             = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return {
            "user_id":                  self.user_id,
            "total_signals":            self.total_signals,
            "total_traded":             self.total_traded,
            "total_skipped":            self.total_skipped,
            "total_expired":            self.total_expired,
            "follow_through_rate":      round(self.follow_through_rate, 4),
            "overall_accuracy":         round(self.overall_accuracy, 4),
            "avg_alpha_pct":            round(self.avg_alpha * 100, 2) if self.avg_alpha is not None else None,
            "avg_pnl_pct":              round(self.avg_pnl_pct * 100, 2) if self.avg_pnl_pct is not None else None,
            "by_agent":                 self.by_agent,
            "by_sector":                self.by_sector,
            "by_confidence_band":       self.by_confidence_band,
            "by_action":                self.by_action,
            "skip_reasons":             self.skip_reasons,
            "rolling_30d_accuracy":     round(self.rolling_30d_accuracy, 4) if self.rolling_30d_accuracy is not None else None,
            "rolling_30d_alpha_pct":    round(self.rolling_30d_alpha * 100, 2) if self.rolling_30d_alpha is not None else None,
            "computed_at":              self.computed_at,
        }


def _accuracy_dict(correct_list: List[Optional[bool]], alpha_list: List[Optional[float]]) -> dict:
    """Build a stats dict from a list of correctness booleans and alphas."""
    evaluated = [c for c in correct_list if c is not None]
    alphas     = [a for a in alpha_list    if a is not None]
    n          = len(evaluated)
    hits       = sum(1 for c in evaluated if c)
    return {
        "signals":   len(correct_list),
        "evaluated": n,
        "correct":   hits,
        "accuracy":  round(hits / n, 4) if n > 0 else None,
        "avg_alpha": round(sum(alphas) / len(alphas) * 100, 2) if alphas else None,
    }


async def compute_accuracy_report(
    user_id: UUID,
    db: AsyncSession,
    lookback_days: int = 90,
) -> AccuracyReport:
    """
    Compute full accuracy report for one user over the last `lookback_days`.
    """
    report = AccuracyReport(str(user_id))
    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)

    # --- Load all accuracy log rows for this user ---
    result = await db.execute(
        select(SignalAccuracyLog).where(
            SignalAccuracyLog.user_id == user_id,
            SignalAccuracyLog.signal_created_at >= cutoff,
        ).order_by(SignalAccuracyLog.signal_created_at.desc())
    )
    rows: List[SignalAccuracyLog] = result.scalars().all()

    if not rows:
        return report

    report.total_signals = len(rows)

    # Follow-through stats
    traded  = [r for r in rows if r.action_taken == "traded"]
    skipped = [r for r in rows if r.action_taken == "skipped"]
    expired = [r for r in rows if r.action_taken == "expired"]
    report.total_traded   = len(traded)
    report.total_skipped  = len(skipped)
    report.total_expired  = len(expired)
    report.follow_through_rate = len(traded) / len(rows)

    # Skip reason breakdown
    for r in skipped:
        if r.skip_reason:
            report.skip_reasons[r.skip_reason] = report.skip_reasons.get(r.skip_reason, 0) + 1

    # Overall accuracy (only rows with was_correct set = evaluated)
    evaluated_rows = [r for r in rows if r.was_correct is not None]
    if evaluated_rows:
        hits = sum(1 for r in evaluated_rows if r.was_correct)
        report.overall_accuracy = hits / len(evaluated_rows)

        alphas = [r.alpha for r in evaluated_rows if r.alpha is not None]
        pnls   = [r.pnl_pct for r in evaluated_rows if r.pnl_pct is not None]
        if alphas:
            report.avg_alpha   = sum(alphas) / len(alphas)
        if pnls:
            report.avg_pnl_pct = sum(pnls) / len(pnls)

    # --- By agent ---
    agent_correct: Dict[str, List] = defaultdict(list)
    agent_alpha:   Dict[str, List] = defaultdict(list)
    for r in evaluated_rows:
        if not r.agent_correctness_json:
            continue
        try:
            ac = json.loads(r.agent_correctness_json)
            for agent, correct in ac.items():
                agent_correct[agent].append(correct)
                agent_alpha[agent].append(r.alpha)
        except Exception:
            pass

    for agent in agent_correct:
        report.by_agent[agent] = _accuracy_dict(
            agent_correct[agent], agent_alpha[agent]
        )

    # --- By sector ---
    sector_rows: Dict[str, List] = defaultdict(list)
    for r in evaluated_rows:
        sector = r.sector or "Unknown"
        sector_rows[sector].append(r)

    for sector, s_rows in sector_rows.items():
        report.by_sector[sector] = _accuracy_dict(
            [r.was_correct for r in s_rows],
            [r.alpha for r in s_rows],
        )

    # --- By confidence band ---
    band_rows: Dict[str, List] = defaultdict(list)
    for r in evaluated_rows:
        band = r.confidence_band or "unknown"
        band_rows[band].append(r)

    for band, b_rows in band_rows.items():
        report.by_confidence_band[band] = _accuracy_dict(
            [r.was_correct for r in b_rows],
            [r.alpha for r in b_rows],
        )

    # --- By action ---
    action_rows: Dict[str, List] = defaultdict(list)
    for r in evaluated_rows:
        action_rows[r.action].append(r)

    for action, a_rows in action_rows.items():
        report.by_action[action] = _accuracy_dict(
            [r.was_correct for r in a_rows],
            [r.alpha for r in a_rows],
        )

    # --- Rolling 30-day ---
    cutoff_30 = datetime.now(timezone.utc) - timedelta(days=30)
    recent = [r for r in evaluated_rows if r.signal_created_at and r.signal_created_at >= cutoff_30]
    if recent:
        recent_hits   = sum(1 for r in recent if r.was_correct)
        recent_alphas = [r.alpha for r in recent if r.alpha is not None]
        report.rolling_30d_accuracy = recent_hits / len(recent)
        if recent_alphas:
            report.rolling_30d_alpha = sum(recent_alphas) / len(recent_alphas)

    log.info(
        "accuracy_report_computed",
        user_id=str(user_id),
        total=report.total_signals,
        evaluated=len(evaluated_rows),
        accuracy=round(report.overall_accuracy, 3),
    )
    return report