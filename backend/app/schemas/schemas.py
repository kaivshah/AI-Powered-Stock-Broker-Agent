"""
app/schemas/schemas.py
Pydantic v2 request/response models — the API contract.

Matches the canonical ORM models in app/models/{user,holding,signal}.py,
including their enums (RiskTolerance, NotificationChannel, SignalAction,
SignalStatus, UserAction, SkipReason).
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.models.signal import SignalAction, SignalStatus, SkipReason, UserAction
from app.models.user import NotificationChannel, RiskTolerance


# ── Auth ──────────────────────────────────────────────────────────────────────

class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    full_name: str
    risk_tolerance: RiskTolerance = RiskTolerance.moderate
    investment_horizon_years: int = Field(default=3, ge=1, le=30)
    max_single_stock_pct: float = Field(default=20.0, gt=0, le=100)
    notification_channel: NotificationChannel = NotificationChannel.email


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: UUID
    email: EmailStr
    full_name: str
    risk_tolerance: RiskTolerance
    investment_horizon_years: int
    max_single_stock_pct: float
    notification_channel: NotificationChannel
    min_confidence_threshold: float
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


# ── Holdings ──────────────────────────────────────────────────────────────────

class HoldingLine(BaseModel):
    """Single stock row extracted by the LLM parser."""
    ticker: str = Field(description="Stock ticker symbol e.g. INFY, RELIANCE, AAPL")
    company_name: Optional[str] = None
    quantity: float = Field(gt=0)
    avg_cost_price: float = Field(gt=0)
    sector: Optional[str] = None
    exchange: Optional[str] = None


class ParsedHoldings(BaseModel):
    """Full LLM parser output for one document."""
    holdings: List[HoldingLine]
    currency: str = "INR"
    parse_confidence: float = Field(ge=0, le=1)
    warnings: List[str] = Field(default_factory=list)
    raw_text_excerpt: Optional[str] = None


class HoldingOut(BaseModel):
    id: UUID
    ticker: str
    company_name: Optional[str]
    quantity: float
    average_cost: float
    current_price: Optional[float]
    current_value: Optional[float]
    invested_value: float
    pnl: Optional[float]
    pnl_pct: Optional[float]
    weight_pct: Optional[float]
    sector: Optional[str]
    exchange: Optional[str]

    model_config = {"from_attributes": True}


class SnapshotOut(BaseModel):
    id: UUID
    source_filename: str
    source_format: str
    total_value: Optional[float]
    total_holdings: int
    parse_status: str
    created_at: datetime
    holdings: List[HoldingOut] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class PortfolioMetrics(BaseModel):
    """Computed portfolio summary returned after upload."""
    snapshot_id: str
    total_value_inr: float
    total_invested_inr: float
    total_unrealised_pnl: float
    total_unrealised_pnl_pct: float
    portfolio_beta: float
    diversification_score: float
    concentration_risk: str         # low | medium | high
    sector_distribution: Dict[str, float]
    top_holding_weight: float
    holdings_count: int


# ── Signals ───────────────────────────────────────────────────────────────────

class SignalOut(BaseModel):
    id: UUID
    ticker: str
    company_name: Optional[str]
    action: SignalAction
    confidence_pct: float
    signal_price: float
    target_price: Optional[float]
    stop_loss: Optional[float]
    rsi: Optional[float]
    macd_signal: Optional[str]
    sector: Optional[str]
    primary_reason: Optional[str]
    rationale: Optional[str]
    counter_argument: Optional[str]
    risk_flags: Optional[str]
    # Phase 2 fields
    agent_votes: Optional[str]
    agent_agreement: Optional[float]
    news_sentiment_score: Optional[float]
    news_headline_count: Optional[int]
    top_3_reasons_json: Optional[str]      # JSON string — parse for typed TopReason list
    status: SignalStatus
    expires_at: Optional[datetime]
    created_at: datetime

    model_config = {"from_attributes": True}


class SignalListOut(BaseModel):
    signals: List[SignalOut]
    structured: List[dict] = Field(default_factory=list)  # Part D StructuredSignalOutput
    generated_at: datetime
    snapshot_id: Optional[UUID] = None
    total_count: int


# ── Signal Outcome (Path A Feedback) ─────────────────────────────────────────

class SignalFeedbackIn(BaseModel):
    action_taken: UserAction
    skip_reason: Optional[SkipReason] = None
    qty_traded: Optional[float] = Field(default=None, gt=0)
    price_traded: Optional[float] = Field(default=None, gt=0)
    trade_timestamp: Optional[datetime] = None

    @model_validator(mode="after")
    def validate_payload(self) -> "SignalFeedbackIn":
        if self.action_taken == UserAction.skipped and not self.skip_reason:
            raise ValueError("skip_reason is required when action_taken is 'skipped'")
        if self.action_taken == UserAction.traded:
            if not self.qty_traded or not self.price_traded:
                raise ValueError("qty_traded and price_traded are required when action_taken is 'traded'")
        return self


class SignalFeedbackOut(BaseModel):
    signal_id: UUID
    action_taken: UserAction
    skip_reason: Optional[SkipReason]
    responded_at: datetime

    model_config = {"from_attributes": True}


# ── Generic responses ─────────────────────────────────────────────────────────

class MessageResponse(BaseModel):
    message: str


class ErrorResponse(BaseModel):
    detail: str
    error_code: Optional[str] = None