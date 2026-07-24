"""
app/services/agents/analyst_agent.py

Analyst agent: focuses on technical indicators (RSI, MACD, VWAP)
and available fundamental data (PE, beta, 52w range).
Most data-rich agent — forms the technical backbone of the consensus.
"""
from __future__ import annotations

from typing import Any, Dict

from app.schemas.agent_schemas import AgentName
from app.services.agents.base_agent import BaseAgent

_SYSTEM = """You are a senior quantitative analyst specializing in technical and fundamental stock analysis.
You receive market data for one stock and output a structured JSON trading recommendation.

CRITICAL RULES:
- Base decision ONLY on the data provided. Never hallucinate prices or metrics.
- Output ONLY valid JSON, no markdown, no preamble, no explanation outside JSON.
- confidence: float 0.0-1.0 (0.9+ only for very clear setups, 0.5 for unclear)
- action must be one of: strong_buy, buy, hold, reduce, sell, strong_sell

OUTPUT FORMAT (strict):
{
  "action": "buy",
  "confidence": 0.78,
  "reasoning": "Single paragraph technical assessment.",
  "key_factors": ["RSI oversold at 28", "MACD bullish crossover", "Price above VWAP"],
  "data_freshness": "live"
}"""


class AnalystAgent(BaseAgent):

    @property
    def name(self) -> AgentName:
        return AgentName.analyst

    @property
    def system_prompt(self) -> str:
        return _SYSTEM

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        f = self._fmt_optional
        ticker = context.get("ticker", "?")
        company = context.get("company_name") or ticker
        sector = context.get("sector", "Unknown")

        rsi = f(context.get("rsi"), decimals=1)
        macd = context.get("macd_signal", "N/A")
        vwap_rel = context.get("vwap_relation", "N/A")
        price = f(context.get("current_price"), "")
        change = f(context.get("change_pct"), "%", 1)
        vol = f(context.get("annualised_volatility"), "", 3)
        beta = f(context.get("beta"), decimals=2)
        pnl = f(context.get("pnl_pct", 0) * 100 if context.get("pnl_pct") else None, "%", 1)
        w52h = f(context.get("week52_high"))
        w52l = f(context.get("week52_low"))
        pe = f(context.get("pe_ratio"), decimals=1)

        return f"""Analyse {ticker} ({company}) in {sector} sector.

TECHNICAL DATA:
- Current price: {price}
- Today change: {change}
- RSI (14): {rsi}
- MACD signal: {macd}
- Price vs VWAP: {vwap_rel}
- 52w High: {w52h} | 52w Low: {w52l}
- Annualised volatility: {vol}
- Beta: {beta}

FUNDAMENTAL:
- PE ratio: {pe}

PORTFOLIO CONTEXT:
- Unrealised P&L on this position: {pnl}

Provide your technical + fundamental assessment as JSON."""