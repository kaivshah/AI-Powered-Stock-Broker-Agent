# """
# app/services/agents/meta_agent.py

# Meta-agent: receives all 4 specialist votes and reconciles them
# into a final ConsensusResult using:
#   1. Weighted average score (weighted by each agent's confidence)
#   2. Agent agreement score
#   3. One final Claude call to write synthesised rationale

# Agent weights (Phase 2 defaults — Phase 4 will learn these from outcomes):
#   analyst:   0.35  (most data-rich)
#   sentiment: 0.25
#   risk:      0.25
#   catalyst:  0.15
# """
# from __future__ import annotations

# import json
# import math
# from datetime import datetime
# from typing import Any, Dict, List, Optional

# from anthropic import AsyncAnthropic

# from app.core.config import settings
# from app.core.logging import get_logger
# from app.models.signal import SignalAction
# from app.schemas.agent_schemas import (
#     AgentName,
#     AgentVote,
#     ConsensusResult,
#     VOTE_SCORES,
# )
# from app.services.agents.base_agent import get_client

# log = get_logger(__name__)

# # Default agent weights — Phase 4 replaces these with learned weights
# AGENT_WEIGHTS: Dict[str, float] = {
#     AgentName.analyst.value:   0.35,
#     AgentName.sentiment.value: 0.25,
#     AgentName.risk.value:      0.25,
#     AgentName.catalyst.value:  0.15,
# }

# # Score thresholds → final action
# _THRESHOLDS = [
#     ( 0.65,  1.0,  "buy",    SignalAction.buy),
#     ( 0.20,  0.65, "buy",    SignalAction.buy),
#     (-0.20,  0.20, "hold",   SignalAction.hold),
#     (-0.65, -0.20, "reduce", SignalAction.reduce),
#     (-1.0,  -0.65, "sell",   SignalAction.sell),
# ]

# _RATIONALE_SYSTEM = """You are a senior portfolio manager writing a concise signal report.
# You receive votes from 4 specialist agents and synthesise them into:
# - primary_reason: one sentence, 20 words max, suitable for a push notification
# - full_rationale: 2-3 paragraph synthesis reconciling all agent views
# - counter_argument: one paragraph steelmanning the opposite view
# - risk_flags: list of 0-3 specific risk warnings

# Output ONLY valid JSON:
# {
#   "primary_reason": "...",
#   "full_rationale": "...",
#   "counter_argument": "...",
#   "risk_flags": ["...", "..."]
# }"""


# class MetaAgent:
#     """Reconciles specialist votes into a final ConsensusResult."""

#     def __init__(self, agent_weights: Optional[Dict[str, float]] = None):
#         self.weights = agent_weights or AGENT_WEIGHTS

#     async def reconcile(
#         self,
#         ticker: str,
#         votes: List[AgentVote],
#         context: Dict[str, Any],
#     ) -> ConsensusResult:
#         """
#         Main entry point.
#         votes: list of AgentVote from each specialist (may be < 4 if some failed)
#         Returns ConsensusResult with full rationale.
#         """
#         if not votes:
#             return self._fallback_result(ticker, context)

#         # 1. Weighted average score
#         total_weight = 0.0
#         weighted_score = 0.0
#         for vote in votes:
#             w = self.weights.get(vote.agent, 0.15)
#             # Scale weight by agent's own confidence
#             effective_weight = w * vote.confidence
#             weighted_score += vote.score * effective_weight
#             total_weight += effective_weight

#         if total_weight > 0:
#             weighted_score = weighted_score / total_weight
#         weighted_score = max(-1.0, min(1.0, weighted_score))

#         # 2. Map score → action
#         final_action, signal_action = self._score_to_action(weighted_score)

#         # 3. Confidence: magnitude of score + agreement bonus
#         agreement = self._compute_agreement(votes)
#         base_confidence = 50.0 + abs(weighted_score) * 42.0
#         agreement_bonus = agreement * 8.0  # up to +8 pct for full agreement
#         final_confidence = min(95.0, base_confidence + agreement_bonus)

