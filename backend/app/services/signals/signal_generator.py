"""
app/services/signals/signal_generator.py

Core signal generation engine for Phase 1.
Combines technical indicators (RSI, MACD, VWAP) with portfolio-level
context (weight, P&L, concentration) to produce BUY / HOLD / SELL signals.

Operates against the canonical enum-based Signal model
(app.models.signal.Signal, SignalAction, SignalStatus) and the canonical
Holding model (average_cost, invested_value, pnl_pct, weight_pct).

Phase 2 will layer multi-agent AI reasoning on top of this.
Phase 1 provides a fully working deterministic baseline.

Signal logic summary:
  BUY  — oversold + bullish momentum + not already overweight in portfolio
  SELL — overbought + bearish momentum OR large unrealised loss
  HOLD — everything else
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from app.core.config import settings
from app.core.logging import get_logger
from app.models.holding import Holding
from app.models.signal import Signal, SignalAction, SignalStatus
from app.services.market.market_data import MarketQuote

log = get_logger(__name__)


# ── Scoring weights (Phase 1 — deterministic) ─────────────────────────────────
# Phase 2 replaces these with per-agent consensus weights learned from outcomes.

_W_RSI = 0.35         # RSI is the strongest short-term mean-reversion signal
_W_MACD = 0.30        # Trend direction confirmation
_W_VWAP = 0.15        # Intraday momentum
_W_PNL = 0.20         # Portfolio context (don't add to a losing position carelessly)


def _score_rsi(rsi: Optional[float]) -> float:
    """
    RSI signal score in [-1, 1].
    < 30  -> strong buy  (+1.0)
    30-45 -> mild buy    (+0.4)
    45-55 -> neutral     (0.0)
    55-70 -> mild sell   (-0.4)
    > 70  -> strong sell (-1.0)
    """
    if rsi is None:
        return 0.0
    if rsi < 30:
        return 1.0
    if rsi < 45:
        return 0.4
    if rsi <= 55:
        return 0.0
    if rsi <= 70:
        return -0.4
    return -1.0


def _score_macd(macd_signal: Optional[str]) -> float:
    """MACD direction -> score."""
    if macd_signal == "bullish":
        return 1.0
    if macd_signal == "bearish":
        return -1.0
    return 0.0


def _score_vwap(vwap_relation: Optional[str]) -> float:
    """Price vs VWAP -> score."""
    if vwap_relation == "above":
        return 0.5
    if vwap_relation == "below":
        return -0.5
    return 0.0


def _score_pnl(pnl_pct: Optional[float]) -> float:
    """
    Penalise adding to a position that is deeply negative,
    reward trimming positions with large gains.
    pnl_pct is a decimal e.g. -0.12 = -12%
    """
    if pnl_pct is None:
        return 0.0
    p = pnl_pct * 100  # convert to percent
    if p < -20:
        return -0.8   # deep loss -- avoid buying more
    if p < -10:
        return -0.3
    if p > 30:
        return -0.5   # large gain -- consider trimming
    if p > 15:
        return 0.0
    return 0.2        # modest profit -- healthy, neutral/slightly positive


def _composite_score(
    quote: MarketQuote,
    pnl_pct: Optional[float],
) -> float:
    """Weighted composite score in [-1, 1]."""
    score = (
        _W_RSI  * _score_rsi(quote.rsi)
        + _W_MACD * _score_macd(quote.macd_signal)
        + _W_VWAP * _score_vwap(quote.vwap_relation)
        + _W_PNL  * _score_pnl(pnl_pct)
    )
    return max(-1.0, min(1.0, score))


def _action_from_score(score: float) -> SignalAction:
    """Convert composite score to BUY / HOLD / SELL."""
    if score >= 0.30:
        return SignalAction.buy
    if score <= -0.30:
        return SignalAction.sell
    return SignalAction.hold


def _confidence_pct_from_score(score: float) -> float:
    """
    Map score magnitude to 50-95 confidence percent.
    Neutral scores -> low confidence (~50), extreme scores -> high (~92+).
    """
    abs_score = abs(score)
    # Linear interpolation: 0 -> 50, 0.3 -> 60, 1.0 -> 92
    return round(min(95.0, 50.0 + abs_score * 42.0), 1)


def _compute_target_and_stop(
    quote: MarketQuote,
    action: SignalAction,
):
    """
    Basic volatility-based target / stop loss.
    Uses annualised volatility to estimate expected daily move.
    Phase 2 will use ATR-based targets from intraday data.
    """
    price = quote.current_price
    if not price:
        return None, None

    daily_move = (quote.annualised_volatility or 0.20) / math.sqrt(252)

    if action == SignalAction.buy:
        target = round(price * (1 + daily_move * 5), 2)   # ~5-day target
        stop   = round(price * (1 - daily_move * 2), 2)   # 2-day stop
    elif action == SignalAction.sell:
        target = round(price * (1 - daily_move * 5), 2)
        stop   = round(price * (1 + daily_move * 2), 2)
    else:
        target = None
        stop = None

    return target, stop


def _build_top_reasons(
    action: SignalAction,
    quote: MarketQuote,
    pnl_pct: Optional[float],
) -> List[str]:
    """Generate up to 3 plain-English reasons for the signal."""
    reasons = []

    if quote.rsi is not None:
        if quote.rsi < 30:
            reasons.append(f"RSI at {quote.rsi:.1f} -- stock is oversold (strong buy zone)")
        elif quote.rsi > 70:
            reasons.append(f"RSI at {quote.rsi:.1f} -- stock is overbought (sell zone)")
        elif 30 <= quote.rsi <= 45 and action == SignalAction.buy:
            reasons.append(f"RSI at {quote.rsi:.1f} -- approaching oversold, momentum turning")

    if quote.macd_signal:
        if quote.macd_signal == "bullish":
            reasons.append("MACD crossed above signal line -- bullish momentum confirmed")
        elif quote.macd_signal == "bearish":
            reasons.append("MACD crossed below signal line -- bearish momentum confirmed")

    if quote.vwap_relation:
        if quote.vwap_relation == "above" and action == SignalAction.buy:
            reasons.append(f"Price trading above VWAP ({quote.vwap}) -- institutional buying evident")
        elif quote.vwap_relation == "below" and action == SignalAction.sell:
            reasons.append(f"Price below VWAP ({quote.vwap}) -- selling pressure dominant")

    if pnl_pct is not None:
        pct = pnl_pct * 100
        if pct < -15 and action == SignalAction.sell:
            reasons.append(f"Position down {abs(pct):.1f}% -- stop loss discipline recommended")
        elif pct > 25 and action == SignalAction.sell:
            reasons.append(f"Position up {pct:.1f}% -- consider booking partial profits")

    if quote.change_pct is not None and abs(quote.change_pct) > 3:
        reasons.append(f"Stock moved {quote.change_pct:+.1f}% today -- elevated momentum")

    return reasons[:3]


def _build_risk_flags(
    quote: MarketQuote,
    weight_pct: Optional[float],
) -> str:
    """
    Identify warning conditions. Returns a single newline-joined string
    since the canonical Signal model stores risk_flags as Text, not JSONB.
    """
    flags = []

    if weight_pct and weight_pct > 20.0:
        flags.append(f"High concentration: {weight_pct:.1f}% of portfolio -- adding more increases risk")

    if quote.annualised_volatility and quote.annualised_volatility > 0.50:
        flags.append(f"High volatility stock ({quote.annualised_volatility*100:.0f}% annualised) -- size position carefully")

    if quote.rsi and (quote.rsi > 75 or quote.rsi < 25):
        flags.append("Extreme RSI reading -- mean reversion risk, consider scaling in/out")

    if quote.beta and quote.beta > 1.5:
        flags.append(f"High beta ({quote.beta:.2f}) -- moves amplify market swings")

    return "\n".join(flags)


def _build_counter_argument(action: SignalAction, quote: MarketQuote) -> str:
    """Steelman the opposing view -- reduces overconfidence."""
    if action == SignalAction.buy:
        reasons = []
        if quote.macd_signal == "bearish":
            reasons.append("MACD remains bearish despite oversold RSI")
        if quote.vwap_relation == "below":
            reasons.append("price is still below VWAP suggesting selling pressure")
        if quote.change_pct and quote.change_pct < -2:
            reasons.append(f"stock fell {abs(quote.change_pct):.1f}% today -- momentum is negative")
        if reasons:
            return f"Bears would argue: {'; '.join(reasons)}. Wait for confirmation before buying."
        return "Bears would argue this is a value trap -- confirm with volume and sector trend."

    if action == SignalAction.sell:
        reasons = []
        if quote.rsi and quote.rsi < 40:
            reasons.append(f"RSI at {quote.rsi:.1f} suggests stock may already be oversold")
        if quote.macd_signal == "bullish":
            reasons.append("MACD is bullish -- selling into strength may be premature")
        if reasons:
            return f"Bulls would argue: {'; '.join(reasons)}. Consider holding with a tight stop."
        return "Bulls would argue the fundamentals are intact -- short-term weakness may be a buying dip."

    return "Both sides have merit -- monitor for a breakout in either direction before acting."


# -- Main service ---------------------------------------------------------------

class SignalGeneratorService:
    """
    Generates Signal objects from a list of Holdings + their MarketQuotes.
    Each Holding gets exactly one Signal per run.
    """

    def generate(
        self,
        holdings: List[Holding],
        quotes: Dict[str, MarketQuote],
        snapshot_id,
        user_id,
        min_confidence_pct: Optional[float] = None,
    ) -> List[Signal]:
        """
        Main entry point.
        Returns a list of Signal ORM objects (not yet persisted).

        snapshot_id / user_id should be the actual UUID objects (e.g. snapshot.id,
        user.id) -- Signal.snapshot_id and Signal.user_id are native UUID columns,
        so passing plain strings will fail to bind correctly against Postgres/SQLite.

        min_confidence_pct overrides the global settings threshold --
        used to apply a per-user confidence threshold (settings.signal_min_confidence
        is 0-1 scale; pass it as a percent e.g. user.min_confidence_threshold).
        """
        threshold = (
            min_confidence_pct
            if min_confidence_pct is not None
            else settings.signal_min_confidence * 100
        )

        signals: List[Signal] = []
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=settings.signal_expiry_hours)

        for holding in holdings:
            quote = quotes.get(holding.ticker)
            if not quote or not quote.current_price:
                log.warning("no_quote_for_holding", ticker=holding.ticker)
                continue

            score = _composite_score(quote, holding.pnl_pct)
            action = _action_from_score(score)
            confidence_pct = _confidence_pct_from_score(score)

            if confidence_pct < threshold:
                log.debug(
                    "signal_below_threshold",
                    ticker=holding.ticker,
                    confidence_pct=confidence_pct,
                    threshold=threshold,
                )
                continue

            target, stop_loss = _compute_target_and_stop(quote, action)
            top_reasons = _build_top_reasons(action, quote, holding.pnl_pct)
            risk_flags = _build_risk_flags(quote, holding.weight_pct)
            counter = _build_counter_argument(action, quote)
            primary_reason = top_reasons[0] if top_reasons else None

            signal = Signal(
                user_id=user_id,
                snapshot_id=snapshot_id,
                ticker=holding.ticker,
                company_name=holding.company_name,
                action=action,
                confidence_pct=confidence_pct,
                signal_price=quote.current_price,
                target_price=target,
                stop_loss=stop_loss,
                rsi=quote.rsi,
                macd_signal=quote.macd_signal,
                sector=holding.sector,
                primary_reason=primary_reason,
                rationale=self._build_rationale(action, holding.ticker, quote, top_reasons),
                counter_argument=counter,
                risk_flags=risk_flags or None,
                status=SignalStatus.pending,
                expires_at=expires_at,
            )

            signals.append(signal)
            log.info(
                "signal_generated",
                ticker=holding.ticker,
                action=action.value,
                confidence_pct=confidence_pct,
                score=round(score, 3),
            )

        log.info(
            "signals_batch_complete",
            total_holdings=len(holdings),
            signals_generated=len(signals),
            snapshot_id=str(snapshot_id),
        )
        return signals

    def _build_rationale(
        self,
        action: SignalAction,
        ticker: str,
        quote: MarketQuote,
        top_reasons: List[str],
    ) -> str:
        """Build a concise plain-English rationale string."""
        direction_word = {
            SignalAction.buy: "bullish",
            SignalAction.sell: "bearish",
            SignalAction.hold: "neutral",
            SignalAction.reduce: "cautious",
        }[action]

        parts = [
            f"{ticker} shows a {direction_word} setup today (RSI: {quote.rsi or 'N/A'}, "
            f"MACD: {quote.macd_signal or 'N/A'}, vs VWAP: {quote.vwap_relation or 'N/A'})."
        ]

        if top_reasons:
            parts.append("Key drivers: " + " | ".join(top_reasons[:2]) + ".")

        if action == SignalAction.buy and quote.current_price:
            if quote.change_pct:
                parts.append(f"Current price Rs.{quote.current_price:.2f}. Change today: {quote.change_pct:+.1f}%.")
            else:
                parts.append(f"Current price Rs.{quote.current_price:.2f}.")
        elif action == SignalAction.sell and quote.current_price:
            parts.append(f"Consider exiting near Rs.{quote.current_price:.2f}.")

        return " ".join(parts)
