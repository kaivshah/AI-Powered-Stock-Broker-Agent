# import uuid
# from datetime import datetime, timezone
# from sqlalchemy import String, Float, DateTime, ForeignKey, Text, Integer, Enum as SAEnum
# from sqlalchemy.orm import Mapped, mapped_column, relationship
# from sqlalchemy.dialects.postgresql import UUID
# import enum
# from app.core.database import Base


# class SignalAction(str, enum.Enum):
#     buy = "buy"
#     hold = "hold"
#     sell = "sell"
#     reduce = "reduce"


# class SignalStatus(str, enum.Enum):
#     pending = "pending"       # generated, not yet sent
#     sent = "sent"             # notification dispatched
#     expired = "expired"       # 4hr window passed, no response
#     acknowledged = "acknowledged"  # user responded


# class UserAction(str, enum.Enum):
#     traded = "traded"
#     skipped = "skipped"
#     expired = "expired"       # no response within window


# class SkipReason(str, enum.Enum):
#     too_risky = "too_risky"
#     already_held = "already_held"
#     disagree = "disagree"
#     saw_too_late = "saw_too_late"
#     other = "other"


# class Signal(Base):
#     """One AI-generated signal per ticker per user per day."""
#     __tablename__ = "signals"

#     id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
#     user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
#     snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
#         UUID(as_uuid=True), ForeignKey("holdings_snapshots.id"), nullable=True
#     )

#     # Signal core
#     ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
#     company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
#     action: Mapped[SignalAction] = mapped_column(SAEnum(SignalAction), nullable=False)
#     confidence_pct: Mapped[float] = mapped_column(Float, nullable=False)

#     # Price levels
#     signal_price: Mapped[float] = mapped_column(Float, nullable=False)   # price at generation time
#     target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
#     stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)

#     # AI rationale (Phase 2 fills these; Phase 1 uses basic versions)
#     primary_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
#     rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
#     counter_argument: Mapped[str | None] = mapped_column(Text, nullable=True)
#     risk_flags: Mapped[str | None] = mapped_column(Text, nullable=True)

#     # Technical indicators snapshot at generation time
#     rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
#     macd_signal: Mapped[str | None] = mapped_column(String(10), nullable=True)  # bullish | bearish | neutral
#     sector: Mapped[str | None] = mapped_column(String(100), nullable=True)

#     # Phase 2: multi-agent fields
#     agent_votes: Mapped[str | None] = mapped_column(Text, nullable=True)         # JSON array of AgentVote dicts
#     agent_agreement: Mapped[float | None] = mapped_column(Float, nullable=True)  # 0-1
#     news_sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)  # -1 to +1
#     news_headline_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

#     # Lifecycle
#     status: Mapped[SignalStatus] = mapped_column(SAEnum(SignalStatus), default=SignalStatus.pending)
#     expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
#     sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

#     created_at: Mapped[datetime] = mapped_column(
#         DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
#     )

#     user: Mapped["User"] = relationship("User", back_populates="signals")
#     outcome: Mapped["SignalOutcome | None"] = relationship(
#         "SignalOutcome", back_populates="signal", uselist=False
#     )


# class SignalOutcome(Base):
#     """Tracks what happened after a signal — the feedback loop core."""
#     __tablename__ = "signal_outcomes"

#     id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
#     signal_id: Mapped[uuid.UUID] = mapped_column(
#         UUID(as_uuid=True), ForeignKey("signals.id"), nullable=False, unique=True, index=True
#     )
#     user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

#     # Path A — explicit user response
#     action_taken: Mapped[UserAction] = mapped_column(SAEnum(UserAction), nullable=False)
#     skip_reason: Mapped[SkipReason | None] = mapped_column(SAEnum(SkipReason), nullable=True)

#     # Follow-up data (captured if action_taken == traded)
#     qty_traded: Mapped[float | None] = mapped_column(Float, nullable=True)
#     price_traded: Mapped[float | None] = mapped_column(Float, nullable=True)
#     trade_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

