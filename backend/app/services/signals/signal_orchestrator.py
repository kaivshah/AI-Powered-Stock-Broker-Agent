"""
app/services/signals/signal_orchestrator.py

Phase 2 signal pipeline — Parts A, B, C, D.

Flow per holding:
  1. NewsFetcher      → raw articles per ticker          (Part B)
  2. SocialScraper    → Reddit + StockTwits posts        (Part C)
  3. SentimentScorer  → NewsSentimentSummary per ticker  (Part B)
  4. 4 agents concurrently (global semaphore, auto-retry on 429) (Part A)
  5. MetaAgent.reconcile() → ConsensusResult             (Part A)
  6. Build Signal ORM + StructuredSignalOutput           (Part D)
"""
from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from app.core.config import settings
from app.core.logging import get_logger
from app.models.holding import Holding
from app.models.signal import Signal, SignalAction, SignalStatus
from app.schemas.agent_schemas import (
    AgentScore,
    ConsensusResult,
    NewsSentimentSummary,
    SocialSentimentSummary,
    StructuredSignalOutput,
)
from app.services.agents.analyst_agent import AnalystAgent
from app.services.agents.catalyst_agent import CatalystAgent
from app.services.agents.meta_agent import AGENT_WEIGHTS, MetaAgent
from app.services.agents.risk_agent import RiskAgent
from app.services.agents.sentiment_agent import SentimentAgent
from app.services.market.market_data import MarketQuote
from app.services.news.news_fetcher import NewsFetcher
from app.services.news.sentiment_scorer import SentimentScorer
from app.services.news.social_scraper import SocialScraper

log = get_logger(__name__)


