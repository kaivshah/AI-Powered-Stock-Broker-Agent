"""
app/schemas/agent_schemas.py
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class AgentName(str, Enum):
    analyst   = "analyst"
    sentiment = "sentiment"
    risk      = "risk"
    catalyst  = "catalyst"


class VoteAction(str, Enum):
    strong_buy  = "strong_buy"
    buy         = "buy"
    hold        = "hold"
    reduce      = "reduce"
    sell        = "sell"
    strong_sell = "strong_sell"


VOTE_SCORES: Dict[str, float] = {
    "strong_buy":   1.0,
    "buy":          0.5,
    "hold":         0.0,
    "reduce":      -0.5,
    "sell":        -0.75,
    "strong_sell": -1.0,
}


class AgentVote(BaseModel):
    agent:          AgentName
    action:         VoteAction
    confidence:     float = Field(ge=0.0, le=1.0)
    score:          float = Field(ge=-1.0, le=1.0)
    reasoning:      str
    key_factors:    List[str] = Field(default_factory=list)
    data_freshness: str = "live"
    generated_at:   datetime = Field(default_factory=datetime.utcnow)

    model_config = {"use_enum_values": True}


# ── Part D: typed per-agent score ─────────────────────────────────────────────

class AgentScore(BaseModel):
    agent:                 str
    action:                str
    confidence_pct:        float
    score:                 float
    weight_used:           float
    weighted_contribution: float
    key_factors:           List[str] = Field(default_factory=list)
    reasoning_snippet:     str = ""


# ── Part D: typed top reason ──────────────────────────────────────────────────

class TopReason(BaseModel):
    rank:    int
    reason:  str
    source:  str
    weight:  float
    bullish: bool


# ── Consensus ─────────────────────────────────────────────────────────────────

class ConsensusResult(BaseModel):
    ticker:               str
    final_action:         str
    final_confidence_pct: float
    weighted_score:       float
    agent_votes:          List[AgentVote]
    agent_agreement:      float
    dissenting_agents:    List[str]
    primary_reason:       str
    top_3_reasons:        List[TopReason] = Field(default_factory=list)
    full_rationale:       str
    counter_argument:     str
    risk_flags:           List[str]
    target_price:         Optional[float] = None
    stop_loss:            Optional[float] = None
    news_sentiment_score: Optional[float] = None
    news_headline_count:  int = 0
    generated_at:         datetime = Field(default_factory=datetime.utcnow)


# ── News ──────────────────────────────────────────────────────────────────────

class NewsItem(BaseModel):
    title:             str
    source:            str
    url:               str
    published_at:      Optional[datetime] = None
    summary:           Optional[str]      = None
    sentiment_score:   Optional[float]    = None
    relevance_score:   Optional[float]    = None
    tickers_mentioned: List[str]          = Field(default_factory=list)


class NewsSentimentSummary(BaseModel):
    ticker:          str
    article_count:   int
    avg_sentiment:   float
    sentiment_label: str
    top_headlines:   List[str] = Field(default_factory=list)
    bullish_count:   int = 0
    bearish_count:   int = 0
    neutral_count:   int = 0
    fetched_at:      datetime = Field(default_factory=datetime.utcnow)


# ── Part C: Social ────────────────────────────────────────────────────────────

class SocialPost(BaseModel):
    source:    str
    text:      str
    score:     float
    upvotes:   int = 0
    posted_at: Optional[datetime] = None
    url:       str = ""


class SocialSentimentSummary(BaseModel):
    ticker:           str
    total_posts:      int
    avg_sentiment:    float
    sentiment_label:  str
    bullish_count:    int
    bearish_count:    int
    neutral_count:    int
    reddit_count:     int
    stocktwits_count: int
    top_posts:        List[str] = Field(default_factory=list)
    fetched_at:       datetime  = Field(default_factory=datetime.utcnow)


# ── Part D: Full structured signal output ────────────────────────────────────

class StructuredSignalOutput(BaseModel):
    ticker:                  str
    action:                  str
    confidence_pct:          float
    signal_price:            float
    target_price:            Optional[float] = None
    stop_loss:               Optional[float] = None
    risk_reward_ratio:       Optional[float] = None
    expected_move_pct:       Optional[float] = None
    agent_agreement:         float
    weighted_score:          float
    agent_scores:            List[AgentScore]  = Field(default_factory=list)
    dissenting_agents:       List[str]         = Field(default_factory=list)
    primary_reason:          str
    top_3_reasons:           List[TopReason]   = Field(default_factory=list)
    full_rationale:          str
    counter_argument:        str
    risk_flags:              List[str]         = Field(default_factory=list)
    rsi:                     Optional[float]   = None
    macd_signal:             Optional[str]     = None
    sector:                  Optional[str]     = None
    news_sentiment_score:    Optional[float]   = None
    news_headline_count:     int = 0
    social_sentiment_score:  Optional[float]   = None
    social_post_count:       int = 0
    combined_sentiment_score: Optional[float]  = None
    generated_at:            datetime          = Field(default_factory=datetime.utcnow)
    signal_id:               Optional[str]     = None
    data_sources:            List[str]         = Field(default_factory=list)