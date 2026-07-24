import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Boolean, DateTime, Float, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
import enum
from app.core.database import Base


class RiskTolerance(str, enum.Enum):
    conservative = "conservative"
    moderate = "moderate"
    aggressive = "aggressive"


class NotificationChannel(str, enum.Enum):
    push = "push"
    telegram = "telegram"
    email = "email"


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Risk profile
    risk_tolerance: Mapped[RiskTolerance] = mapped_column(
        SAEnum(RiskTolerance), default=RiskTolerance.moderate
    )
    investment_horizon_years: Mapped[int] = mapped_column(default=3)
    max_single_stock_pct: Mapped[float] = mapped_column(Float, default=20.0)

    # Notification preferences
    notification_channel: Mapped[NotificationChannel] = mapped_column(
        SAEnum(NotificationChannel), default=NotificationChannel.email
    )
    telegram_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    fcm_token: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Phase 3: email notification preferences
    email_notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_on_buy: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_on_sell: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_on_hold: Mapped[bool] = mapped_column(Boolean, default=False)
    notify_on_reduce: Mapped[bool] = mapped_column(Boolean, default=True)
    daily_digest_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    min_confidence_for_email: Mapped[float] = mapped_column(Float, default=65.0)

    # Signal confidence threshold
    min_confidence_threshold: Mapped[float] = mapped_column(Float, default=65.0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    holdings_snapshots: Mapped[list["HoldingsSnapshot"]] = relationship(
        "HoldingsSnapshot", back_populates="user", cascade="all, delete-orphan"
    )
    signals: Mapped[list["Signal"]] = relationship(
        "Signal", back_populates="user", cascade="all, delete-orphan"
    )