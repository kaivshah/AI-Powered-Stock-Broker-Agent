"""
app/services/notifications/email_service.py
Email delivery via Resend API (free: 100/day, 3000/month).
"""
from __future__ import annotations
import asyncio
from typing import List, Optional
import httpx
from app.core.config import settings
from app.core.logging import get_logger
log = get_logger(__name__)
RESEND_API_URL = "https://api.resend.com/emails"
_SEM = asyncio.Semaphore(2)

class EmailService:
    def __init__(self):
        self.api_key   = settings.resend_api_key
        self.from_addr = f"{settings.email_from_name} <{settings.email_from_address}>"
        self.enabled   = bool(self.api_key) and settings.email_enabled

    async def send(self, to: str, subject: str, html: str, reply_to: Optional[str] = None) -> bool:
        if not self.enabled:
            log.warning("email_disabled_skipping", to=to, subject=subject[:50])
            return False
        payload: dict = {"from": self.from_addr, "to": [to], "subject": subject, "html": html}
        if reply_to:
            payload["reply_to"] = reply_to
        return await self._send_with_retry(to, subject, payload)

    async def send_batch(self, recipients: List[dict]) -> dict:
        results = await asyncio.gather(*[self.send(r["to"], r["subject"], r["html"]) for r in recipients], return_exceptions=True)
        sent = sum(1 for r in results if r is True)
        log.info("email_batch_complete", sent=sent, failed=len(results)-sent)
        return {"sent": sent, "failed": len(results)-sent}

    async def _send_with_retry(self, to: str, subject: str, payload: dict, max_retries: int = 3) -> bool:
        wait = 2.0
        for attempt in range(max_retries):
            try:
                async with _SEM:
                    async with httpx.AsyncClient(timeout=15.0) as client:
                        resp = await client.post(RESEND_API_URL, headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}, json=payload)
                if resp.status_code in (200, 201):
                    log.info("email_sent", to=to, subject=subject[:60], resend_id=resp.json().get("id"))
                    return True
                if resp.status_code == 429 or resp.status_code >= 500:
                    log.warning("email_retry", status=resp.status_code, attempt=attempt+1, wait=wait)
                    await asyncio.sleep(wait); wait = min(wait*2, 30.0); continue
                log.error("email_failed", to=to, status=resp.status_code, body=resp.text[:200])
                return False
            except httpx.TimeoutException:
                log.warning("email_timeout", to=to, attempt=attempt+1)
                await asyncio.sleep(wait); wait = min(wait*2, 30.0)
            except Exception as e:
                log.error("email_exception", to=to, error=str(e)); return False
        log.error("email_max_retries", to=to); return False