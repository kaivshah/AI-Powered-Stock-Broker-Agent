"""
tests/test_phase1.py

Phase 1 test suite -- covers:
  - Signal scoring logic (unit tests, no network/DB)
  - Portfolio metrics computation (unit tests)
  - Holdings parser output validation (unit tests, mocked Claude)
  - Auth utilities (hash/verify, JWT)
  - Ticker normalisation

Run with:
    pytest tests/test_phase1.py -v
"""
from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# -- Signal Generator Tests ------------------------------------------------------

class TestSignalScoring:
    """Unit tests for the signal scoring functions -- zero network/DB deps."""

    def setup_method(self):
        from app.services.signals.signal_generator import (
            _score_rsi,
            _score_macd,
            _score_vwap,
            _score_pnl,
            _composite_score,
            _action_from_score,
            _confidence_pct_from_score,
        )
        from app.models.signal import SignalAction

        self.score_rsi = _score_rsi
        self.score_macd = _score_macd
        self.score_vwap = _score_vwap
        self.score_pnl = _score_pnl
        self.composite = _composite_score
        self.action = _action_from_score
        self.confidence = _confidence_pct_from_score
        self.SignalAction = SignalAction

        from app.services.market.market_data import MarketQuote
        self.MarketQuote = MarketQuote

    def _quote(self, ticker="TEST"):
        return self.MarketQuote(ticker, f"{ticker}.NS")

    # RSI scoring
    def test_rsi_oversold_returns_strong_buy(self):
        assert self.score_rsi(25.0) == 1.0

    def test_rsi_overbought_returns_strong_sell(self):
        assert self.score_rsi(75.0) == -1.0

    def test_rsi_neutral_returns_zero(self):
        assert self.score_rsi(50.0) == 0.0

    def test_rsi_none_returns_zero(self):
        assert self.score_rsi(None) == 0.0

    def test_rsi_mild_buy_range(self):
        assert self.score_rsi(38.0) == 0.4

    # MACD scoring
    def test_macd_bullish(self):
        assert self.score_macd("bullish") == 1.0

    def test_macd_bearish(self):
        assert self.score_macd("bearish") == -1.0

    def test_macd_none(self):
        assert self.score_macd(None) == 0.0

    # VWAP scoring
    def test_vwap_above(self):
        assert self.score_vwap("above") == 0.5

    def test_vwap_below(self):
        assert self.score_vwap("below") == -0.5

    # P&L scoring
    def test_pnl_deep_loss_penalises(self):
        assert self.score_pnl(-0.25) == -0.8

    def test_pnl_large_gain_suggests_trim(self):
        assert self.score_pnl(0.35) == -0.5

    def test_pnl_modest_profit_is_neutral_positive(self):
        assert self.score_pnl(0.05) == 0.2

    # Composite score -> action
    def test_strong_buy_signal(self):
        q = self._quote("INFY")
        q.rsi = 28.0
        q.macd_signal = "bullish"
        q.vwap_relation = "above"
        score = self.composite(q, -0.02)
        assert score > 0.30
        assert self.action(score) == self.SignalAction.buy

    def test_strong_sell_signal(self):
        q = self._quote("INFY")
        q.rsi = 78.0
        q.macd_signal = "bearish"
        q.vwap_relation = "below"
        score = self.composite(q, 0.0)
        assert score < -0.30
        assert self.action(score) == self.SignalAction.sell

    def test_neutral_signal_is_hold(self):
        q = self._quote("TCS")
        q.rsi = 50.0
        q.macd_signal = None
        q.vwap_relation = None
        score = self.composite(q, 0.05)
        assert self.action(score) == self.SignalAction.hold

    # Confidence
    def test_confidence_at_zero_is_50pct(self):
        assert self.confidence(0.0) == 50.0

    def test_confidence_at_max_below_95pct(self):
        assert self.confidence(1.0) <= 95.0

    def test_confidence_scales_with_score(self):
        assert self.confidence(0.80) > self.confidence(0.10)

    def test_confidence_symmetric(self):
        assert self.confidence(0.50) == self.confidence(-0.50)


# -- Portfolio Metrics Tests -------------------------------------------------------

