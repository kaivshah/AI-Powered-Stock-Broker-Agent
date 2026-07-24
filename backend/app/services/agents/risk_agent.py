"""
app/services/agents/risk_agent.py

Risk agent: focuses on portfolio-level risk — concentration,
correlation, position sizing, downside protection.
Often votes conservatively; high weight in volatile markets.
"""
from __future__ import annotations

from typing import Any, Dict

from app.schemas.agent_schemas import AgentName
from app.services.agents.base_agent import BaseAgent

_SYSTEM = """You are a portfolio risk manager at a hedge fund.
You assess whether adding to, holding, or reducing a position makes sense
from a risk management perspective — concentration, volatility, drawdown, correlation.

CRITICAL RULES:
- Output ONLY valid JSON, no markdown, no preamble.
- Prioritise capital preservation over upside capture.
- weight_pct > 20% is high concentration — be cautious about buying more.
- pnl_pct < -15% without strong conviction = reduce/sell (stop-loss discipline).
- action must be one of: strong_buy, buy, hold, reduce, sell, strong_sell

OUTPUT FORMAT (strict):
{
  "action": "hold",
  "confidence": 0.72,
  "reasoning": "Single paragraph risk assessment.",
  "key_factors": ["Position already 22% of portfolio", "High beta stock in volatile market", "Tight stop suggested"],
  "data_freshness": "live"
}"""


class RiskAgent(BaseAgent):

    @property
    def name(self) -> AgentName:
        return AgentName.risk

    @property
    def system_prompt(self) -> str:
        return _SYSTEM

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        f = self._fmt_optional
        ticker = context.get("ticker", "?")
        company = context.get("company_name") or ticker

        weight = f(context.get("weight_pct"), "%", 1)
        pnl = f(context.get("pnl_pct", 0) * 100 if context.get("pnl_pct") else None, "%", 1)
        vol = f(context.get("annualised_volatility"), "", 3)
        beta = f(context.get("beta"), decimals=2)
        rsi = f(context.get("rsi"), decimals=1)

        pm = context.get("portfolio_metrics") or {}
        port_beta = f(pm.get("portfolio_beta"), decimals=2)
        diversification = f(pm.get("diversification_score"), decimals=2)
        concentration = pm.get("concentration_risk", "unknown")
        sector = context.get("sector", "Unknown")

        price = f(context.get("current_price"))
        w52h = f(context.get("week52_high"))
        w52l = f(context.get("week52_low"))

        # Compute distance from 52w high/low for drawdown context
        curr = context.get("current_price")
        high = context.get("week52_high")
        low  = context.get("week52_low")
        from_high = f(((curr - high) / high * 100) if curr and high else None, "%", 1)
        from_low  = f(((curr - low)  / low  * 100) if curr and low  else None, "%", 1)

        return f"""Assess portfolio risk for {ticker} ({company}, {sector}).

POSITION RISK:
- Portfolio weight: {weight}
- Unrealised P&L: {pnl}
- Annualised volatility: {vol}
- Beta: {beta}
- RSI: {rsi}

PRICE LEVELS:
- Current: {price}
- 52w High: {w52h} ({from_high} from high)
- 52w Low: {w52l} ({from_low} from low)

PORTFOLIO CONTEXT:
- Portfolio beta: {port_beta}
- Diversification score: {diversification} (0=concentrated, 1=diversified)
- Concentration risk: {concentration}

Provide your risk assessment as JSON."""