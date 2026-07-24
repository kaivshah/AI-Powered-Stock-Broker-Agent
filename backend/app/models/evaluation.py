"""
app/models/evaluation.py

Phase 4: Evaluation + Personalization data models.

UserAgentWeight
  Per-user per-agent weight that replaces the global AGENT_WEIGHTS constant.
  Starts at the global default (analyst=0.35, sentiment=0.25, risk=0.25, catalyst=0.15)
  and drifts over time as signal accuracy data accumulates.

SignalAccuracyLog
  One row per evaluated signal — records whether the signal was correct
  and by how much. Used to compute rolling accuracy stats and drive weight updates.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Float, DateTime, ForeignKey, String, Integer, Boolean, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class UserAgentWeight(Base):
    """
    Per-user per-agent weight used in MetaAgent consensus.

    One row per (user_id, agent_name) pair.
    Created on first signal generation with global default values.
    Updated by the personalization engine after enough outcomes accumulate.

    Weight bounds: 0.05 (agent nearly ignored) to 0.60 (agent dominates).
    All four weights for a user should roughly sum to 1.0.
    """
    __tablename__ = "user_agent_weights"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    agent_name: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # analyst | sentiment | risk | catalyst

    # Current weight (0.05 - 0.60)
    weight: Mapped[float] = mapped_column(Float, nullable=False)

    # Starting / global default for this agent
    default_weight: Mapped[float] = mapped_column(Float, nullable=False)

    # How many outcomes this weight was computed from
    sample_size: Mapped[int] = mapped_column(Integer, default=0)

    # Rolling accuracy of this agent for this user (0-1)
    rolling_accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Cumulative alpha vs baseline (positive = agent adds value)
    cumulative_alpha: Mapped[float | None] = mapped_column(Float, nullable=True)

    last_updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class SignalAccuracyLog(Base):
    """
    One row per evaluated signal outcome.

    Populated by the outcome_tracker Celery task after T+1d, T+3d, T+7d prices
    are available. Used to compute:
      - Per-agent accuracy (was that agent's vote correct?)
      - Per-signal alpha vs index baseline
      - Per-user follow-through rate
      - Rolling 30-day accuracy by sector / confidence band
    """
    __tablename__ = "signal_accuracy_log"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    signal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("signals.id"), nullable=False, unique=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )

    # Signal metadata snapshot (denormalised for fast queries)
    ticker: Mapped[str] = mapped_column(String(20), nullable=False)
    action: Mapped[str] = mapped_column(String(10), nullable=False)      # buy|hold|sell|reduce
    confidence_pct: Mapped[float] = mapped_column(Float, nullable=False)
    signal_price: Mapped[float] = mapped_column(Float, nullable=False)
    sector: Mapped[str | None] = mapped_column(String(100), nullable=True)
    agent_agreement: Mapped[float | None] = mapped_column(Float, nullable=True)

    # User response
    action_taken: Mapped[str | None] = mapped_column(String(20), nullable=True)    # traded|skipped|expired
    skip_reason: Mapped[str | None] = mapped_column(String(30), nullable=True)

    # Outcome evaluation (at T+1d window)
    price_at_eval: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl_pct: Mapped[float | None] = mapped_column(Float, nullable=True)            # % gain/loss vs signal price
    baseline_pct: Mapped[float | None] = mapped_column(Float, nullable=True)       # S&P/Nifty return same window
    alpha: Mapped[float | None] = mapped_column(Float, nullable=True)              # pnl_pct - baseline_pct

    # Was the signal directionally correct?
    was_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # e.g. BUY signal → price went up = correct

    # Per-agent vote correctness (JSON: {"analyst": true, "risk": false, ...})
    agent_correctness_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Confidence band the signal fell into (for band-level accuracy tracking)
    confidence_band: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # "50-60" | "60-70" | "70-80" | "80-90" | "90+"

    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    signal_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )