"""
app/api/v1/admin.py

Phase 5: Lightweight admin/ops endpoints, scoped to the current user.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.notification_dlq import NotificationDeadLetter
from app.models.user import User

log = get_logger(__name__)
router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/dead-letters", summary="List failed notifications for current user")
async def list_dead_letters(
    status_filter: str = Query(default=None, alias="status"),
    limit: int = Query(default=50, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    query = select(NotificationDeadLetter).where(NotificationDeadLetter.user_id == current_user.id)
    if status_filter:
        query = query.where(NotificationDeadLetter.status == status_filter)
    query = query.order_by(NotificationDeadLetter.created_at.desc()).limit(limit)

    result = await db.execute(query)
    rows = result.scalars().all()

    return {
        "total": len(rows),
        "dead_letters": [
            {
                "id": str(r.id),
                "signal_id": str(r.signal_id) if r.signal_id else None,
                "notification_type": r.notification_type,
                "recipient_email": r.recipient_email,
                "subject": r.subject,
                "failure_reason": r.failure_reason,
                "retry_count": r.retry_count,
                "max_retries": r.max_retries,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
                "last_retry_at": r.last_retry_at.isoformat() if r.last_retry_at else None,
                "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
            }
            for r in rows
        ],
    }


@router.get("/health-detail", summary="Detailed connectivity health check")
async def health_detail(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    checks = {}
    try:
        await db.execute(select(1))
        checks["database"] = {"status": "ok"}
    except Exception as e:
        checks["database"] = {"status": "error", "detail": str(e)}

    try:
        from app.services.market.market_data import MarketDataService
        cache = await MarketDataService()._get_cache()
        checks["redis"] = {"status": "ok" if cache else "unavailable"}
    except Exception as e:
        checks["redis"] = {"status": "error", "detail": str(e)}

    from app.services.notifications.email_service import EmailService
    checks["email_service"] = {"status": "configured" if EmailService().enabled else "disabled"}

    return {"user_id": str(current_user.id), "checks": checks}