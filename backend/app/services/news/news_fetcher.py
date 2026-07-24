"""
app/services/news/news_fetcher.py

Fetches recent financial news for a list of tickers via RSS feeds.
Free sources: Google Finance RSS, Yahoo Finance RSS, Economic Times RSS (India).
Returns list of NewsItem per ticker.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional

import feedparser
import httpx

from app.core.logging import get_logger
from app.schemas.agent_schemas import NewsItem

log = get_logger(__name__)

# RSS feed templates — {ticker} replaced at runtime
RSS_FEEDS = [
    # Google Finance news (works for most global tickers)
    "https://news.google.com/rss/search?q={query}+stock&hl=en-IN&gl=IN&ceid=IN:en",
    # Yahoo Finance
    "https://feeds.finance.yahoo.com/rss/2.0/headline?s={yf_ticker}&region=US&lang=en-US",
    # Economic Times (good for Indian stocks)
    "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/{ticker}.cms",
]

# Max age of articles to consider (hours)
MAX_AGE_HOURS = 48
# Max articles per ticker
MAX_ARTICLES = 10


class NewsFetcher:
    """
    Fetches news from multiple RSS sources for each ticker.
    Async-safe: uses httpx for async HTTP, feedparser for parsing.
    """

    def __init__(self, timeout: float = 8.0):
        self.timeout = timeout

    async def fetch_for_tickers(
        self,
        tickers: List[str],
        company_names: Optional[Dict[str, str]] = None,
        yf_tickers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, List[NewsItem]]:
        """
        Fetch news for multiple tickers concurrently.
        Returns {ticker: [NewsItem, ...]}
        """
        company_names = company_names or {}
        yf_tickers = yf_tickers or {}

        sem = asyncio.Semaphore(5)  # max 5 concurrent feed fetches

        async def fetch_one(ticker: str) -> tuple[str, List[NewsItem]]:
            async with sem:
                items = await self._fetch_ticker(
                    ticker,
                    company_names.get(ticker),
                    yf_tickers.get(ticker, ticker),
                )
                return ticker, items

        results = await asyncio.gather(*[fetch_one(t) for t in tickers], return_exceptions=True)

        output: Dict[str, List[NewsItem]] = {}
        for result in results:
            if isinstance(result, Exception):
                log.warning("news_fetch_error", error=str(result))
                continue
            ticker, items = result
            output[ticker] = items

        log.info("news_fetch_complete", tickers=len(tickers), total_articles=sum(len(v) for v in output.values()))
        return output

    async def _fetch_ticker(
        self,
        ticker: str,
        company_name: Optional[str],
        yf_ticker: str,
    ) -> List[NewsItem]:
        """Fetch + deduplicate articles for one ticker across all RSS feeds."""
        query = company_name or ticker
        # Strip exchange suffix for cleaner search query
        clean_ticker = ticker.replace(".NS", "").replace(".BO", "")

        feeds_to_try = [
            RSS_FEEDS[0].format(query=query.replace(" ", "+"), ticker=clean_ticker, yf_ticker=yf_ticker),
            RSS_FEEDS[1].format(query=query, ticker=clean_ticker, yf_ticker=yf_ticker),
        ]

        all_items: List[NewsItem] = []
        seen_titles: set = set()
        cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)

        for feed_url in feeds_to_try:
            try:
                raw = await self._fetch_feed(feed_url)
                if not raw:
                    continue

                parsed = feedparser.parse(raw)
                for entry in parsed.entries[:MAX_ARTICLES]:
                    title = entry.get("title", "").strip()
                    if not title or title in seen_titles:
                        continue

                    pub_at = self._parse_date(entry.get("published") or entry.get("updated"))
                    if pub_at and pub_at < cutoff:
                        continue  # Too old

                    seen_titles.add(title)
                    all_items.append(NewsItem(
                        title=title,
                        source=parsed.feed.get("title", feed_url.split("/")[2]),
                        url=entry.get("link", ""),
                        published_at=pub_at,
                        summary=self._clean_html(entry.get("summary", "")),
                        tickers_mentioned=[clean_ticker],
                    ))

            except Exception as e:
                log.debug("rss_feed_failed", ticker=ticker, url=feed_url[:60], error=str(e))
                continue

        return all_items[:MAX_ARTICLES]

    async def _fetch_feed(self, url: str) -> Optional[str]:
        """Fetch raw RSS XML with timeout."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                headers = {"User-Agent": "Mozilla/5.0 (compatible; StockBrokerAgent/1.0)"}
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    return resp.text
                return None
        except Exception:
            return None

    @staticmethod
    def _parse_date(date_str: Optional[str]) -> Optional[datetime]:
        if not date_str:
            return None
        try:
            dt = parsedate_to_datetime(date_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            try:
                # ISO format fallback
                return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            except Exception:
                return None

    @staticmethod
    def _clean_html(text: str) -> str:
        """Strip HTML tags from summary."""
        return re.sub(r"<[^>]+>", "", text).strip()[:500]