class TestPortfolioMetrics:

    def _make_holding(self, ticker, qty, cost, sector="IT"):
        h = MagicMock()
        h.ticker = ticker
        h.quantity = qty
        h.average_cost = cost
        h.sector = sector
        h.current_price = None
        h.current_value = None
        h.pnl = None
        h.pnl_pct = None
        h.weight_pct = None
        h.invested_value = qty * cost
        return h

    def _make_quote(self, price, beta=1.0):
        q = MagicMock()
        q.current_price = price
        q.beta = beta
        return q

    def test_total_invested_correct(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        h1 = self._make_holding("INFY", 100, 1500)
        h2 = self._make_holding("TCS", 50, 3400)
        quotes = {"INFY": self._make_quote(1600), "TCS": self._make_quote(3500)}
        metrics = compute_portfolio_metrics([h1, h2], quotes, "test-snap-id")
        assert metrics.total_invested_inr == pytest.approx(100 * 1500 + 50 * 3400, rel=1e-3)

    def test_positive_pnl_when_price_above_cost(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        h = self._make_holding("INFY", 100, 1500)
        quotes = {"INFY": self._make_quote(1600)}
        metrics = compute_portfolio_metrics([h], quotes, "snap")
        assert metrics.total_unrealised_pnl == pytest.approx(100 * 100, rel=1e-3)
        assert metrics.total_unrealised_pnl_pct > 0

    def test_negative_pnl_when_price_below_cost(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        h = self._make_holding("INFY", 100, 1500)
        quotes = {"INFY": self._make_quote(1400)}
        metrics = compute_portfolio_metrics([h], quotes, "snap")
        assert metrics.total_unrealised_pnl < 0

    def test_diversification_single_sector_is_low(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        holdings = [
            self._make_holding("INFY", 100, 1500, "IT"),
            self._make_holding("TCS", 50, 3400, "IT"),
            self._make_holding("WIPRO", 200, 400, "IT"),
        ]
        quotes = {
            "INFY": self._make_quote(1500),
            "TCS": self._make_quote(3400),
            "WIPRO": self._make_quote(400),
        }
        metrics = compute_portfolio_metrics(holdings, quotes, "snap")
        assert metrics.diversification_score < 0.60

    def test_diversification_spread_across_sectors_is_high(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        holdings = [
            self._make_holding("INFY", 50, 1500, "IT"),
            self._make_holding("DRREDDY", 20, 5000, "Pharma"),
            self._make_holding("HDFC", 30, 1600, "Banking"),
            self._make_holding("RELIANCE", 10, 2400, "Energy"),
        ]
        prices = {"INFY": 1500, "DRREDDY": 5000, "HDFC": 1600, "RELIANCE": 2400}
        quotes = {k: self._make_quote(v) for k, v in prices.items()}
        metrics = compute_portfolio_metrics(holdings, quotes, "snap")
        assert metrics.diversification_score > 0.60

    def test_concentration_risk_high_when_single_stock_dominates(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        holdings = [
            self._make_holding("INFY", 1000, 1500, "IT"),
            self._make_holding("TCS", 5, 3400, "IT"),
        ]
        quotes = {"INFY": self._make_quote(1500), "TCS": self._make_quote(3400)}
        metrics = compute_portfolio_metrics(holdings, quotes, "snap")
        assert metrics.concentration_risk == "high"

    def test_hhi_diversification_formula(self):
        from app.services.signals.portfolio_metrics import _hhi_diversification_score
        equal = {"IT": 0.25, "Pharma": 0.25, "Banking": 0.25, "Energy": 0.25}
        score = _hhi_diversification_score(equal)
        assert score == pytest.approx(1 - 4 * (0.25 ** 2), rel=1e-3)
        assert score > 0.70

        dominant = {"IT": 0.90, "Pharma": 0.10}
        assert _hhi_diversification_score(dominant) < 0.30

    def test_weight_pct_sums_close_to_100(self):
        from app.services.signals.portfolio_metrics import compute_portfolio_metrics
        holdings = [
            self._make_holding("INFY", 50, 1500, "IT"),
            self._make_holding("TCS", 20, 3200, "IT"),
        ]
        quotes = {"INFY": self._make_quote(1500), "TCS": self._make_quote(3200)}
        compute_portfolio_metrics(holdings, quotes, "snap")
        total_weight = sum(h.weight_pct for h in holdings)
        assert total_weight == pytest.approx(100.0, abs=0.5)


# -- Holdings Parser Tests (mocked Claude) ----------------------------------------

class TestHoldingsParser:

    @pytest.mark.asyncio
    async def test_parse_csv_returns_holdings(self):
        from app.services.parser.holdings_parser import HoldingsParserService

        mock_response_data = {
            "holdings": [
                {
                    "ticker": "INFY",
                    "company_name": "Infosys Ltd",
                    "quantity": 50.0,
                    "avg_cost_price": 1420.50,
                    "sector": "Information Technology",
                    "exchange": "NSE",
                },
                {
                    "ticker": "TCS",
                    "company_name": "Tata Consultancy Services",
                    "quantity": 20.0,
                    "avg_cost_price": 3200.0,
                    "sector": "Information Technology",
                    "exchange": "NSE",
                },
            ],
            "currency": "INR",
            "parse_confidence": 0.95,
            "warnings": [],
            "raw_text_excerpt": "Holdings as on 01-Jun-2025",
        }

        mock_content = MagicMock()
        mock_content.text = json.dumps(mock_response_data)
        mock_msg = MagicMock()
        mock_msg.content = [mock_content]

        with patch("app.services.parser.holdings_parser.AsyncAnthropic") as MockClient:
            instance = AsyncMock()
            instance.messages.create = AsyncMock(return_value=mock_msg)
            MockClient.return_value = instance

            csv_content = b"ticker,quantity,avg_cost\nINFY,50,1420.50\nTCS,20,3200\n"
            parser = HoldingsParserService()
            result = await parser.parse(filename="holdings.csv", file_bytes=csv_content)

        assert len(result.holdings) == 2
        assert result.holdings[0].ticker == "INFY"
        assert result.holdings[0].quantity == 50.0
        assert result.holdings[1].ticker == "TCS"
        assert result.parse_confidence == 0.95
        assert result.currency == "INR"

    @pytest.mark.asyncio
    async def test_parse_raises_on_empty_holdings(self):
        from app.services.parser.holdings_parser import HoldingsParserService
        from app.core.exceptions import EmptyHoldingsError

        mock_response_data = {
            "holdings": [],
            "currency": "INR",
            "parse_confidence": 0.30,
            "warnings": ["No stock positions found in document"],
            "raw_text_excerpt": "Account statement...",
        }
        mock_content = MagicMock()
        mock_content.text = json.dumps(mock_response_data)
        mock_msg = MagicMock()
        mock_msg.content = [mock_content]

        with patch("app.services.parser.holdings_parser.AsyncAnthropic") as MockClient:
            instance = AsyncMock()
            instance.messages.create = AsyncMock(return_value=mock_msg)
            MockClient.return_value = instance

            parser = HoldingsParserService()
            with pytest.raises(EmptyHoldingsError):
                await parser.parse(filename="empty.csv", file_bytes=b"Account statement")

    @pytest.mark.asyncio
    async def test_parse_unsupported_file_type(self):
        from app.services.parser.holdings_parser import HoldingsParserService
        from app.core.exceptions import UnsupportedFileTypeError

        parser = HoldingsParserService()
        with pytest.raises(UnsupportedFileTypeError):
            await parser.parse(filename="holdings.txt", file_bytes=b"some data")


# -- Signal Generator Integration Test (mocked) -----------------------------------

class TestSignalGeneratorIntegration:

    def _make_holding_orm(self, ticker, qty, cost, pnl_pct=0.0):
        h = MagicMock()
        h.ticker = ticker
        h.quantity = qty
        h.average_cost = cost
        h.pnl_pct = pnl_pct
        h.weight_pct = 15.0
        h.sector = "IT"
        h.company_name = f"{ticker} Ltd"
        return h

    def _make_quote(self, ticker, price, rsi, macd_signal, vwap_relation, vol=0.25):
        q = MagicMock()
        q.current_price = price
        q.rsi = rsi
        q.macd_signal = macd_signal
        q.vwap_relation = vwap_relation
        q.annualised_volatility = vol
        q.vwap = price * 0.98
        q.change_pct = 0.5
        q.beta = 1.1
        return q

    def test_generates_buy_signal_for_oversold_stock(self):
        from app.services.signals.signal_generator import SignalGeneratorService
        from app.models.signal import SignalAction

        holdings = [self._make_holding_orm("INFY", 50, 1500)]
        quotes = {
            "INFY": self._make_quote("INFY", 1420, rsi=28, macd_signal="bullish", vwap_relation="above")
        }

        gen = SignalGeneratorService()
        signals = gen.generate(holdings, quotes, "snap-id", "user-id", min_confidence_pct=0.0)

        assert len(signals) == 1
        assert signals[0].action == SignalAction.buy
        assert signals[0].ticker == "INFY"
        assert signals[0].confidence_pct >= 60.0
        assert signals[0].rationale is not None
        assert signals[0].counter_argument is not None

    def test_generates_sell_signal_for_overbought_stock(self):
        from app.services.signals.signal_generator import SignalGeneratorService
        from app.models.signal import SignalAction

        holdings = [self._make_holding_orm("TCS", 30, 3200)]
        quotes = {
            "TCS": self._make_quote("TCS", 3600, rsi=76, macd_signal="bearish", vwap_relation="below")
        }

        gen = SignalGeneratorService()
        signals = gen.generate(holdings, quotes, "snap-id", "user-id", min_confidence_pct=0.0)

        assert len(signals) == 1
        assert signals[0].action == SignalAction.sell

    def test_skips_tickers_with_no_quote(self):
        from app.services.signals.signal_generator import SignalGeneratorService

        holdings = [
            self._make_holding_orm("INFY", 50, 1500),
            self._make_holding_orm("UNKNOWN_TICKER", 10, 100),
        ]
        quotes = {
            "INFY": self._make_quote("INFY", 1420, rsi=28, macd_signal="bullish", vwap_relation="above")
        }

        gen = SignalGeneratorService()
        signals = gen.generate(holdings, quotes, "snap-id", "user-id", min_confidence_pct=0.0)

        tickers = [s.ticker for s in signals]
        assert "UNKNOWN_TICKER" not in tickers

    def test_signal_has_target_and_stop(self):
        from app.services.signals.signal_generator import SignalGeneratorService

        holdings = [self._make_holding_orm("WIPRO", 100, 400)]
        quotes = {
            "WIPRO": self._make_quote("WIPRO", 380, rsi=25, macd_signal="bullish", vwap_relation="above")
        }

        gen = SignalGeneratorService()
        signals = gen.generate(holdings, quotes, "snap-id", "user-id", min_confidence_pct=0.0)

        assert signals[0].target_price is not None
        assert signals[0].stop_loss is not None
        assert signals[0].target_price > signals[0].signal_price
        assert signals[0].stop_loss < signals[0].signal_price

    def test_expiry_is_set_correctly(self):
        from app.services.signals.signal_generator import SignalGeneratorService
        from app.core.config import settings

        holdings = [self._make_holding_orm("INFY", 50, 1500)]
        quotes = {
            "INFY": self._make_quote("INFY", 1420, rsi=28, macd_signal="bullish", vwap_relation="above")
        }

        gen = SignalGeneratorService()
        signals = gen.generate(holdings, quotes, "snap-id", "user-id", min_confidence_pct=0.0)

        now = datetime.now(timezone.utc)
        expected_expiry = now + timedelta(hours=settings.signal_expiry_hours)
        diff = abs((signals[0].expires_at - expected_expiry).total_seconds())
        assert diff < 5

    def test_confidence_threshold_filters_weak_signals(self):
        from app.services.signals.signal_generator import SignalGeneratorService

        holdings = [self._make_holding_orm("TCS", 30, 3200)]
        # Near-neutral quote -> low confidence score
        quotes = {
            "TCS": self._make_quote("TCS", 3210, rsi=52, macd_signal=None, vwap_relation=None)
        }

        gen = SignalGeneratorService()
        signals = gen.generate(holdings, quotes, "snap-id", "user-id", min_confidence_pct=90.0)
        assert len(signals) == 0


# -- Auth utility tests -------------------------------------------------------------

class TestAuthUtils:

    def test_password_hash_and_verify(self):
        from app.core.security import hash_password, verify_password
        pw = "SecureP@ssword123"
        hashed = hash_password(pw)
        assert hashed != pw
        assert verify_password(pw, hashed)
        assert not verify_password("wrongpassword", hashed)

    def test_jwt_create_and_decode(self):
        from app.core.security import create_access_token, decode_access_token
        user_id = "test-user-uuid-1234"
        token = create_access_token({"sub": user_id})
        assert isinstance(token, str)
        decoded = decode_access_token(token)
        assert decoded is not None
        assert decoded["sub"] == user_id

    def test_jwt_invalid_returns_none(self):
        from app.core.security import decode_access_token
        assert decode_access_token("not.a.valid.token") is None


# -- Ticker normalisation tests -----------------------------------------------------

class TestTickerNormalisation:

    def test_nse_ticker_appends_ns(self):
        from app.services.market.market_data import normalise_ticker
        assert normalise_ticker("INFY", "NSE") == "INFY.NS"

    def test_bse_ticker_appends_bo(self):
        from app.services.market.market_data import normalise_ticker
        assert normalise_ticker("500209", "BSE") == "500209.BO"

    def test_us_ticker_unchanged(self):
        from app.services.market.market_data import normalise_ticker
        assert normalise_ticker("AAPL", "NYSE") == "AAPL"

    def test_already_suffixed_unchanged(self):
        from app.services.market.market_data import normalise_ticker
        assert normalise_ticker("INFY.NS") == "INFY.NS"

    def test_default_to_nse_for_short_tickers(self):
        from app.services.market.market_data import normalise_ticker
        assert normalise_ticker("RELIANCE") == "RELIANCE.NS"


# -- Exceptions tests ----------------------------------------------------------------

class TestExceptions:

    def test_app_error_default_message(self):
        from app.core.exceptions import HoldingsParseError
        err = HoldingsParseError()
        assert err.status_code == 422
        assert "holdings" in err.detail.lower()

    def test_app_error_custom_message(self):
        from app.core.exceptions import HoldingsParseError
        err = HoldingsParseError("Custom error detail")
        assert err.detail == "Custom error detail"