class SignalOrchestrator:

    def __init__(self):
        self.analyst      = AnalystAgent()
        self.sentiment    = SentimentAgent()
        self.risk         = RiskAgent()
        self.catalyst     = CatalystAgent()
        self.meta         = MetaAgent()
        self.news_fetcher = NewsFetcher()
        self.scorer       = SentimentScorer()
        self.social       = SocialScraper()

    async def generate(
        self,
        holdings: List[Holding],
        quotes: Dict[str, MarketQuote],
        snapshot_id,
        user_id,
        portfolio_metrics: Optional[dict] = None,
        min_confidence_pct: float = 65.0,
        db=None,
    ) -> tuple[List[Signal], List[StructuredSignalOutput]]:
        """
        Returns (signal_orm_list, structured_output_list).
        Both lists are same length and same order.

        Phase 4: if `db` is provided, loads per-user personalized agent
        weights (from UserAgentWeight table) instead of global defaults.
        Falls back to global AGENT_WEIGHTS if db is None or user has no
        weight history yet.
        """
        if not holdings:
            return [], []

        # Phase 4: load personalized weights for this user
        if db is not None:
            try:
                from app.services.evaluation.personalization import ensure_default_weights
                user_weights = await ensure_default_weights(user_id, db)
                self.meta = MetaAgent(agent_weights=user_weights)
                log.info("personalized_weights_loaded", user_id=str(user_id), weights=user_weights)
            except Exception as e:
                log.warning("personalized_weights_failed_using_default", error=str(e))
                self.meta = MetaAgent()

        tickers = [h.ticker for h in holdings]
        company_names = {h.ticker: h.company_name for h in holdings if h.company_name}
        yf_tickers = {
            h.ticker: quotes[h.ticker].yf_ticker
            for h in holdings
            if h.ticker in quotes and hasattr(quotes[h.ticker], "yf_ticker")
        }

        log.info("orchestrator_start", tickers=tickers, holdings=len(holdings))

        # -- Step 1+2: News + Social fetch concurrently --
        news_task   = self.news_fetcher.fetch_for_tickers(tickers, company_names, yf_tickers)
        social_task = self.social.fetch_all(tickers, company_names)

        news_by_ticker, social_by_ticker = await asyncio.gather(
            news_task, social_task, return_exceptions=True
        )
        if isinstance(news_by_ticker, Exception):
            log.warning("news_fetch_failed", error=str(news_by_ticker))
            news_by_ticker = {}
        if isinstance(social_by_ticker, Exception):
            log.warning("social_fetch_failed", error=str(social_by_ticker))
            social_by_ticker = {}

        # -- Step 3: Score news sentiment --
        try:
            sentiment_by_ticker = await self.scorer.score_all(news_by_ticker)
        except Exception as e:
            log.warning("sentiment_score_failed", error=str(e))
            sentiment_by_ticker = {}

        # -- Step 4+5+6: Process holdings concurrently (global sem in base_agent) --
        sem = asyncio.Semaphore(3)

        async def process(holding: Holding):
            async with sem:
                return await self._process_one(
                    holding=holding,
                    quote=quotes.get(holding.ticker),
                    news_sentiment=sentiment_by_ticker.get(holding.ticker),
                    social_sentiment=social_by_ticker.get(holding.ticker),
                    portfolio_metrics=portfolio_metrics or {},
                    snapshot_id=snapshot_id,
                    user_id=user_id,
                    min_confidence_pct=min_confidence_pct,
                )

        results = await asyncio.gather(*[process(h) for h in holdings], return_exceptions=True)

        signals: List[Signal] = []
        outputs: List[StructuredSignalOutput] = []
        for r in results:
            if isinstance(r, Exception):
                log.error("holding_process_error", error=str(r))
            elif r is not None:
                sig, out = r
                signals.append(sig)
                outputs.append(out)

        log.info("orchestrator_complete", holdings=len(holdings), signals=len(signals))
        return signals, outputs

    async def _process_one(
        self,
        holding: Holding,
        quote: Optional[MarketQuote],
        news_sentiment: Optional[NewsSentimentSummary],
        social_sentiment: Optional[SocialSentimentSummary],
        portfolio_metrics: dict,
        snapshot_id,
        user_id,
        min_confidence_pct: float,
    ) -> Optional[tuple[Signal, StructuredSignalOutput]]:
        ticker = holding.ticker
        if not quote or not quote.current_price:
            log.warning("no_quote_skip", ticker=ticker)
            return None

        context = self._build_context(
            holding, quote, news_sentiment, social_sentiment, portfolio_metrics
        )

        # 4 agents concurrently — rate limiting handled by global semaphore in base_agent
        votes_raw = await asyncio.gather(
            self.analyst.vote(context),
            self.sentiment.vote(context),
            self.risk.vote(context),
            self.catalyst.vote(context),
            return_exceptions=True,
        )
        valid_votes = [
            v for v in votes_raw
            if v is not None and not isinstance(v, Exception)
        ]

        if not valid_votes:
            log.warning("all_agents_failed_fallback", ticker=ticker)
            return self._fallback(holding, quote, snapshot_id, user_id)

        consensus = await self.meta.reconcile(
            ticker=ticker, votes=valid_votes, context=context
        )

        if consensus.final_confidence_pct < min_confidence_pct:
            log.debug("signal_below_threshold", ticker=ticker,
                      confidence=consensus.final_confidence_pct)
            return None

        signal = self._build_signal(
            consensus, holding, quote, social_sentiment, snapshot_id, user_id
        )
        structured = self._build_structured_output(
            consensus, holding, quote, news_sentiment, social_sentiment, signal
        )
        return signal, structured

    def _build_context(
        self,
        holding: Holding,
        quote: MarketQuote,
        news_sentiment: Optional[NewsSentimentSummary],
        social_sentiment: Optional[SocialSentimentSummary],
        portfolio_metrics: dict,
    ) -> dict:
        return {
            "ticker":                holding.ticker,
            "company_name":          holding.company_name,
            "sector":                holding.sector,
            "pnl_pct":               holding.pnl_pct,
            "weight_pct":            holding.weight_pct,
            "current_price":         quote.current_price,
            "change_pct":            quote.change_pct,
            "rsi":                   quote.rsi,
            "macd_signal":           quote.macd_signal,
            "vwap_relation":         quote.vwap_relation,
            "vwap":                  quote.vwap,
            "annualised_volatility": quote.annualised_volatility,
            "beta":                  quote.beta,
            "week52_high":           quote.week52_high,
            "week52_low":            quote.week52_low,
            "pe_ratio":              quote.pe_ratio,
            "news_sentiment":        news_sentiment,
            "social_sentiment":      social_sentiment,   # Part C
            "portfolio_metrics":     portfolio_metrics,
        }

    def _build_signal(
        self,
        consensus: ConsensusResult,
        holding: Holding,
        quote: MarketQuote,
        social: Optional[SocialSentimentSummary],
        snapshot_id,
        user_id,
    ) -> Signal:
        import json as _json
        now = datetime.now(timezone.utc)

        action_map = {
            "buy": SignalAction.buy, "hold": SignalAction.hold,
            "sell": SignalAction.sell, "reduce": SignalAction.reduce,
        }
        action = action_map.get(consensus.final_action, SignalAction.hold)

        # Serialise agent votes
        agent_votes_json = _json.dumps([
            {
                "agent":       v.agent.value if hasattr(v.agent, "value") else v.agent,
                "action":      v.action.value if hasattr(v.action, "value") else v.action,
                "confidence":  v.confidence,
                "score":       v.score,
                "reasoning":   v.reasoning,
                "key_factors": v.key_factors,
            }
            for v in consensus.agent_votes
        ])

        # Serialise top_3_reasons
        top_3_json = _json.dumps([
            {
                "rank":    r.rank,
                "reason":  r.reason,
                "source":  r.source,
                "weight":  r.weight,
                "bullish": r.bullish,
            }
            for r in consensus.top_3_reasons
        ])

        # Combined sentiment: 60% news + 40% social
        ns = consensus.news_sentiment_score
        ss = social.avg_sentiment if social and social.total_posts > 0 else None
        combined = None
        if ns is not None and ss is not None:
            combined = round(0.6 * ns + 0.4 * ss, 4)
        elif ns is not None:
            combined = ns

        return Signal(
            user_id             = user_id,
            snapshot_id         = snapshot_id,
            ticker              = holding.ticker,
            company_name        = holding.company_name,
            action              = action,
            confidence_pct      = consensus.final_confidence_pct,
            signal_price        = quote.current_price,
            target_price        = consensus.target_price,
            stop_loss           = consensus.stop_loss,
            rsi                 = quote.rsi,
            macd_signal         = quote.macd_signal,
            sector              = holding.sector,
            primary_reason      = consensus.primary_reason,
            rationale           = consensus.full_rationale,
            counter_argument    = consensus.counter_argument,
            risk_flags          = "\n".join(consensus.risk_flags) if consensus.risk_flags else None,
            agent_votes         = agent_votes_json,
            agent_agreement     = consensus.agent_agreement,
            news_sentiment_score= combined,
            news_headline_count = consensus.news_headline_count,
            top_3_reasons_json  = top_3_json,
            status              = SignalStatus.pending,
            expires_at          = now + timedelta(hours=settings.signal_expiry_hours),
        )

    def _build_structured_output(
        self,
        consensus: ConsensusResult,
        holding: Holding,
        quote: MarketQuote,
        news: Optional[NewsSentimentSummary],
        social: Optional[SocialSentimentSummary],
        signal: Signal,
    ) -> StructuredSignalOutput:
        """Part D: full typed structured output — replaces flat rationale."""

        # Risk/reward ratio
        rr = None
        if consensus.target_price and consensus.stop_loss and quote.current_price:
            upside   = abs(consensus.target_price   - quote.current_price)
            downside = abs(quote.current_price - consensus.stop_loss)
            if downside > 0:
                rr = round(upside / downside, 2)

        # Expected daily move
        vol           = quote.annualised_volatility
        expected_move = round(vol / math.sqrt(252) * 100, 2) if vol else None

        # Combined sentiment
        ns       = consensus.news_sentiment_score
        ss       = social.avg_sentiment if social and social.total_posts > 0 else None
        combined = None
        if ns is not None and ss is not None:
            combined = round(0.6 * ns + 0.4 * ss, 4)
        elif ns is not None:
            combined = ns

        # ── Typed AgentScore list (Part D) ────────────────────────────────
        agent_scores: List[AgentScore] = []
        for v in consensus.agent_votes:
            agent_name = v.agent.value if hasattr(v.agent, "value") else v.agent
            w = self.meta.weights.get(agent_name, AGENT_WEIGHTS.get(agent_name, 0.15))
            agent_scores.append(AgentScore(
                agent          = agent_name,
                action         = v.action.value if hasattr(v.action, "value") else v.action,
                confidence_pct = round(v.confidence * 100, 1),
                score          = v.score,
                weight_used    = w,
                weighted_contribution = round(v.score * w * v.confidence, 4),
                key_factors    = v.key_factors[:3],
                reasoning_snippet = v.reasoning[:120],
            ))

        # Data sources
        data_sources = ["yfinance"]
        if news and news.article_count > 0:
            data_sources.append("rss_news")
        if social and social.reddit_count > 0:
            data_sources.append("reddit")
        if social and social.stocktwits_count > 0:
            data_sources.append("stocktwits")

        return StructuredSignalOutput(
            ticker                  = holding.ticker,
            action                  = consensus.final_action,
            confidence_pct          = consensus.final_confidence_pct,
            signal_price            = quote.current_price,
            target_price            = consensus.target_price,
            stop_loss               = consensus.stop_loss,
            risk_reward_ratio       = rr,
            expected_move_pct       = expected_move,
            agent_agreement         = consensus.agent_agreement,
            weighted_score          = consensus.weighted_score,
            agent_scores            = agent_scores,             # typed Part D
            dissenting_agents       = consensus.dissenting_agents,
            primary_reason          = consensus.primary_reason,
            top_3_reasons           = consensus.top_3_reasons, # typed Part D
            full_rationale          = consensus.full_rationale,
            counter_argument        = consensus.counter_argument,
            risk_flags              = consensus.risk_flags,
            rsi                     = quote.rsi,
            macd_signal             = quote.macd_signal,
            sector                  = holding.sector,
            news_sentiment_score    = ns,
            news_headline_count     = news.article_count if news else 0,
            social_sentiment_score  = ss,
            social_post_count       = social.total_posts if social else 0,
            combined_sentiment_score= combined,
            generated_at            = datetime.now(timezone.utc),
            signal_id               = str(signal.id) if signal.id else None,
            data_sources            = data_sources,
        )

    def _fallback(
        self,
        holding: Holding,
        quote: MarketQuote,
        snapshot_id,
        user_id,
    ) -> Optional[tuple[Signal, StructuredSignalOutput]]:
        try:
            from app.services.signals.signal_generator import SignalGeneratorService
            gen = SignalGeneratorService()
            signals = gen.generate(
                holdings=[holding], quotes={holding.ticker: quote},
                snapshot_id=snapshot_id, user_id=user_id, min_confidence_pct=0.0,
            )
            if signals:
                sig = signals[0]
                sig.primary_reason = "[Fallback] " + (sig.primary_reason or "")
                out = StructuredSignalOutput(
                    ticker=holding.ticker,
                    action=sig.action.value,
                    confidence_pct=sig.confidence_pct,
                    signal_price=sig.signal_price or quote.current_price,
                    target_price=sig.target_price,
                    stop_loss=sig.stop_loss,
                    agent_agreement=0.0,
                    weighted_score=0.0,
                    primary_reason=sig.primary_reason or "",
                    full_rationale=sig.rationale or "",
                    counter_argument=sig.counter_argument or "",
                    risk_flags=[],
                    rsi=sig.rsi,
                    macd_signal=sig.macd_signal,
                    sector=sig.sector,
                    data_sources=["yfinance", "phase1_fallback"],
                )
                return sig, out
        except Exception as e:
            log.error("fallback_failed", ticker=holding.ticker, error=str(e))
        return None