#         # 4. Dissenting agents
#         majority = final_action
#         dissenters = [
#             v.agent for v in votes
#             if self._action_direction(
#                 v.action.value if hasattr(v.action, "value") else v.action
#             ) != self._action_direction(majority)
#         ]   

#         # 5. Target + stop (from analyst context or volatility estimate)
#         target, stop = self._compute_levels(context, signal_action)

#         # 6. LLM rationale synthesis
#         rationale_data = await self._synthesise_rationale(ticker, votes, final_action, context)

#         # 7. News sentiment passthrough
#         news = context.get("news_sentiment")
#         news_score = news.avg_sentiment if news else None
#         news_count = news.article_count if news else 0

#         return ConsensusResult(
#             ticker=ticker,
#             final_action=final_action,
#             final_confidence_pct=round(final_confidence, 1),
#             weighted_score=round(weighted_score, 4),
#             agent_votes=votes,
#             agent_agreement=round(agreement, 3),
#             dissenting_agents=[d.value if hasattr(d, "value") else str(d) for d in dissenters],
#             primary_reason=rationale_data.get("primary_reason", f"{ticker} shows {final_action} signal."),
#             full_rationale=rationale_data.get("full_rationale", ""),
#             counter_argument=rationale_data.get("counter_argument", ""),
#             risk_flags=rationale_data.get("risk_flags", []),
#             target_price=target,
#             stop_loss=stop,
#             news_sentiment_score=news_score,
#             news_headline_count=news_count,
#             generated_at=datetime.utcnow(),
#         )

#     # ── Helpers ───────────────────────────────────────────────────────────────

#     def _score_to_action(self, score: float):
#         for lo, hi, action_str, signal_action in _THRESHOLDS:
#             if lo <= score <= hi:
#                 return action_str, signal_action
#         return "hold", SignalAction.hold

#     def _action_direction(self, action: str) -> int:
#         """1 = bullish, 0 = neutral, -1 = bearish."""
#         if action in ("strong_buy", "buy"):
#             return 1
#         if action in ("sell", "strong_sell", "reduce"):
#             return -1
#         return 0

#     def _compute_agreement(self, votes: List[AgentVote]) -> float:
#         if not votes:
#             return 0.0
#         directions = [
#             self._action_direction(
#                 v.action.value if hasattr(v.action, "value") else v.action
#             )
#             for v in votes
#         ]
#         bullish = directions.count(1)
#         bearish = directions.count(-1)
#         neutral = directions.count(0)
#         majority = max(bullish, bearish, neutral)
#         return majority / len(votes)

#     def _compute_levels(self, context: Dict[str, Any], action: SignalAction):
#         price = context.get("current_price")
#         if not price:
#             return None, None
#         vol = context.get("annualised_volatility") or 0.25
#         daily_move = vol / math.sqrt(252)
#         if action in (SignalAction.buy,):
#             return round(price * (1 + daily_move * 5), 2), round(price * (1 - daily_move * 2), 2)
#         if action in (SignalAction.sell, SignalAction.reduce):
#             return round(price * (1 - daily_move * 5), 2), round(price * (1 + daily_move * 2), 2)
#         return None, None

#     async def _synthesise_rationale(
#         self,
#         ticker: str,
#         votes: List[AgentVote],
#         final_action: str,
#         context: Dict[str, Any],
#     ) -> dict:
#         """One Claude call to write the human-readable synthesis."""
#         votes_summary = "\n".join(
#             f"- {v.agent.value if hasattr(v.agent, 'value') else v.agent} "
#             f"({v.action.value if hasattr(v.action, 'value') else v.action}, "
#             f"conf={v.confidence:.2f}): {v.reasoning[:200]}"
#             for v in votes
#         )

#         prompt = f"""Ticker: {ticker}
# Final consensus action: {final_action}
# Current price: {context.get('current_price', 'N/A')}

# AGENT VOTES:
# {votes_summary}

# Write the synthesised signal report as JSON."""

