"""
app/services/signals/portfolio_metrics.py

Computes portfolio-level metrics after holdings are parsed and enriched
with market data. Returns a PortfolioMetrics schema object.

Operates on app.models.holding.Holding ORM objects, which use:
  average_cost, invested_value, current_price, current_value,
  pnl, pnl_pct, weight_pct, sector

Metrics computed:
  - Total current value and total invested
  - Unrealised P&L (absolute + %)
  - Portfolio-weighted beta
  - Diversification score (Herfindahl-Hirschman Index inversion)
  - Sector distribution
  - Concentration risk label
"""
from __future__ import annotations

from typing import Dict, List

from app.core.logging import get_logger
from app.models.holding import Holding
from app.schemas.schemas import PortfolioMetrics
from app.services.market.market_data import MarketQuote

log = get_logger(__name__)


def _hhi_diversification_score(sector_weights: Dict[str, float]) -> float:
    """
    Herfindahl-Hirschman Index (HHI) inverted to a 0-1 diversification score.

    HHI = sum of squared weights (0 = perfectly diverse, 1 = one stock only).
    We invert: diversification_score = 1 - HHI, clamped to [0, 1].

    Score interpretation:
      > 0.80 — well diversified
      0.60-0.80 — moderate
      < 0.60 — concentrated
    """
    if not sector_weights:
        return 0.0
    hhi = sum(w ** 2 for w in sector_weights.values())
    return round(max(0.0, min(1.0, 1 - hhi)), 4)


def _concentration_risk_label(top_weight: float, diversification_score: float) -> str:
    if top_weight > 0.35 or diversification_score < 0.55:
        return "high"
    if top_weight > 0.20 or diversification_score < 0.70:
        return "medium"
    return "low"


def compute_portfolio_metrics(
    holdings: List[Holding],
    quotes: Dict[str, MarketQuote],
    snapshot_id: str,
) -> PortfolioMetrics:
    """
    Enrich each Holding with current market data in-place,
    then compute portfolio-level aggregates.

    Mutates holding fields: current_price, current_value, pnl, pnl_pct,
    weight_pct. Beta/volatility are tracked separately (not persisted on
    Holding in the canonical schema) and returned only at the portfolio level.
    """
    # Track per-holding beta/vol locally since the canonical Holding model
    # does not persist these columns (kept lean — see app/models/holding.py)
    betas: Dict[str, float] = {}

    # Step 1: Enrich each holding with market data
    for h in holdings:
        quote = quotes.get(h.ticker)
        h.invested_value = round(h.quantity * h.average_cost, 2)

        if not quote:
            continue

        h.current_price = quote.current_price
        if quote.beta is not None:
            betas[h.ticker] = quote.beta

        if quote.current_price:
            h.current_value = round(h.quantity * quote.current_price, 2)
            h.pnl = round(h.current_value - h.invested_value, 2)
            if h.invested_value:
                h.pnl_pct = round(h.pnl / h.invested_value, 6)

    # Step 2: Portfolio totals
    total_invested = sum(h.invested_value or 0 for h in holdings)
    total_value = sum(h.current_value or h.invested_value or 0 for h in holdings)
    total_pnl = total_value - total_invested
    total_pnl_pct = (total_pnl / total_invested) if total_invested else 0.0

    # Step 3: Assign portfolio weights (as fraction 0-1, stored as pct on the model)
    if total_value > 0:
        for h in holdings:
            weight_fraction = (h.current_value or h.invested_value or 0) / total_value
            h.weight_pct = round(weight_fraction * 100, 4)

    # Step 4: Sector distribution (fractions 0-1, for the PortfolioMetrics response)
    sector_dist: Dict[str, float] = {}
    for h in holdings:
        sector = h.sector or "Unknown"
        weight_fraction = (h.weight_pct or 0.0) / 100
        sector_dist[sector] = sector_dist.get(sector, 0.0) + weight_fraction

    total_weight = sum(sector_dist.values())
    if total_weight > 0:
        sector_dist = {k: round(v / total_weight, 4) for k, v in sector_dist.items()}

    # Step 5: Portfolio beta (weighted average of individual betas)
    weighted_betas = [
        betas.get(h.ticker, 1.0) * ((h.weight_pct or 0) / 100)
        for h in holdings
    ]
    portfolio_beta = round(sum(weighted_betas), 4) if weighted_betas else 1.0

    # Step 6: Diversification + concentration
    diversification_score = _hhi_diversification_score(sector_dist)
    weights = [(h.weight_pct or 0) / 100 for h in holdings]
    top_holding_weight = round(max(weights) if weights else 0.0, 4)
    concentration_risk = _concentration_risk_label(top_holding_weight, diversification_score)

    metrics = PortfolioMetrics(
        snapshot_id=snapshot_id,
        total_value_inr=round(total_value, 2),
        total_invested_inr=round(total_invested, 2),
        total_unrealised_pnl=round(total_pnl, 2),
        total_unrealised_pnl_pct=round(total_pnl_pct, 6),
        portfolio_beta=portfolio_beta,
        diversification_score=diversification_score,
        concentration_risk=concentration_risk,
        sector_distribution=sector_dist,
        top_holding_weight=top_holding_weight,
        holdings_count=len(holdings),
    )

    log.info(
        "portfolio_metrics_computed",
        snapshot_id=str(snapshot_id),
        total_value=total_value,
        holdings=len(holdings),
        beta=portfolio_beta,
        diversification=diversification_score,
        concentration_risk=concentration_risk,
    )

    return metrics
