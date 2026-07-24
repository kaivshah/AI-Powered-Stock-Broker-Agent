"""
app/services/news/sentiment_scorer.py

Scores news articles for financial sentiment using Claude Haiku.
Groups articles by ticker → returns NewsSentimentSummary per ticker.

Scoring approach:
  - Batch up to 5 headlines per Claude call (cheap, fast with Haiku)
  - Each headline gets score -1.0 to +1.0
  - Aggregate to ticker-level summary
"""
from __future__ import annotations

import asyncio
import json
from typing import Dict, List, Optional

from anthropic import AsyncAnthropic

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.agent_schemas import NewsItem, NewsSentimentSummary

log = get_logger(__name__)

_SENTIMENT_SYSTEM = """You are a financial news sentiment analyser.
Score each headline for its likely impact on the mentioned stock's price.

Score range: -1.0 (very bearish) to +1.0 (very bullish). 0.0 = neutral.

Guidelines:
- Earnings beat / upgrade / buyback = +0.5 to +1.0
- Earnings miss / downgrade / regulatory probe = -0.5 to -1.0  
- New product / partnership = +0.2 to +0.6
- CEO exit / fraud allegation = -0.6 to -1.0
- General market news with no company-specific impact = -0.1 to +0.1

Output ONLY valid JSON array — one object per headline, same order as input:
[
  {"score": 0.7, "label": "positive"},
  {"score": -0.3, "label": "negative"},
  {"score": 0.1, "label": "neutral"}
]
Labels must be: very_positive, positive, neutral, negative, very_negative"""


def _label_from_score(score: float) -> str:
    if score >= 0.5:
        return "very_positive"
    if score >= 0.15:
        return "positive"
    if score <= -0.5:
        return "very_negative"
    if score <= -0.15:
        return "negative"
    return "neutral"


class SentimentScorer:
    """Scores news articles and produces per-ticker sentiment summaries."""

    BATCH_SIZE = 5   # headlines per Claude call
    MAX_TOKENS = 300

    def __init__(self):
        self._client: Optional[AsyncAnthropic] = None

    def _get_client(self) -> AsyncAnthropic:
        if self._client is None:
            self._client = AsyncAnthropic(api_key=settings.anthropic_api_key)
        return self._client

    async def score_all(
        self,
        news_by_ticker: Dict[str, List[NewsItem]],
    ) -> Dict[str, NewsSentimentSummary]:
        """
        Score all news articles for all tickers concurrently.
        Returns {ticker: NewsSentimentSummary}
        """
        sem = asyncio.Semaphore(3)  # max 3 concurrent Claude calls

        async def score_one(ticker: str, items: List[NewsItem]) -> tuple[str, NewsSentimentSummary]:
            async with sem:
                summary = await self._score_ticker(ticker, items)
                return ticker, summary

        tasks = [score_one(t, items) for t, items in news_by_ticker.items() if items]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        output: Dict[str, NewsSentimentSummary] = {}
        for result in results:
            if isinstance(result, Exception):
                log.warning("sentiment_score_error", error=str(result))
                continue
            ticker, summary = result
            output[ticker] = summary
            log.info(
                "sentiment_scored",
                ticker=ticker,
                articles=summary.article_count,
                avg=summary.avg_sentiment,
                label=summary.sentiment_label,
            )

        return output

    async def _score_ticker(self, ticker: str, items: List[NewsItem]) -> NewsSentimentSummary:
        """Score all articles for one ticker, return aggregated summary."""
        if not items:
            return self._empty_summary(ticker)

        # Score in batches
        all_scores: List[float] = []
        for i in range(0, len(items), self.BATCH_SIZE):
            batch = items[i:i + self.BATCH_SIZE]
            scores = await self._score_batch([item.title for item in batch])
            # Apply scores back to items
            for item, score in zip(batch, scores):
                item.sentiment_score = score
                all_scores.append(score)

        if not all_scores:
            return self._empty_summary(ticker)

        avg = sum(all_scores) / len(all_scores)
        avg = round(avg, 4)

        bullish = sum(1 for s in all_scores if s >= 0.15)
        bearish = sum(1 for s in all_scores if s <= -0.15)
        neutral = len(all_scores) - bullish - bearish

        # Top 3 headlines sorted by absolute sentiment score (most impactful first)
        sorted_items = sorted(items, key=lambda x: abs(x.sentiment_score or 0), reverse=True)
        top_headlines = [item.title for item in sorted_items[:3]]

        return NewsSentimentSummary(
            ticker=ticker,
            article_count=len(all_scores),
            avg_sentiment=avg,
            sentiment_label=_label_from_score(avg),
            top_headlines=top_headlines,
            bullish_count=bullish,
            bearish_count=bearish,
            neutral_count=neutral,
        )

    async def _score_batch(self, headlines: List[str]) -> List[float]:
        """
        Score a batch of headlines with one Claude Haiku call.
        Returns list of float scores, same length as input.
        Falls back to 0.0 on failure.
        """
        if not headlines:
            return []

        numbered = "\n".join(f"{i+1}. {h}" for i, h in enumerate(headlines))
        prompt = f"Score these {len(headlines)} financial headlines:\n\n{numbered}"

        try:
            client = self._get_client()
            response = await client.messages.create(
                model=settings.claude_haiku_model,
                max_tokens=self.MAX_TOKENS,
                system=_SENTIMENT_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = response.content[0].text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            data = json.loads(raw.strip())

            scores = []
            for item in data:
                s = float(item.get("score", 0.0))
                scores.append(max(-1.0, min(1.0, s)))

            # Pad if Claude returned fewer than expected
            while len(scores) < len(headlines):
                scores.append(0.0)

            return scores[:len(headlines)]

        except Exception as e:
            log.warning("sentiment_batch_failed", error=str(e), count=len(headlines))
            return [0.0] * len(headlines)

    @staticmethod
    def _empty_summary(ticker: str) -> NewsSentimentSummary:
        return NewsSentimentSummary(
            ticker=ticker,
            article_count=0,
            avg_sentiment=0.0,
            sentiment_label="neutral",
            top_headlines=[],
            bullish_count=0,
            bearish_count=0,
            neutral_count=0,
        )