#         try:
#             client = get_client()
#             response = await client.messages.create(
#                 model=settings.claude_haiku_model,
#                 max_tokens=800,
#                 system=_RATIONALE_SYSTEM,
#                 messages=[{"role": "user", "content": prompt}],
#             )
#             raw = response.content[0].text.strip()
#             if raw.startswith("```"):
#                 raw = raw.split("```")[1]
#                 if raw.startswith("json"):
#                     raw = raw[4:]
#             return json.loads(raw.strip())
#         except Exception as e:
#             log.error("meta_rationale_failed", ticker=ticker, error=str(e))
#             return {
#                 "primary_reason": f"{ticker} consensus: {final_action}.",
#                 "full_rationale": " | ".join(v.reasoning[:100] for v in votes),
#                 "counter_argument": "Insufficient data for counter-argument.",
#                 "risk_flags": [],
#             }

#     def _fallback_result(self, ticker: str, context: Dict[str, Any]) -> ConsensusResult:
#         """Return neutral hold when all agents fail."""
#         log.warning("meta_agent_fallback", ticker=ticker)
#         return ConsensusResult(
#             ticker=ticker,
#             final_action="hold",
#             final_confidence_pct=50.0,
#             weighted_score=0.0,
#             agent_votes=[],
#             agent_agreement=0.0,
#             dissenting_agents=[],
#             primary_reason=f"{ticker}: insufficient data for signal.",
#             full_rationale="All agents failed to produce votes. Defaulting to HOLD.",
#             counter_argument="",
#             risk_flags=["Low data quality — treat with caution"],
#             generated_at=datetime.utcnow(),
#         )
"""
app/services/agents/meta_agent.py

Meta-agent: receives all 4 specialist votes and reconciles them
into a final ConsensusResult.

Agent weights (Phase 2 defaults — Phase 4 will learn from outcomes):
  analyst:   0.35
  sentiment: 0.25
  risk:      0.25
  catalyst:  0.15
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.logging import get_logger
from app.models.signal import SignalAction
from app.schemas.agent_schemas import (
    AgentName,
    AgentVote,
    ConsensusResult,
    TopReason,
    VOTE_SCORES,
)
from app.services.agents.base_agent import get_client

log = get_logger(__name__)

AGENT_WEIGHTS: Dict[str, float] = {
    AgentName.analyst.value:   0.35,
    AgentName.sentiment.value: 0.25,
    AgentName.risk.value:      0.25,
    AgentName.catalyst.value:  0.15,
}

_THRESHOLDS = [
    ( 0.65,  1.0,  "buy",    SignalAction.buy),
    ( 0.20,  0.65, "buy",    SignalAction.buy),
    (-0.20,  0.20, "hold",   SignalAction.hold),
    (-0.65, -0.20, "reduce", SignalAction.reduce),
    (-1.0,  -0.65, "sell",   SignalAction.sell),
]

_RATIONALE_SYSTEM = """You are a senior portfolio manager writing a structured signal report.
You receive votes from specialist agents and synthesise them.

Output ONLY valid JSON — no markdown, no preamble:
{
  "primary_reason": "One sentence max 20 words, push-notification safe.",
  "top_3_reasons": [
    {
      "rank": 1,
      "reason": "Max 60 chars. Most impactful factor.",
      "source": "analyst",
      "weight": 0.4,
      "bullish": true
    },
    {
      "rank": 2,
      "reason": "Second most impactful factor.",
      "source": "sentiment",
      "weight": 0.3,
      "bullish": true
    },
    {
      "rank": 3,
      "reason": "Third factor.",
      "source": "risk",
      "weight": 0.2,
      "bullish": false
    }
  ],
  "full_rationale": "One paragraph synthesis reconciling all agent views.",
  "counter_argument": "One paragraph steelmanning the opposite view.",
  "risk_flags": ["Specific risk 1", "Specific risk 2"]
}

