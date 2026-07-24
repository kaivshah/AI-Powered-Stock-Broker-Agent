"""
app/services/news/social_scraper.py

Part C: Social signal scraper.
Sources:
  - Reddit: r/wallstreetbets, r/stocks, r/investing via public JSON API
    (no PRAW key needed for read-only JSON endpoints)
  - StockTwits: public stream API, no auth for basic ticker stream

Returns SocialSentimentSummary per ticker — fed into SentimentAgent context.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

import httpx

from app.core.logging import get_logger
from app.schemas.agent_schemas import SocialSentimentSummary, SocialPost

log = get_logger(__name__)

# Reddit subreddits to search
REDDIT_SUBS = ["wallstreetbets", "stocks", "investing", "SecurityAnalysis"]

# Max posts per source per ticker
MAX_POSTS = 25
MAX_AGE_HOURS = 24

# StockTwits base URL
STOCKTWITS_URL = "https://api.stocktwits.com/api/2/streams/symbol/{ticker}.json?limit=30"

# Reddit search URL — public JSON, no auth
REDDIT_SEARCH_URL = (
    "https://www.reddit.com/search.json"
    "?q={query}&sort=new&limit=25&t=day&type=link"
)

# Simple keyword lists for rule-based fallback scoring
_BULLISH_WORDS = {
    "bull", "bullish", "buy", "long", "calls", "moon", "pump",
    "breakout", "upside", "rally", "surge", "strong", "beat",
    "upgrade", "positive", "growth", "record", "profit", "green",
}
_BEARISH_WORDS = {
    "bear", "bearish", "sell", "short", "puts", "crash", "dump",
    "breakdown", "downside", "drop", "fall", "weak", "miss",
    "downgrade", "negative", "loss", "red", "bubble", "overvalued",
}


def _rule_score(text: str) -> float:
    """
    Fast rule-based sentiment score (-1 to +1).
    Used when Claude scoring is too expensive for social volume.
    """
    words = set(re.findall(r"\b\w+\b", text.lower()))
    bull = len(words & _BULLISH_WORDS)
    bear = len(words & _BEARISH_WORDS)
    total = bull + bear
    if total == 0:
        return 0.0
    return round((bull - bear) / total, 3)


def _label(score: float) -> str:
    if score >= 0.3:
        return "very_positive"
    if score >= 0.1:
        return "positive"
    if score <= -0.3:
        return "very_negative"
    if score <= -0.1:
        return "negative"
    return "neutral"


class SocialScraper:
    """
    Fetches Reddit + StockTwits posts for a list of tickers.
    Uses public APIs — no API keys required.
    Rule-based sentiment scoring (fast, no extra Claude calls).
    """

    def __init__(self, timeout: float = 8.0):
        self.timeout = timeout
        self._headers = {
            "User-Agent": "StockBrokerAgent/1.0 (research tool)",
            "Accept": "application/json",
        }

    async def fetch_all(
        self,
        tickers: List[str],
        company_names: Optional[Dict[str, str]] = None,
    ) -> Dict[str, "SocialSentimentSummary"]:
        """
        Fetch social sentiment for multiple tickers concurrently.
        Returns {ticker: SocialSentimentSummary}
        """
        company_names = company_names or {}
        sem = asyncio.Semaphore(4)

        async def fetch_one(ticker: str):
            async with sem:
                return ticker, await self._fetch_ticker(
                    ticker, company_names.get(ticker)
                )

        results = await asyncio.gather(
            *[fetch_one(t) for t in tickers], return_exceptions=True
        )

        output: Dict[str, SocialSentimentSummary] = {}
        for r in results:
            if isinstance(r, Exception):
                log.warning("social_fetch_error", error=str(r))
                continue
            ticker, summary = r
            output[ticker] = summary
            log.info(
                "social_sentiment_fetched",
                ticker=ticker,
                posts=summary.total_posts,
                score=summary.avg_sentiment,
                label=summary.sentiment_label,
            )
        return output

    async def _fetch_ticker(
        self, ticker: str, company_name: Optional[str]
    ) -> "SocialSentimentSummary":
        """Fetch Reddit + StockTwits posts for one ticker."""
        clean = ticker.replace(".NS", "").replace(".BO", "").replace(".L", "")

        reddit_posts, stocktwits_posts = await asyncio.gather(
            self._fetch_reddit(clean, company_name),
            self._fetch_stocktwits(clean),
            return_exceptions=True,
        )

        all_posts: List[SocialPost] = []
        if isinstance(reddit_posts, list):
            all_posts.extend(reddit_posts)
        if isinstance(stocktwits_posts, list):
            all_posts.extend(stocktwits_posts)

        return self._summarise(ticker, all_posts)

    async def _fetch_reddit(
        self, ticker: str, company_name: Optional[str]
    ) -> List["SocialPost"]:
        """Search Reddit for ticker mentions in last 24h."""
        query = f"{ticker} stock"
        url = REDDIT_SEARCH_URL.format(query=query.replace(" ", "+"))
        cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

        posts: List[SocialPost] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True
            ) as client:
                resp = await client.get(url, headers=self._headers)
                if resp.status_code != 200:
                    return []

                data = resp.json()
                children = data.get("data", {}).get("children", [])

                for child in children[:MAX_POSTS]:
                    post = child.get("data", {})
                    created = datetime.fromtimestamp(
                        post.get("created_utc", 0), tz=timezone.utc
                    )
                    if created < cutoff:
                        continue

                    title = post.get("title", "")
                    body = post.get("selftext", "")
                    text = f"{title} {body}".strip()
                    score = _rule_score(text)

                    posts.append(SocialPost(
                        source="reddit",
                        text=title[:280],
                        score=score,
                        upvotes=post.get("score", 0),
                        posted_at=created,
                        url=f"https://reddit.com{post.get('permalink', '')}",
                    ))

        except Exception as e:
            log.debug("reddit_fetch_failed", ticker=ticker, error=str(e))

        return posts

    async def _fetch_stocktwits(self, ticker: str) -> List["SocialPost"]:
        """Fetch StockTwits stream for ticker (public, no auth)."""
        url = STOCKTWITS_URL.format(ticker=ticker)
        posts: List[SocialPost] = []

        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True
            ) as client:
                resp = await client.get(url, headers=self._headers)
                if resp.status_code != 200:
                    return []

                data = resp.json()
                messages = data.get("messages", [])

                for msg in messages[:MAX_POSTS]:
                    body = msg.get("body", "")
                    # StockTwits provides sentiment label from user
                    st_sentiment = (
                        msg.get("entities", {})
                        .get("sentiment", {})
                        .get("basic")
                    )
                    if st_sentiment == "Bullish":
                        score = 0.6
                    elif st_sentiment == "Bearish":
                        score = -0.6
                    else:
                        score = _rule_score(body)

                    created_str = msg.get("created_at", "")
                    try:
                        created = datetime.fromisoformat(
                            created_str.replace("Z", "+00:00")
                        )
                    except Exception:
                        created = datetime.now(timezone.utc)

                    posts.append(SocialPost(
                        source="stocktwits",
                        text=body[:280],
                        score=score,
                        upvotes=msg.get("likes", {}).get("total", 0),
                        posted_at=created,
                        url="",
                    ))

        except Exception as e:
            log.debug("stocktwits_fetch_failed", ticker=ticker, error=str(e))

        return posts

    def _summarise(
        self, ticker: str, posts: List["SocialPost"]
    ) -> "SocialSentimentSummary":
        if not posts:
            return SocialSentimentSummary(
                ticker=ticker,
                total_posts=0,
                avg_sentiment=0.0,
                sentiment_label="neutral",
                bullish_count=0,
                bearish_count=0,
                neutral_count=0,
                reddit_count=0,
                stocktwits_count=0,
                top_posts=[],
            )

        scores = [p.score for p in posts]
        avg = round(sum(scores) / len(scores), 4)

        bullish  = sum(1 for s in scores if s >= 0.1)
        bearish  = sum(1 for s in scores if s <= -0.1)
        neutral  = len(scores) - bullish - bearish
        reddit   = sum(1 for p in posts if p.source == "reddit")
        stwits   = sum(1 for p in posts if p.source == "stocktwits")

        # Top 3 most upvoted posts
        top = sorted(posts, key=lambda p: p.upvotes, reverse=True)[:3]

        return SocialSentimentSummary(
            ticker=ticker,
            total_posts=len(posts),
            avg_sentiment=avg,
            sentiment_label=_label(avg),
            bullish_count=bullish,
            bearish_count=bearish,
            neutral_count=neutral,
            reddit_count=reddit,
            stocktwits_count=stwits,
            top_posts=[p.text for p in top],
        )