"""
app/services/evaluation/outcome_tracker.py

Phase 4: Fetches actual prices at T+1d, T+3d, T+7d for signals that were
traded, and populates outcome_pnl_pct fields on SignalOutcome.

Also fetches S&P 500 (^GSPC) or Nifty 50 (^NSEI) baseline return for the
same window so we can compute alpha (signal P&L - index return).

Called by Celery task `evaluate_signal_outcomes` — runs every 30 min
during market hours and checks for outcomes due for evaluation.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

import yfinance as yf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.signal import Signal, SignalOutcome, UserAction
from app.models.evaluation import SignalAccuracyLog

log = get_logger(__name__)

# Baseline index — change to "^NSEI" for Indian portfolios
BASELINE_TICKER = "^GSPC"

# Evaluation windows in calendar days (markets closed days are skipped by yfinance)
EVAL_WINDOW_DAYS = 2   # T+1 trading day ≈ T+2 calendar days


def _confidence_band(pct: float) -> str:
    if pct >= 90:  return "90+"
    if pct >= 80:  return "80-90"
    if pct >= 70:  return "70-80"
    if pct >= 60:  return "60-70"
    return "50-60"


def _fetch_price_at(ticker: str, target_date: datetime) -> Optional[float]:
    """Fetch closing price on or just after target_date using yfinance."""
    try:
        end = target_date + timedelta(days=5)
        df = yf.download(
            ticker,
            start=target_date.strftime("%Y-%m-%d"),
            end=end.strftime("%Y-%m-%d"),
            progress=False,
            auto_adjust=True,
        )
        if df.empty:
            return None
        close = df["Close"].dropna()
        if close.empty:
            return None
        return float(close.iloc[0])
    except Exception as e:
        log.warning("price_fetch_failed", ticker=ticker, error=str(e))
        return None


def _was_correct(action: str, pnl_pct: float) -> Optional[bool]:
    """
    Directional correctness:
      BUY    → correct if price went up   (pnl_pct > 0)
      SELL   → correct if price went down (pnl_pct < 0)
      REDUCE → correct if price went down (pnl_pct < 0)
      HOLD   → always None (no directional bet)
    """
    if action == "buy":
        return pnl_pct > 0
    if action in ("sell", "reduce"):
        return pnl_pct < 0
    return None


def _agent_correctness(agent_votes_json: Optional[str], correct: Optional[bool]) -> Optional[str]:
    """
    Per-agent correctness based on whether each agent's direction matched
    the signal outcome. Returns JSON string: {"analyst": true, "risk": false, ...}
    """
    if not agent_votes_json or correct is None:
        return None
    try:
        votes = json.loads(agent_votes_json)
        result = {}
        for v in votes:
            agent = v.get("agent", "")
            action = v.get("action", "hold")
            if action == "buy":
                agent_dir = 1
            elif action in ("sell", "reduce"):
                agent_dir = -1
            else:
                agent_dir = 0
            outcome_dir = 1 if correct else -1
            result[agent] = (agent_dir == outcome_dir) if agent_dir != 0 else None
        return json.dumps(result)
    except Exception:
        return None


async def evaluate_pending_outcomes(db: AsyncSession) -> dict:
    """
    Main entry point called by Celery task.

    Finds SignalOutcomes that:
      1. action_taken == traded (only evaluate signals the user actually acted on)
      2. outcome_pnl_pct_1d is still NULL (not yet evaluated)
      3. signal was created more than EVAL_WINDOW_DAYS ago

    For each: fetches current price, computes P&L, baseline, alpha,
    writes to SignalOutcome AND creates SignalAccuracyLog row.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=EVAL_WINDOW_DAYS)

    result = await db.execute(
        select(SignalOutcome)
        .join(Signal, Signal.id == SignalOutcome.signal_id)
        .where(
            SignalOutcome.action_taken == UserAction.traded,
            SignalOutcome.outcome_pnl_pct_1d == None,  # noqa: E711
            Signal.created_at <= cutoff,
        )
        .limit(50)
    )
    outcomes = result.scalars().all()

    evaluated = 0
    failed = 0

    for outcome in outcomes:
        try:
            # Load parent signal
            sig_result = await db.execute(
                select(Signal).where(Signal.id == outcome.signal_id)
            )
            signal = sig_result.scalar_one_or_none()
            if not signal:
                continue

            eval_date = signal.created_at + timedelta(days=EVAL_WINDOW_DAYS)
            eval_price = _fetch_price_at(signal.ticker, eval_date)

            if not eval_price:
                log.warning("eval_price_missing", ticker=signal.ticker, signal_id=str(signal.id))
                failed += 1
                continue

            # Compute P&L
            pnl_pct = round((eval_price - signal.signal_price) / signal.signal_price, 6)

            # Baseline (S&P 500 return same window)
            baseline_price_start = _fetch_price_at(BASELINE_TICKER, signal.created_at)
            baseline_price_end   = _fetch_price_at(BASELINE_TICKER, eval_date)
            baseline_pct = None
            alpha = None
            if baseline_price_start and baseline_price_end:
                baseline_pct = round(
                    (baseline_price_end - baseline_price_start) / baseline_price_start, 6
                )
                alpha = round(pnl_pct - baseline_pct, 6)

            action_str = signal.action.value if hasattr(signal.action, "value") else signal.action
            correct = _was_correct(action_str, pnl_pct)
            agent_correct_json = _agent_correctness(signal.agent_votes, correct)

            # Update SignalOutcome
            outcome.price_1d            = eval_price
            outcome.outcome_pnl_pct_1d  = pnl_pct
            outcome.baseline_index_pct_1d = baseline_pct

            # Write SignalAccuracyLog
            existing = await db.execute(
                select(SignalAccuracyLog).where(SignalAccuracyLog.signal_id == signal.id)
            )
            if not existing.scalar_one_or_none():
                log_row = SignalAccuracyLog(
                    signal_id              = signal.id,
                    user_id               = signal.user_id,
                    ticker                = signal.ticker,
                    action                = action_str,
                    confidence_pct        = signal.confidence_pct,
                    signal_price          = signal.signal_price,
                    sector                = signal.sector,
                    agent_agreement       = signal.agent_agreement,
                    action_taken          = outcome.action_taken.value
                                           if hasattr(outcome.action_taken, "value")
                                           else outcome.action_taken,
                    skip_reason           = outcome.skip_reason.value
                                           if outcome.skip_reason and hasattr(outcome.skip_reason, "value")
                                           else outcome.skip_reason,
                    price_at_eval         = eval_price,
                    pnl_pct               = pnl_pct,
                    baseline_pct          = baseline_pct,
                    alpha                 = alpha,
                    was_correct           = correct,
                    agent_correctness_json = agent_correct_json,
                    confidence_band       = _confidence_band(signal.confidence_pct),
                    signal_created_at     = signal.created_at,
                )
                db.add(log_row)

            evaluated += 1
            log.info(
                "outcome_evaluated",
                ticker=signal.ticker,
                action=action_str,
                pnl_pct=round(pnl_pct * 100, 2),
                alpha=round(alpha * 100, 2) if alpha else None,
                correct=correct,
            )

        except Exception as e:
            log.error("outcome_eval_failed", signal_id=str(outcome.signal_id), error=str(e))
            failed += 1

    await db.flush()
    log.info("outcome_evaluation_complete", evaluated=evaluated, failed=failed)
    return {"evaluated": evaluated, "failed": failed}