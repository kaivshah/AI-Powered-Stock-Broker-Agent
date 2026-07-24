"""
app/services/market/market_data.py

Market data service using yfinance.
- Fetches current price, 52w high/low, volume
- Computes RSI, MACD, VWAP from historical OHLCV
- Caches results in Redis to avoid hammering yfinance (rate limited)
- Handles both NSE (appends .NS) and NASDAQ/NYSE tickers

Cache strategy: 5-minute TTL for prices, 30-minute TTL for indicators
(indicators are computed from daily data — don't change intraday)
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pandas as pd
import redis.asyncio as aioredis
import yfinance as yf
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import settings
from app.core.exceptions import InvalidTickerError, MarketDataError
from app.core.logging import get_logger
from app.schemas.schemas import HoldingLine

log = get_logger(__name__)


# ── Redis client (module-level singleton) ─────────────────────────────────────

_redis: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


# ── Ticker normalisation ──────────────────────────────────────────────────────

def normalise_ticker(ticker: str, exchange: Optional[str] = None) -> str:
    """
    Convert broker ticker to yfinance format.
    NSE: INFY → INFY.NS
    BSE: 500209 → 500209.BO
    US:  AAPL → AAPL (no suffix)
    """
    ticker = ticker.upper().strip()
    exchange = (exchange or "").upper()

    # Already has suffix
    if "." in ticker:
        return ticker

    if exchange == "NSE" or (not exchange and not ticker.isdigit() and len(ticker) <= 10):
        # Heuristic: Indian equity tickers ≤10 chars with no dots → NSE
        return f"{ticker}.NS"
    elif exchange == "BSE":
        return f"{ticker}.BO"
    else:
        return ticker  # US exchange


# ── Market quote ─────────────────────────────────────────────────────────────

class MarketQuote:
    """Holds price and indicator data for one ticker."""
    __slots__ = [
        "ticker", "yf_ticker", "current_price", "prev_close",
        "change_pct", "volume", "avg_volume_10d",
        "week52_high", "week52_low",
        "rsi", "macd_line", "macd_signal_line", "macd_histogram",
        "macd_signal",   # bullish | bearish | neutral
        "vwap", "vwap_relation",  # above | below
        "beta", "annualised_volatility",
        "market_cap", "pe_ratio",
    ]

    def __init__(self, ticker: str, yf_ticker: str):
        self.ticker = ticker
        self.yf_ticker = yf_ticker
        self.current_price: Optional[float] = None
        self.prev_close: Optional[float] = None
        self.change_pct: Optional[float] = None
        self.volume: Optional[float] = None
        self.avg_volume_10d: Optional[float] = None
        self.week52_high: Optional[float] = None
        self.week52_low: Optional[float] = None
        self.rsi: Optional[float] = None
        self.macd_line: Optional[float] = None
        self.macd_signal_line: Optional[float] = None
        self.macd_histogram: Optional[float] = None
        self.macd_signal: Optional[str] = None
        self.vwap: Optional[float] = None
        self.vwap_relation: Optional[str] = None
        self.beta: Optional[float] = None
        self.annualised_volatility: Optional[float] = None
        self.market_cap: Optional[float] = None
        self.pe_ratio: Optional[float] = None

    def to_dict(self) -> dict:
        return {s: getattr(self, s) for s in self.__slots__}

    @classmethod
    def from_dict(cls, data: dict) -> "MarketQuote":
        obj = cls(data["ticker"], data["yf_ticker"])
        for k, v in data.items():
            if k in cls.__slots__:
                setattr(obj, k, v)
        return obj


# ── Technical indicator computation ──────────────────────────────────────────

def _compute_rsi(closes: pd.Series, period: int = 14) -> Optional[float]:
    """RSI using Wilder's smoothing."""
    if len(closes) < period + 1:
        return None
    delta = closes.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, float("inf"))
    rsi_series = 100 - (100 / (1 + rs))
    return round(float(rsi_series.iloc[-1]), 2)


