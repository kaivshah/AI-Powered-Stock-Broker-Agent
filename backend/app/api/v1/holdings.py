"""
app/api/v1/holdings.py

Holdings upload endpoint -- the core of Phase 1.

POST /holdings/upload
  1. Accept multipart file (PDF / CSV / XLSX)
  2. Parse with Claude (HoldingsParserService)
  3. Fetch market data for all tickers (MarketDataService)
  4. Compute portfolio metrics (compute_portfolio_metrics)
  5. Persist snapshot + holdings to DB
  6. Return snapshot + holdings + portfolio metrics
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, parse_uuid
from app.core.database import get_db
from app.core.logging import get_logger
from app.core.rate_limit import rate_limit_holdings_upload
from app.models.holding import Holding, HoldingsSnapshot
from app.models.user import User
from app.schemas.schemas import HoldingLine
from app.services.market.market_data import MarketDataService
from app.services.parser.holdings_parser import HoldingsParserService
from app.services.signals.portfolio_metrics import compute_portfolio_metrics

log = get_logger(__name__)
router = APIRouter(prefix="/holdings", tags=["holdings"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


@router.post(
    "/upload",
    status_code=status.HTTP_201_CREATED,
    summary="Upload a holdings document and get portfolio analysis",
    dependencies=[Depends(rate_limit_holdings_upload)],
)
async def upload_holdings(
    file: UploadFile = File(..., description="Portfolio statement -- PDF, CSV, or XLSX"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Upload a broker holdings document.

    Returns snapshot metadata, parsed holdings enriched with live prices
    and P&L, and portfolio-level metrics (beta, diversification, sectors).
    """
    file_bytes = await file.read()

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large. Maximum size is {MAX_UPLOAD_BYTES // (1024*1024)} MB.",
        )
    if not file_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")

    log.info(
        "holdings_upload_received",
        user_id=str(current_user.id),
        filename=file.filename,
        size_bytes=len(file_bytes),
    )

    # -- Step 1: Parse with Claude --
    parser = HoldingsParserService()
    parsed = await parser.parse(filename=file.filename or "upload", file_bytes=file_bytes)

    # -- Step 2: Fetch market data for all tickers --
    market_svc = MarketDataService()
    quotes = await market_svc.fetch_quotes(holdings=parsed.holdings)

    # -- Step 3: Create snapshot record --
    file_ext = file.filename.rsplit(".", 1)[-1].lower() if file.filename and "." in file.filename else "unknown"
    snapshot = HoldingsSnapshot(
        user_id=current_user.id,
        source_filename=file.filename or "upload",
        source_format=file_ext,
        raw_text=parsed.raw_text_excerpt,
        total_holdings=len(parsed.holdings),
        parse_status="success",
    )
    db.add(snapshot)
    await db.flush()  # get snapshot.id

    # -- Step 4: Create Holding ORM rows --
    holding_objs: List[Holding] = []
    for hl in parsed.holdings:
        h = Holding(
            snapshot_id=snapshot.id,
            user_id=current_user.id,
            ticker=hl.ticker,
            company_name=hl.company_name,
            quantity=hl.quantity,
            average_cost=hl.avg_cost_price,
            invested_value=round(hl.quantity * hl.avg_cost_price, 2),
            sector=hl.sector,
            exchange=hl.exchange,
        )
        holding_objs.append(h)
        db.add(h)

    await db.flush()

    # -- Step 5: Compute portfolio metrics (mutates holdings in-place) --
    metrics = compute_portfolio_metrics(
        holdings=holding_objs,
        quotes=quotes,
        snapshot_id=str(snapshot.id),
    )

    # -- Step 6: Write summary metrics back onto the snapshot --
    snapshot.total_value = metrics.total_value_inr
    await db.flush()

    log.info(
        "holdings_upload_complete",
        user_id=str(current_user.id),
        snapshot_id=str(snapshot.id),
        holdings=len(holding_objs),
        total_value=metrics.total_value_inr,
        parse_warnings=len(parsed.warnings),
    )

    return {
        "snapshot_id": str(snapshot.id),
        "filename": snapshot.source_filename,
        "parsed_at": snapshot.created_at.isoformat(),
        "parse_confidence": parsed.parse_confidence,
        "parse_warnings": parsed.warnings,
        "metrics": metrics.model_dump(),
        "holdings": [
            {
                "id": str(h.id),
                "ticker": h.ticker,
                "company_name": h.company_name,
                "quantity": h.quantity,
                "average_cost": h.average_cost,
                "current_price": h.current_price,
                "sector": h.sector,
                "exchange": h.exchange,
                "invested_value": h.invested_value,
                "current_value": h.current_value,
                "pnl": h.pnl,
                "pnl_pct": round((h.pnl_pct or 0) * 100, 2),
                "weight_pct": h.weight_pct,
                "rsi": quotes[h.ticker].rsi if h.ticker in quotes else None,
                "macd_signal": quotes[h.ticker].macd_signal if h.ticker in quotes else None,
            }
            for h in holding_objs
        ],
    }


@router.get("/snapshots", summary="List all holdings snapshots for the current user")
async def list_snapshots(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    result = await db.execute(
        select(HoldingsSnapshot)
        .where(HoldingsSnapshot.user_id == current_user.id)
        .order_by(HoldingsSnapshot.created_at.desc())
    )
    snapshots = result.scalars().all()
    return {
        "snapshots": [
            {
                "id": str(s.id),
                "filename": s.source_filename,
                "file_type": s.source_format,
                "total_value": s.total_value,
                "total_holdings": s.total_holdings,
                "parse_status": s.parse_status,
                "created_at": s.created_at.isoformat(),
            }
            for s in snapshots
        ]
    }


@router.get("/snapshots/{snapshot_id}", summary="Get full details of one snapshot including all holdings")
async def get_snapshot(
    snapshot_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    snap_uuid = parse_uuid(snapshot_id, "snapshot_id")
    result = await db.execute(
        select(HoldingsSnapshot).where(
            HoldingsSnapshot.id == snap_uuid,
            HoldingsSnapshot.user_id == current_user.id,
        )
    )
    snapshot = result.scalar_one_or_none()
    if not snapshot:
        raise HTTPException(status_code=404, detail="Snapshot not found.")

    holdings_result = await db.execute(select(Holding).where(Holding.snapshot_id == snap_uuid))
    holdings = holdings_result.scalars().all()

    return {
        "snapshot": {
            "id": str(snapshot.id),
            "filename": snapshot.source_filename,
            "created_at": snapshot.created_at.isoformat(),
            "total_value": snapshot.total_value,
            "total_holdings": snapshot.total_holdings,
        },
        "holdings": [
            {
                "id": str(h.id),
                "ticker": h.ticker,
                "company_name": h.company_name,
                "quantity": h.quantity,
                "average_cost": h.average_cost,
                "current_price": h.current_price,
                "sector": h.sector,
                "exchange": h.exchange,
                "pnl": h.pnl,
                "pnl_pct": round((h.pnl_pct or 0) * 100, 2),
                "weight_pct": h.weight_pct,
            }
            for h in holdings
        ],
    }