Rules:
- source must be one of: analyst, sentiment, risk, catalyst, consensus
- weight is 0.0-1.0, should roughly sum to 1.0 across the 3 reasons
- bullish: true if this reason supports buying, false if it supports selling/reducing
- risk_flags: 0-3 items max, specific and actionable
- primary_reason: ≤20 words, no jargon, suitable for a mobile push notification"""


class MetaAgent:

    def __init__(self, agent_weights: Optional[Dict[str, float]] = None):
        self.weights = agent_weights or AGENT_WEIGHTS

    async def reconcile(
        self,
        ticker: str,
        votes: List[AgentVote],
        context: Dict[str, Any],
    ) -> ConsensusResult:
        if not votes:
            return self._fallback_result(ticker, context)

        # 1. Weighted average score
        total_weight = 0.0
        weighted_score = 0.0
        for vote in votes:
            w = self.weights.get(
                vote.agent.value if hasattr(vote.agent, "value") else vote.agent,
                0.15,
            )
            effective_weight = w * vote.confidence
            weighted_score  += vote.score * effective_weight
            total_weight    += effective_weight

        if total_weight > 0:
            weighted_score = weighted_score / total_weight
        weighted_score = max(-1.0, min(1.0, weighted_score))

        # 2. Map score → action
        final_action, signal_action = self._score_to_action(weighted_score)

        # 3. Confidence
        agreement      = self._compute_agreement(votes)
        base_conf      = 50.0 + abs(weighted_score) * 42.0
        final_conf     = min(95.0, base_conf + agreement * 8.0)

        # 4. Dissenters
        dissenters = [
            v.agent.value if hasattr(v.agent, "value") else v.agent
            for v in votes
            if self._action_direction(
                v.action.value if hasattr(v.action, "value") else v.action
            ) != self._action_direction(final_action)
        ]

        # 5. Target + stop
        target, stop = self._compute_levels(context, signal_action)

        # 6. LLM rationale — now returns top_3_reasons too
        rationale_data = await self._synthesise_rationale(
            ticker, votes, final_action, context
        )

        # 7. Parse top_3_reasons into typed TopReason objects
        top_3 = self._parse_top_3(rationale_data.get("top_3_reasons", []))

        # 8. News sentiment passthrough
        news       = context.get("news_sentiment")
        news_score = news.avg_sentiment    if news else None
        news_count = news.article_count    if news else 0

        return ConsensusResult(
            ticker                = ticker,
            final_action          = final_action,
            final_confidence_pct  = round(final_conf, 1),
            weighted_score        = round(weighted_score, 4),
            agent_votes           = votes,
            agent_agreement       = round(agreement, 3),
            dissenting_agents     = dissenters,
            primary_reason        = rationale_data.get(
                "primary_reason", f"{ticker} shows {final_action} signal."
            ),
            top_3_reasons         = top_3,
            full_rationale        = rationale_data.get("full_rationale", ""),
            counter_argument      = rationale_data.get("counter_argument", ""),
            risk_flags            = rationale_data.get("risk_flags", []),
            target_price          = target,
            stop_loss             = stop,
            news_sentiment_score  = news_score,
            news_headline_count   = news_count,
            generated_at          = datetime.utcnow(),
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _score_to_action(self, score: float):
        for lo, hi, action_str, signal_action in _THRESHOLDS:
            if lo <= score <= hi:
                return action_str, signal_action
        return "hold", SignalAction.hold

    def _action_direction(self, action: str) -> int:
        if action in ("strong_buy", "buy"):   return  1
        if action in ("sell", "strong_sell", "reduce"): return -1
        return 0

    def _compute_agreement(self, votes: List[AgentVote]) -> float:
        if not votes:
            return 0.0
        directions = [
            self._action_direction(
                v.action.value if hasattr(v.action, "value") else v.action
            )
            for v in votes
        ]
        majority = max(directions.count(1), directions.count(-1), directions.count(0))
        return majority / len(votes)

    def _compute_levels(self, context: Dict[str, Any], action: SignalAction):
        price = context.get("current_price")
        if not price:
            return None, None
        vol        = context.get("annualised_volatility") or 0.25
        daily_move = vol / math.sqrt(252)
        if action == SignalAction.buy:
            return (
                round(price * (1 + daily_move * 5), 2),
                round(price * (1 - daily_move * 2), 2),
            )
        if action in (SignalAction.sell, SignalAction.reduce):
            return (
                round(price * (1 - daily_move * 5), 2),
                round(price * (1 + daily_move * 2), 2),
            )
        return None, None

    def _parse_top_3(self, raw: list) -> List[TopReason]:
        """Convert raw list from LLM JSON into typed TopReason objects."""
        result = []
        for item in raw[:3]:
            try:
                result.append(TopReason(
                    rank    = int(item.get("rank", len(result) + 1)),
                    reason  = str(item.get("reason", ""))[:60],
                    source  = str(item.get("source", "consensus")),
                    weight  = float(item.get("weight", 0.33)),
                    bullish = bool(item.get("bullish", True)),
                ))
            except Exception:
                continue
        return result

    async def _synthesise_rationale(
        self,
        ticker: str,
        votes: List[AgentVote],
        final_action: str,
        context: Dict[str, Any],
    ) -> dict:
        votes_summary = "\n".join(
            f"- {v.agent.value if hasattr(v.agent, 'value') else v.agent} "
            f"({v.action.value if hasattr(v.action, 'value') else v.action}, "
            f"conf={v.confidence:.2f}): {v.reasoning[:200]}\n"
            f"  key_factors: {v.key_factors}"
            for v in votes
        )

        news = context.get("news_sentiment")
        social = context.get("social_sentiment")
        sentiment_ctx = ""
        if news:
            sentiment_ctx += f"\nNews sentiment: {news.avg_sentiment:.2f} ({news.sentiment_label}), {news.article_count} articles"
        if social and social.total_posts > 0:
            sentiment_ctx += f"\nSocial sentiment: {social.avg_sentiment:.2f} ({social.sentiment_label}), {social.total_posts} posts"

        prompt = f"""Ticker: {ticker}
