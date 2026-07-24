"""
app/services/evaluation/personalization.py

Phase 4: Personalization engine.

Reads SignalAccuracyLog data and adjusts:
  1. Per-user agent weights (UserAgentWeight rows)
  2. User.min_confidence_threshold (raises bar for frequent skippers,
     lowers it if user misses too many profitable signals)

Weight update algorithm:
  - Start from global defaults (analyst=0.35, sentiment=0.25, risk=0.25, catalyst=0.15)
  - For each agent, compute accuracy score over last 30 signals
  - Agents with above-average accuracy get upweighted, below-average get downweighted
  - Weights are always re-normalised to sum to 1.0
  - Update is dampened by a learning_rate so weights don't swing wildly
  - Minimum sample_size of 10 evaluated signals before any adjustment

Confidence threshold adjustment:
  - User skips >60% of signals → raise threshold by 2.5 (sends fewer, higher conviction)
  - User trades <20% of signals → raise threshold by 1.5
  - Rolling 30d accuracy > 65% → lower threshold by 1.0 (trust the system more)
  - Threshold is clamped to [45.0, 85.0]
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.models.evaluation import SignalAccuracyLog, UserAgentWeight
from app.models.user import User
from app.services.agents.meta_agent import AGENT_WEIGHTS

log = get_logger(__name__)

# Learning rate — weight update dampening (0.0 = never update, 1.0 = fully replace)
LEARNING_RATE = 0.25

# Weight bounds
MIN_WEIGHT = 0.05
MAX_WEIGHT = 0.60

# Minimum evaluated signals before adjusting weights
MIN_SAMPLE_SIZE = 10

# Threshold bounds
MIN_THRESHOLD = 45.0
MAX_THRESHOLD = 85.0


async def ensure_default_weights(user_id: UUID, db: AsyncSession) -> Dict[str, float]:
    """
    Ensure UserAgentWeight rows exist for this user.
    Creates default rows on first call. Returns current weight dict.
    """
    result = await db.execute(
        select(UserAgentWeight).where(UserAgentWeight.user_id == user_id)
    )
    existing = {row.agent_name: row for row in result.scalars().all()}

    weights: Dict[str, float] = {}
    for agent, default_w in AGENT_WEIGHTS.items():
        if agent not in existing:
            row = UserAgentWeight(
                user_id        = user_id,
                agent_name     = agent,
                weight         = default_w,
                default_weight = default_w,
                sample_size    = 0,
            )
            db.add(row)
            weights[agent] = default_w
        else:
            weights[agent] = existing[agent].weight

    await db.flush()
    return weights


async def get_user_weights(user_id: UUID, db: AsyncSession) -> Dict[str, float]:
    """
    Load current per-user agent weights.
    Falls back to global AGENT_WEIGHTS if no rows exist yet.
    """
    result = await db.execute(
        select(UserAgentWeight).where(UserAgentWeight.user_id == user_id)
    )
    rows = result.scalars().all()
    if not rows:
        return dict(AGENT_WEIGHTS)
    return {row.agent_name: row.weight for row in rows}


async def update_user_weights(user_id: UUID, db: AsyncSession) -> dict:
    """
    Recompute and update per-user agent weights from accuracy log.
    Returns {"updated": bool, "new_weights": dict, "reason": str}
    """
    # Load last 60 evaluated signal accuracy rows
    result = await db.execute(
        select(SignalAccuracyLog).where(
            SignalAccuracyLog.user_id == user_id,
            SignalAccuracyLog.was_correct != None,  # noqa: E711
            SignalAccuracyLog.agent_correctness_json != None,  # noqa: E711
        ).order_by(SignalAccuracyLog.evaluated_at.desc()).limit(60)
    )
    rows: List[SignalAccuracyLog] = result.scalars().all()

    if len(rows) < MIN_SAMPLE_SIZE:
        return {
            "updated": False,
            "reason": f"Insufficient data: {len(rows)}/{MIN_SAMPLE_SIZE} evaluated signals needed",
            "new_weights": await get_user_weights(user_id, db),
        }

    # Compute per-agent accuracy
    agent_correct: Dict[str, List[bool]] = defaultdict(list)
    for row in rows:
        if not row.agent_correctness_json:
            continue
        try:
            ac = json.loads(row.agent_correctness_json)
            for agent, correct in ac.items():
                if correct is not None:
                    agent_correct[agent].append(correct)
        except Exception:
            pass

    if not agent_correct:
        return {"updated": False, "reason": "No agent correctness data found", "new_weights": await get_user_weights(user_id, db)}

    # Compute accuracy score per agent (0-1)
    agent_accuracy: Dict[str, float] = {}
    for agent, results in agent_correct.items():
        if results:
            agent_accuracy[agent] = sum(results) / len(results)

    # Compute mean accuracy for normalisation
    mean_acc = sum(agent_accuracy.values()) / len(agent_accuracy)

    # Load current weights
    weight_rows_result = await db.execute(
        select(UserAgentWeight).where(UserAgentWeight.user_id == user_id)
    )
    weight_rows = {r.agent_name: r for r in weight_rows_result.scalars().all()}

    # Compute new raw weights: default_weight * (agent_accuracy / mean_accuracy)
    # This proportionally upweights accurate agents and downweights inaccurate ones
    new_raw: Dict[str, float] = {}
    for agent, default_w in AGENT_WEIGHTS.items():
        acc = agent_accuracy.get(agent)
        if acc is None or mean_acc == 0:
            new_raw[agent] = default_w
        else:
            # Accuracy-scaled weight
            scaled = default_w * (acc / mean_acc)
            # Dampen: blend current with new using learning rate
            current = weight_rows[agent].weight if agent in weight_rows else default_w
            new_raw[agent] = current * (1 - LEARNING_RATE) + scaled * LEARNING_RATE

    # Clamp to bounds
    new_clamped = {a: max(MIN_WEIGHT, min(MAX_WEIGHT, w)) for a, w in new_raw.items()}

    # Re-normalise so weights sum to 1.0
    total = sum(new_clamped.values())
    new_normalised = {a: round(w / total, 4) for a, w in new_clamped.items()}

    # Persist
    for agent, new_w in new_normalised.items():
        sample_n = len(agent_correct.get(agent, []))
        acc = agent_accuracy.get(agent)

        if agent in weight_rows:
            row = weight_rows[agent]
            row.weight           = new_w
            row.sample_size      = sample_n
            row.rolling_accuracy = acc
            row.last_updated     = datetime.now(timezone.utc)
        else:
            row = UserAgentWeight(
                user_id        = user_id,
                agent_name     = agent,
                weight         = new_w,
                default_weight = AGENT_WEIGHTS.get(agent, 0.25),
                sample_size    = sample_n,
                rolling_accuracy = acc,
            )
            db.add(row)

    await db.flush()
    log.info(
        "agent_weights_updated",
        user_id=str(user_id),
        new_weights=new_normalised,
        agent_accuracy={a: round(v, 3) for a, v in agent_accuracy.items()},
        sample_size=len(rows),
    )
    return {
        "updated": True,
        "new_weights": new_normalised,
        "agent_accuracy": {a: round(v, 3) for a, v in agent_accuracy.items()},
        "sample_size": len(rows),
        "reason": "Weights updated from accuracy data",
    }


async def update_confidence_threshold(user_id: UUID, db: AsyncSession) -> dict:
    """
    Adjust User.min_confidence_threshold based on behavioral patterns.

    Rules (applied in order, first match wins):
      1. Skip rate > 60%  → raise by +2.5 (user is picky, send fewer signals)
      2. Skip rate > 40%  → raise by +1.0
      3. Follow-through   < 20% → raise by +1.5 (user rarely acts)
      4. Rolling accuracy > 65% AND follow-through > 40% → lower by -1.0
         (system is working well, widen the net)
      5. No change otherwise
    """
    # Load user
    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if not user:
        return {"updated": False, "reason": "User not found"}

    # Load last 30 outcomes
    result = await db.execute(
        select(SignalAccuracyLog).where(
            SignalAccuracyLog.user_id == user_id,
        ).order_by(SignalAccuracyLog.signal_created_at.desc()).limit(30)
    )
    rows = result.scalars().all()

    if len(rows) < 5:
        return {"updated": False, "reason": f"Insufficient data: {len(rows)} signals (need 5)"}

    total    = len(rows)
    skipped  = sum(1 for r in rows if r.action_taken == "skipped")
    traded   = sum(1 for r in rows if r.action_taken == "traded")
    skip_rate        = skipped / total
    follow_rate      = traded  / total

    evaluated = [r for r in rows if r.was_correct is not None]
    rolling_acc = (sum(1 for r in evaluated if r.was_correct) / len(evaluated)) if evaluated else None

    current   = user.min_confidence_threshold
    delta     = 0.0
    reason    = "No change"

    if skip_rate > 0.60:
        delta  = +2.5
        reason = f"Skip rate {skip_rate:.0%} > 60% — raising threshold"
    elif skip_rate > 0.40:
        delta  = +1.0
        reason = f"Skip rate {skip_rate:.0%} > 40% — small raise"
    elif follow_rate < 0.20:
        delta  = +1.5
        reason = f"Follow-through {follow_rate:.0%} < 20% — raising threshold"
    elif rolling_acc and rolling_acc > 0.65 and follow_rate > 0.40:
        delta  = -1.0
        reason = f"Accuracy {rolling_acc:.0%} > 65% with good follow-through — lowering threshold"

    if delta != 0.0:
        new_threshold = max(MIN_THRESHOLD, min(MAX_THRESHOLD, current + delta))
        if new_threshold != current:
            user.min_confidence_threshold = new_threshold
            await db.flush()
            log.info(
                "confidence_threshold_updated",
                user_id=str(user_id),
                old=current,
                new=new_threshold,
                delta=delta,
                skip_rate=round(skip_rate, 3),
                follow_rate=round(follow_rate, 3),
                rolling_acc=round(rolling_acc, 3) if rolling_acc else None,
            )
            return {
                "updated":       True,
                "old_threshold": current,
                "new_threshold": new_threshold,
                "delta":         delta,
                "reason":        reason,
                "skip_rate":     round(skip_rate, 3),
                "follow_rate":   round(follow_rate, 3),
            }

    return {
        "updated":       False,
        "current":       current,
        "reason":        reason,
        "skip_rate":     round(skip_rate, 3),
        "follow_rate":   round(follow_rate, 3),
    }