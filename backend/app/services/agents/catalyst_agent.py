"""
app/services/agents/catalyst_agent.py

Catalyst agent: looks for near-term events that could move the stock —
earnings releases, macro events, sector rotation, price pattern breakouts.
Works from news headlines + price action. Lower base weight; high weight
when it detects high-conviction catalyst.
"""
from __future__ import annotations

from typing import Any, Dict

from app.schemas.agent_schemas import AgentName
from app.services.agents.base_agent import BaseAgent

_SYSTEM = """You are an event-driven trading specialist. You identify near-term catalysts
(earnings, regulatory decisions, macro events, sector rotation, technical breakouts)
that could cause a stock to move significantly in the next 1-5 days.

CRITICAL RULES:
- Output ONLY valid JSON, no markdown, no preamble.
- If no clear catalyst exists, vote hold with confidence 0.4-0.5.
- A strong identifiable catalyst (earnings tomorrow, major product launch) justifies confidence 0.8+.
- Price near 52w high breaking out = bullish catalyst. Near 52w low breaking down = bearish.
- action must be one of: strong_buy, buy, hold, reduce, sell, strong_sell

OUTPUT FORMAT (strict):
{
  "action": "buy",
  "confidence": 0.81,
  "reasoning": "Single paragraph catalyst assessment.",
  "key_factors": ["Stock within 2% of 52w high breakout", "Positive earnings revision in headlines", "Sector tailwind from rate cut"],
  "data_freshness": "live"
}"""


class CatalystAgent(BaseAgent):

    @property
    def name(self) -> AgentName:
        return AgentName.catalyst

    @property
    def system_prompt(self) -> str:
        return _SYSTEM

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        f = self._fmt_optional
        ticker = context.get("ticker", "?")
        company = context.get("company_name") or ticker
        sector = context.get("sector", "Unknown")

        price = f(context.get("current_price"))
        change = f(context.get("change_pct"), "%", 1)
        vol = f(context.get("annualised_volatility"), "", 3)

        curr = context.get("current_price")
        high = context.get("week52_high")
        low  = context.get("week52_low")
        from_high = f(((curr - high) / high * 100) if curr and high else None, "%", 1)
        from_low  = f(((curr - low)  / low  * 100) if curr and low  else None, "%", 1)

        # Extract headlines for catalyst scanning
        news = context.get("news_sentiment")
        headlines = ""
        if news and news.top_headlines:
            headlines = "\n".join(f"  - {h}" for h in news.top_headlines)
        else:
            headlines = "  No recent headlines available"

        macd = context.get("macd_signal", "N/A")
        rsi = f(context.get("rsi"), decimals=1)

        return f"""Identify near-term catalysts for {ticker} ({company}) in {sector}.

PRICE ACTION:
- Current price: {price}
- Today change: {change}
- 52w High distance: {from_high}
- 52w Low distance: {from_low}
- Volatility: {vol}
- RSI: {rsi} | MACD: {macd}

RECENT HEADLINES (scan for catalysts):
{headlines}

Look for: earnings dates, analyst upgrades/downgrades, product launches,
regulatory news, sector rotation signals, technical breakout/breakdown patterns.
Provide your catalyst assessment as JSON."""