def _compute_macd(closes: pd.Series) -> tuple[Optional[float], Optional[float], Optional[float], Optional[str]]:
    """MACD (12, 26, 9). Returns (macd, signal, histogram, direction_str)."""
    if len(closes) < 35:
        return None, None, None, None
    ema12 = closes.ewm(span=12, adjust=False).mean()
    ema26 = closes.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    histogram = macd_line - signal_line

    m = float(macd_line.iloc[-1])
    s = float(signal_line.iloc[-1])
    h = float(histogram.iloc[-1])

    # Crossover detection
    prev_h = float(histogram.iloc[-2]) if len(histogram) > 1 else 0
    if h > 0 and prev_h <= 0:
        direction = "bullish"
    elif h < 0 and prev_h >= 0:
        direction = "bearish"
    elif h > 0:
        direction = "bullish"
    else:
        direction = "bearish"

    return round(m, 4), round(s, 4), round(h, 4), direction


def _compute_vwap(df: pd.DataFrame) -> Optional[float]:
    """Intraday VWAP from daily OHLCV (approximation using typical price)."""
    if df.empty or "Volume" not in df.columns:
        return None
    typical = (df["High"] + df["Low"] + df["Close"]) / 3
    vwap = (typical * df["Volume"]).sum() / df["Volume"].sum()
    return round(float(vwap), 2) if not pd.isna(vwap) else None


def _compute_volatility(closes: pd.Series, window: int = 30) -> Optional[float]:
    """Annualised volatility from daily log returns."""
    if len(closes) < window:
        return None
    log_returns = closes.pct_change().dropna()
    vol = float(log_returns.tail(window).std() * (252 ** 0.5))
    return round(vol, 4)


# ── Fetcher ───────────────────────────────────────────────────────────────────

