"""
scripts/smoke_test_api.py

Full end-to-end smoke test against the real FastAPI app, using TestClient
(in-process ASGI, real HTTP request/response cycle through every middleware,
dependency, and route -- the most realistic test short of a live server).

Exercises:
  1. POST /api/v1/auth/register
  2. POST /api/v1/auth/login
  3. GET  /api/v1/auth/me
  4. POST /api/v1/holdings/upload   (with Claude API call mocked)
  5. POST /api/v1/signals/generate/{snapshot_id}  (with market data mocked)
  6. POST /api/v1/signals/{signal_id}/feedback    (Path A: Traded)
  7. POST /api/v1/signals/{signal_id}/feedback    (Path A: Skipped, on 2nd signal)
  8. GET  /api/v1/signals/   (confirm status updated to 'acknowledged')
  9. Cross-user isolation check

Run with:
    APP_SECRET_KEY=test ANTHROPIC_API_KEY=test DATABASE_URL=sqlite+aiosqlite:///./smoke.db \
        python scripts/smoke_test_api.py
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient


def make_mock_claude_response():
    mock_data = {
        "holdings": [
            {
                "ticker": "INFY",
                "company_name": "Infosys Ltd",
                "quantity": 50.0,
                "avg_cost_price": 1500.0,
                "sector": "Information Technology",
                "exchange": "NSE",
            },
            {
                "ticker": "TCS",
                "company_name": "Tata Consultancy Services",
                "quantity": 20.0,
                "avg_cost_price": 3400.0,
                "sector": "Information Technology",
                "exchange": "NSE",
            },
        ],
        "currency": "INR",
        "parse_confidence": 0.96,
        "warnings": [],
        "raw_text_excerpt": "Holdings statement excerpt...",
    }
    mock_content = MagicMock()
    mock_content.text = json.dumps(mock_data)
    mock_msg = MagicMock()
    mock_msg.content = [mock_content]
    return mock_msg


def make_mock_quotes():
    from app.services.market.market_data import MarketQuote

    q1 = MarketQuote("INFY", "INFY.NS")
    q1.current_price = 1420.0
    q1.rsi = 28.0
    q1.macd_signal = "bullish"
    q1.vwap_relation = "above"
    q1.vwap = 1395.0
    q1.change_pct = 1.2
    q1.beta = 1.1
    q1.annualised_volatility = 0.22

    q2 = MarketQuote("TCS", "TCS.NS")
    q2.current_price = 3600.0
    q2.rsi = 76.0
    q2.macd_signal = "bearish"
    q2.vwap_relation = "below"
    q2.vwap = 3650.0
    q2.change_pct = -2.1
    q2.beta = 0.9
    q2.annualised_volatility = 0.18

    return {"INFY": q1, "TCS": q2}


def run_smoke_test() -> None:
    import app.models  # noqa: F401 -- ensure tables register
    from app.core.database import engine, Base

    async def setup_db():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup_db())

    from app.main import app

    client = TestClient(app)
    failures = []

    def check(label: str, condition: bool, extra: str = ""):
        status = "PASS" if condition else "FAIL"
        print(f"  [{status}] {label}" + (f" -- {extra}" if extra and not condition else ""))
        if not condition:
            failures.append(label)

    print("=== 1. Register ===")
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "smoketest@example.com",
            "password": "SecurePass123",
            "full_name": "Smoke Test User",
        },
    )
    check("register returns 201", resp.status_code == 201, str(resp.text))
    user_data = resp.json()
    check("register returns email", user_data.get("email") == "smoketest@example.com")
    check("default risk_tolerance is moderate", user_data.get("risk_tolerance") == "moderate")

    print("\n=== 2. Login ===")
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "smoketest@example.com", "password": "SecurePass123"},
    )
    check("login returns 200", resp.status_code == 200, str(resp.text))
    token = resp.json().get("access_token")
    check("login returns access_token", bool(token))
    headers = {"Authorization": f"Bearer {token}"}

    print("\n=== 3. Get current user (auth check) ===")
    resp = client.get("/api/v1/auth/me", headers=headers)
    check("me returns 200", resp.status_code == 200, str(resp.text))
    check("me returns correct email", resp.json().get("email") == "smoketest@example.com")

    resp = client.get("/api/v1/auth/me")
    check("me without token returns 401/422", resp.status_code in (401, 422), str(resp.status_code))

    print("\n=== 4. Upload holdings (Claude + market data mocked) ===")
    csv_content = b"ticker,quantity,avg_cost\nINFY,50,1500\nTCS,20,3400\n"

    with patch("app.services.parser.holdings_parser.AsyncAnthropic") as MockClient, \
         patch("app.services.market.market_data.MarketDataService.fetch_quotes", new_callable=AsyncMock) as mock_fetch:
        instance = AsyncMock()
        instance.messages.create = AsyncMock(return_value=make_mock_claude_response())
        MockClient.return_value = instance
        mock_fetch.return_value = make_mock_quotes()

        resp = client.post(
            "/api/v1/holdings/upload",
            headers=headers,
            files={"file": ("holdings.csv", io.BytesIO(csv_content), "text/csv")},
        )

    check("upload returns 201", resp.status_code == 201, str(resp.text))
    upload_data = resp.json()
    check("upload returns 2 holdings", len(upload_data.get("holdings", [])) == 2)
    check("metrics include diversification_score", "diversification_score" in upload_data.get("metrics", {}))
    snapshot_id = upload_data.get("snapshot_id")
    check("snapshot_id present", bool(snapshot_id))

    print("\n=== 5. List snapshots ===")
    resp = client.get("/api/v1/holdings/snapshots", headers=headers)
    check("list snapshots returns 200", resp.status_code == 200)
    check("1 snapshot present", len(resp.json().get("snapshots", [])) == 1)

    print("\n=== 6. Generate signals (market data mocked) ===")
    with patch("app.services.market.market_data.MarketDataService.fetch_quotes", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = make_mock_quotes()
        resp = client.post(f"/api/v1/signals/generate/{snapshot_id}", headers=headers)

    check("generate signals returns 201", resp.status_code == 201, str(resp.text))
    signal_data = resp.json()
    signals = signal_data.get("signals", [])
    check("2 signals generated", len(signals) == 2, f"got {len(signals)}")

    infy_signal = next((s for s in signals if s["ticker"] == "INFY"), None)
    tcs_signal = next((s for s in signals if s["ticker"] == "TCS"), None)
    check("INFY signal is BUY", bool(infy_signal) and infy_signal["action"] == "buy")
    check("TCS signal is SELL", bool(tcs_signal) and tcs_signal["action"] == "sell")
    check("INFY signal has rationale", bool(infy_signal) and bool(infy_signal.get("rationale")))
    check("INFY signal has counter_argument", bool(infy_signal) and bool(infy_signal.get("counter_argument")))
    check(
        "INFY signal has target_price > entry",
        bool(infy_signal) and infy_signal["target_price"] > infy_signal["signal_price"],
    )

    print("\n=== 7. Path A feedback -- Traded (INFY) ===")
    resp = client.post(
        f"/api/v1/signals/{infy_signal['id']}/feedback",
        headers=headers,
        json={
            "action_taken": "traded",
            "qty_traded": 10,
            "price_traded": infy_signal["signal_price"],
        },
    )
    check("traded feedback returns 201", resp.status_code == 201, str(resp.text))
    check("traded feedback echoes action_taken", resp.json().get("action_taken") == "traded")

    resp = client.post(
        f"/api/v1/signals/{infy_signal['id']}/feedback",
        headers=headers,
        json={"action_taken": "traded", "qty_traded": 5, "price_traded": 1420},
    )
    check("duplicate feedback rejected with 409", resp.status_code == 409, str(resp.status_code))

    print("\n=== 8. Path A feedback -- Skipped (TCS) ===")
    resp = client.post(
        f"/api/v1/signals/{tcs_signal['id']}/feedback",
        headers=headers,
        json={"action_taken": "skipped", "skip_reason": "too_risky"},
    )
    check("skipped feedback returns 201", resp.status_code == 201, str(resp.text))
    check("skipped feedback echoes skip_reason", resp.json().get("skip_reason") == "too_risky")

    print("\n=== 9. Verify signal statuses updated ===")
    resp = client.get("/api/v1/signals/", headers=headers)
    check("list signals returns 200", resp.status_code == 200)
    all_signals = resp.json().get("signals", [])
    check("both signals now acknowledged", all(s["status"] == "acknowledged" for s in all_signals))

    print("\n=== 10. Cross-user isolation check ===")
    client.post(
        "/api/v1/auth/register",
        json={"email": "other@example.com", "password": "OtherPass123", "full_name": "Other User"},
    )
    resp = client.post("/api/v1/auth/login", json={"email": "other@example.com", "password": "OtherPass123"})
    other_token = resp.json().get("access_token")
    other_headers = {"Authorization": f"Bearer {other_token}"}

    resp = client.get(f"/api/v1/signals/{infy_signal['id']}", headers=other_headers)
    check("other user cannot access first user's signal (404)", resp.status_code == 404, str(resp.status_code))

    resp = client.get("/api/v1/signals/", headers=other_headers)
    check("other user sees zero signals", len(resp.json().get("signals", [])) == 0)

    print("\n" + "=" * 50)
    if failures:
        print(f"SMOKE TEST FAILED -- {len(failures)} check(s) failed:")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    else:
        print("ALL SMOKE TEST CHECKS PASSED")


if __name__ == "__main__":
    run_smoke_test()