#     # Outcome tracking (filled by Celery jobs at T+1d, T+3d, T+7d)
#     price_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
#     price_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
#     price_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
#     outcome_pnl_pct_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
#     outcome_pnl_pct_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
#     outcome_pnl_pct_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
#     baseline_index_pct_1d: Mapped[float | None] = mapped_column(Float, nullable=True)  # Nifty/S&P return same window

#     responded_at: Mapped[datetime] = mapped_column(
#         DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
#     )

#     signal: Mapped["Signal"] = relationship("Signal", back_populates="outcome")
import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Float, DateTime, ForeignKey, Text, Integer, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
import enum
from app.core.database import Base


class SignalAction(str, enum.Enum):
    buy = "buy"
    hold = "hold"
    sell = "sell"
    reduce = "reduce"


class SignalStatus(str, enum.Enum):
    pending = "pending"       # generated, not yet sent
    sent = "sent"             # notification dispatched
    expired = "expired"       # 4hr window passed, no response
    acknowledged = "acknowledged"  # user responded


class UserAction(str, enum.Enum):
    traded = "traded"
    skipped = "skipped"
    expired = "expired"       # no response within window


class SkipReason(str, enum.Enum):
    too_risky = "too_risky"
    already_held = "already_held"
    disagree = "disagree"
    saw_too_late = "saw_too_late"
    other = "other"


class Signal(Base):
    """One AI-generated signal per ticker per user per day."""
    __tablename__ = "signals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("holdings_snapshots.id"), nullable=True
    )

    # Signal core
    ticker: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    action: Mapped[SignalAction] = mapped_column(SAEnum(SignalAction), nullable=False)
    confidence_pct: Mapped[float] = mapped_column(Float, nullable=False)

    # Price levels
    signal_price: Mapped[float] = mapped_column(Float, nullable=False)   # price at generation time
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)

    # AI rationale (Phase 2 fills these; Phase 1 uses basic versions)
    primary_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    counter_argument: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_flags: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Technical indicators snapshot at generation time
    rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    macd_signal: Mapped[str | None] = mapped_column(String(10), nullable=True)  # bullish | bearish | neutral
    sector: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Phase 2: multi-agent fields
    agent_votes: Mapped[str | None] = mapped_column(Text, nullable=True)         # JSON array of AgentVote dicts
    agent_agreement: Mapped[float | None] = mapped_column(Float, nullable=True)  # 0-1
    news_sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)  # -1 to +1
    news_headline_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top_3_reasons_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON array of TopReason dicts

    # Lifecycle
    status: Mapped[SignalStatus] = mapped_column(SAEnum(SignalStatus), default=SignalStatus.pending)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    user: Mapped["User"] = relationship("User", back_populates="signals")
    outcome: Mapped["SignalOutcome | None"] = relationship(
        "SignalOutcome", back_populates="signal", uselist=False
    )


class SignalOutcome(Base):
    """Tracks what happened after a signal — the feedback loop core."""
    __tablename__ = "signal_outcomes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    signal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("signals.id"), nullable=False, unique=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)

    # Path A — explicit user response
    action_taken: Mapped[UserAction] = mapped_column(SAEnum(UserAction), nullable=False)
    skip_reason: Mapped[SkipReason | None] = mapped_column(SAEnum(SkipReason), nullable=True)

    # Follow-up data (captured if action_taken == traded)
    qty_traded: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_traded: Mapped[float | None] = mapped_column(Float, nullable=True)
    trade_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Outcome tracking (filled by Celery jobs at T+1d, T+3d, T+7d)
    price_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome_pnl_pct_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome_pnl_pct_3d: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome_pnl_pct_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_index_pct_1d: Mapped[float | None] = mapped_column(Float, nullable=True)  # Nifty/S&P return same window

    responded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    signal: Mapped["Signal"] = relationship("Signal", back_populates="outcome")