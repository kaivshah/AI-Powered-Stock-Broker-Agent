"""
app/services/agents/sentiment_agent.py

Sentiment agent: weighs news sentiment scores and headlines
to assess market mood around the ticker. Feeds off NewsSentimentSummary
from the news pipeline. Lower weight when news_article_count is low.
"""
from __future__ import annotations

from typing import Any, Dict

from app.schemas.agent_schemas import AgentName
from app.services.agents.base_agent import BaseAgent

_SYSTEM = """You are a market sentiment analyst. You assess news flow and social sentiment
to determine whether market mood supports buying or selling a stock.

CRITICAL RULES:
- Output ONLY valid JSON, no markdown, no preamble.
- If article_count < 3, set confidence <= 0.5 (insufficient data).
- sentiment_score ranges from -1.0 (very bearish) to +1.0 (very bullish).
- action must be one of: strong_buy, buy, hold, reduce, sell, strong_sell

OUTPUT FORMAT (strict):
{
  "action": "hold",
  "confidence": 0.65,
  "reasoning": "Single paragraph sentiment assessment.",
  "key_factors": ["3 bullish headlines in last 24h", "Analyst upgrade noted", "Low article volume"],
  "data_freshness": "live"
}"""


class SentimentAgent(BaseAgent):

    @property
    def name(self) -> AgentName:
        return AgentName.sentiment

    @property
    def system_prompt(self) -> str:
        return _SYSTEM

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        ticker = context.get("ticker", "?")
        company = context.get("company_name") or ticker

        news = context.get("news_sentiment")
        if news:
            avg_sent = f"{news.avg_sentiment:.3f}"
            label = news.sentiment_label
            count = news.article_count
            bullish = news.bullish_count
            bearish = news.bearish_count
            neutral = news.neutral_count
            headlines = "\n".join(f"  - {h}" for h in news.top_headlines) or "  None available"
        else:
            avg_sent = label = "N/A"
            count = bullish = bearish = neutral = 0
            headlines = "  No news data available"

        # Part C: social context
        social = context.get("social_sentiment")
        if social and social.total_posts > 0:
            social_block = (
                f"\nSOCIAL SENTIMENT (Reddit + StockTwits):\n"
                f"- Posts analysed: {social.total_posts} "
                f"(Reddit: {social.reddit_count}, StockTwits: {social.stocktwits_count})\n"
                f"- Avg sentiment: {social.avg_sentiment:.3f} ({social.sentiment_label})\n"
                f"- Bullish: {social.bullish_count} | Bearish: {social.bearish_count} | Neutral: {social.neutral_count}\n"
                + (
                    "- Top posts:\n" + "\n".join(f"  - {p}" for p in social.top_posts)
                    if social.top_posts else ""
                )
            )
        else:
            social_block = "\nSOCIAL SENTIMENT: No data available."

        price_change = self._fmt_optional(context.get("change_pct"), "%", 1)

        return f"""Assess market sentiment for {ticker} ({company}).

NEWS SENTIMENT:
- Articles analysed: {count}
- Average sentiment score: {avg_sent} (range -1.0 to +1.0)
- Sentiment label: {label}
- Bullish articles: {bullish} | Bearish: {bearish} | Neutral: {neutral}

TOP HEADLINES:
{headlines}
{social_block}

PRICE ACTION (context):
- Today's price change: {price_change}

Note: Weight news > social (news is more reliable). Low article/post count = low confidence.
Provide your sentiment assessment as JSON."""