Final consensus action: {final_action}
Current price: {context.get('current_price', 'N/A')}
Weighted score: {context.get('weighted_score', 'N/A')}{sentiment_ctx}

AGENT VOTES:
{votes_summary}

Write the full structured signal report as JSON with primary_reason, top_3_reasons, full_rationale, counter_argument, risk_flags."""

        try:
            from app.services.agents.base_agent import _GLOBAL_SEM
            async with _GLOBAL_SEM:
                client = get_client()
                response = await client.messages.create(
                    model=settings.claude_haiku_model,
                    max_tokens=900,
                    system=_RATIONALE_SYSTEM,
                    messages=[{"role": "user", "content": prompt}],
                )
            raw = response.content[0].text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            data = json.loads(raw.strip())
            log.info("meta_rationale_ok", ticker=ticker)
            return data
        except Exception as e:
            log.error("meta_rationale_failed", ticker=ticker, error=str(e))
            # Build fallback top_3 from agent key_factors
            top_3_fallback = []
            rank = 1
            for v in votes[:3]:
                if v.key_factors:
                    top_3_fallback.append({
                        "rank":    rank,
                        "reason":  v.key_factors[0][:60],
                        "source":  v.agent.value if hasattr(v.agent, "value") else v.agent,
                        "weight":  round(1 / max(len(votes), 1), 2),
                        "bullish": self._action_direction(
                            v.action.value if hasattr(v.action, "value") else v.action
                        ) >= 0,
                    })
                    rank += 1
            return {
                "primary_reason":  f"{ticker} consensus: {final_action}.",
                "top_3_reasons":   top_3_fallback,
                "full_rationale":  " | ".join(v.reasoning[:120] for v in votes),
                "counter_argument": "Insufficient data for counter-argument.",
                "risk_flags":      [],
            }

    def _fallback_result(self, ticker: str, context: Dict[str, Any]) -> ConsensusResult:
        log.warning("meta_agent_fallback", ticker=ticker)
        return ConsensusResult(
            ticker                = ticker,
            final_action          = "hold",
            final_confidence_pct  = 50.0,
            weighted_score        = 0.0,
            agent_votes           = [],
            agent_agreement       = 0.0,
            dissenting_agents     = [],
            primary_reason        = f"{ticker}: insufficient data for signal.",
            top_3_reasons         = [],
            full_rationale        = "All agents failed. Defaulting to HOLD.",
            counter_argument      = "",
            risk_flags            = ["Low data quality — treat with caution"],
            generated_at          = datetime.utcnow(),
        )