class MarketDataService:
    """
    Fetches price + technical data for a list of tickers.
    Uses Redis cache to reduce API calls.
    """

    PRICE_TTL = settings.market_cache_ttl_seconds          # 5 min
    INDICATOR_TTL = settings.market_cache_ttl_seconds * 6  # 30 min

    def __init__(self):
        self._cache: Optional[aioredis.Redis] = None

    async def _get_cache(self) -> Optional[aioredis.Redis]:
        if self._cache is None:
            try:
                client = aioredis.from_url(settings.redis_url, decode_responses=True)
                # Test the connection actually works
                await client.ping()
                self._cache = client
                log.info("redis_cache_connected", url=settings.redis_url)
            except Exception as e:
                log.warning("redis_unavailable_cache_disabled", error=str(e))
                self._cache = False  # sentinel: tried and failed
        # Return None if connection failed so callers skip cache
        return self._cache if self._cache else None
    # ── Public API ────────────────────────────────────────────────────────

    async def fetch_quotes(
    self,
    holdings: List[HoldingLine],
) -> Dict[str, MarketQuote]:
        """
        Fetch market quotes for all holdings.
        Returns dict of {original_ticker: MarketQuote}.
        Redis cache is optional -- if unavailable, fetches directly from yfinance.
        """
        results: Dict[str, MarketQuote] = {}
        cache = await self._get_cache()  # None if Redis unavailable

        cache_misses: List[tuple[str, str]] = []

        for h in holdings:
            yf_ticker = normalise_ticker(h.ticker, h.exchange)

            # Try cache only if Redis is available
            if cache:
                try:
                    cached_str = await cache.get(f"quote:{yf_ticker}")
                    if cached_str:
                        results[h.ticker] = MarketQuote.from_dict(json.loads(cached_str))
                        log.debug("cache_hit", ticker=yf_ticker)
                        continue
                except Exception:
                    pass  # Cache read failed -- treat as miss

            cache_misses.append((h.ticker, yf_ticker))

        # Fetch misses concurrently
        if cache_misses:
            fetched = await self._fetch_batch(cache_misses)
            for original, quote in fetched.items():
                results[original] = quote
                # Write to cache only if Redis is available
                if cache:
                    try:
                        await cache.setex(
                            f"quote:{quote.yf_ticker}",
                            self.PRICE_TTL,
                            json.dumps(quote.to_dict()),
                        )
                    except Exception:
                        pass  # Cache write failed -- not critical

        return results
    
    async def get_index_return(self, index_ticker: str = "^NSEI", days: int = 1) -> Optional[float]:
        """
        Fetch percentage return of an index over `days`.
        Used as baseline for outcome evaluation.
        Default: NIFTY 50
        """
        try:
            loop = asyncio.get_event_loop()
            data = await loop.run_in_executor(
                None,
                lambda: yf.download(index_ticker, period=f"{days + 5}d", progress=False, auto_adjust=True),
            )
            if data.empty or len(data) < 2:
                return None
            closes = data["Close"].squeeze()
            ret = float((closes.iloc[-1] - closes.iloc[-(days + 1)]) / closes.iloc[-(days + 1)])
            return round(ret, 6)
        except Exception as e:
            log.warning("index_fetch_failed", ticker=index_ticker, error=str(e))
            return None

    # ── Internal ──────────────────────────────────────────────────────────

    async def _fetch_batch(
        self,
        pairs: List[tuple[str, str]],
        concurrency: int = 5,
    ) -> Dict[str, MarketQuote]:
        """Fetch multiple tickers concurrently with a semaphore."""
        sem = asyncio.Semaphore(concurrency)
        results: Dict[str, MarketQuote] = {}

        async def fetch_one(original: str, yf_ticker: str):
            async with sem:
                quote = await self._fetch_single(original, yf_ticker)
                if quote:
                    results[original] = quote

        await asyncio.gather(*[fetch_one(o, y) for o, y in pairs])
        return results

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    async def _fetch_single(self, original: str, yf_ticker: str) -> Optional[MarketQuote]:
        """Fetch one ticker — runs yfinance in thread executor to stay async."""
        loop = asyncio.get_event_loop()

        try:
            # Download 6 months of daily OHLCV (enough for MACD + indicators)
            hist = await loop.run_in_executor(
                None,
                lambda: yf.download(
                    yf_ticker,
                    period="6mo",
                    interval="1d",
                    progress=False,
                    auto_adjust=True,
                ),
            )

            if hist.empty:
                log.warning("empty_yfinance_response", ticker=yf_ticker)
                return None

            # Flatten MultiIndex columns if present
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)

            ticker_obj = yf.Ticker(yf_ticker)
            info = await loop.run_in_executor(None, lambda: ticker_obj.info)

            closes = hist["Close"].squeeze().dropna()
            quote = MarketQuote(original, yf_ticker)

            # Price
            quote.current_price = round(float(closes.iloc[-1]), 2) if not closes.empty else None
            quote.prev_close = round(float(closes.iloc[-2]), 2) if len(closes) > 1 else None
            if quote.current_price and quote.prev_close:
                quote.change_pct = round(
                    (quote.current_price - quote.prev_close) / quote.prev_close * 100, 2
                )

            # Volume
            volumes = hist["Volume"].squeeze()
            quote.volume = int(volumes.iloc[-1]) if not volumes.empty else None
            quote.avg_volume_10d = int(volumes.tail(10).mean()) if len(volumes) >= 10 else None

            # 52-week range
            quote.week52_high = round(float(hist["High"].squeeze().tail(252).max()), 2)
            quote.week52_low = round(float(hist["Low"].squeeze().tail(252).min()), 2)

            # Technical indicators
            quote.rsi = _compute_rsi(closes)
            ml, sl, mh, md = _compute_macd(closes)
            quote.macd_line = ml
            quote.macd_signal_line = sl
            quote.macd_histogram = mh
            quote.macd_signal = md

            quote.vwap = _compute_vwap(hist.tail(20))
            if quote.current_price and quote.vwap:
                quote.vwap_relation = "above" if quote.current_price >= quote.vwap else "below"

            quote.annualised_volatility = _compute_volatility(closes)

            # Fundamental data from yfinance info
            quote.beta = info.get("beta")
            quote.market_cap = info.get("marketCap")
            quote.pe_ratio = info.get("trailingPE")

            log.debug("quote_fetched", ticker=yf_ticker, price=quote.current_price, rsi=quote.rsi)
            return quote

        except Exception as e:
            log.error("fetch_single_failed", ticker=yf_ticker, error=str(e))
            return None
