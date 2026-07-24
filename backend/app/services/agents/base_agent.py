"""
app/services/agents/base_agent.py
"""
from __future__ import annotations

import asyncio
import json
import random
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, Optional

from anthropic import AsyncAnthropic
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    wait_random,
)

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.agent_schemas import AgentName, AgentVote, VoteAction, VOTE_SCORES

log = get_logger(__name__)

# Global semaphore — caps total concurrent Claude connections across ALL agents
# 5 = safe for free tier, raise to 10-15 on paid tier
_GLOBAL_SEM = asyncio.Semaphore(5)

_client: Optional[AsyncAnthropic] = None


def get_client() -> AsyncAnthropic:
    global _client
    if _client is None:
        _client = AsyncAnthropic(api_key=settings.anthropic_api_key)
    return _client


class BaseAgent(ABC):

    MODEL = settings.claude_haiku_model
    MAX_TOKENS = 600
    MAX_RETRIES = 4          # retries on 429
    BASE_WAIT = 2.0          # seconds, doubles each retry
    MAX_WAIT = 60.0

    @property
    @abstractmethod
    def name(self) -> AgentName:
        ...

    @property
    @abstractmethod
    def system_prompt(self) -> str:
        ...

    @abstractmethod
    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        ...

    async def vote(self, context: Dict[str, Any]) -> Optional[AgentVote]:
        ticker = context.get("ticker", "UNKNOWN")
        # Jitter: stagger agent starts to avoid thundering herd
        await asyncio.sleep(random.uniform(0, 0.5))
        try:
            return await self._vote_with_retry(context)
        except Exception as e:
            log.error("agent_vote_failed", agent=self.name.value, ticker=ticker, error=str(e))
            return None

    async def _vote_with_retry(self, context: Dict[str, Any]) -> Optional[AgentVote]:
        ticker = context.get("ticker", "UNKNOWN")
        attempt = 0
        wait = self.BASE_WAIT

        while attempt < self.MAX_RETRIES:
            try:
                async with _GLOBAL_SEM:
                    return await self._call_claude(context)
            except Exception as e:
                err = str(e)
                if "429" in err or "rate_limit" in err or "concurrent" in err.lower():
                    attempt += 1
                    jitter = random.uniform(0, wait * 0.3)
                    sleep_time = min(wait + jitter, self.MAX_WAIT)
                    log.warning(
                        "agent_rate_limited_retrying",
                        agent=self.name.value,
                        ticker=ticker,
                        attempt=attempt,
                        sleep=round(sleep_time, 1),
                    )
                    await asyncio.sleep(sleep_time)
                    wait = min(wait * 2, self.MAX_WAIT)
                else:
                    raise  # non-rate-limit error, don't retry

        log.error("agent_max_retries_exceeded", agent=self.name.value, ticker=ticker)
        return None

    async def _call_claude(self, context: Dict[str, Any]) -> Optional[AgentVote]:
        ticker = context.get("ticker", "UNKNOWN")
        prompt = self.build_user_prompt(context)
        client = get_client()

        response = await client.messages.create(
            model=self.MODEL,
            max_tokens=self.MAX_TOKENS,
            system=self.system_prompt,
            messages=[{"role": "user", "content": prompt}],
        )

        raw = response.content[0].text.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        data = json.loads(raw)
        action_str = data.get("action", "hold").lower().replace(" ", "_")
        try:
            action = VoteAction(action_str)
        except ValueError:
            action = VoteAction.hold

        score = VOTE_SCORES.get(action.value, 0.0)
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.5))))

        vote = AgentVote(
            agent=self.name,
            action=action,
            confidence=confidence,
            score=score,
            reasoning=data.get("reasoning", ""),
            key_factors=data.get("key_factors", [])[:3],
            data_freshness=data.get("data_freshness", "live"),
            generated_at=datetime.utcnow(),
        )

        log.info(
            "agent_vote_cast",
            agent=self.name.value,
            ticker=ticker,
            action=action.value,
            confidence=confidence,
            score=score,
        )
        return vote

    def _fmt_optional(self, val: Any, suffix: str = "", decimals: int = 2) -> str:
        if val is None:
            return "N/A"
        if isinstance(val, float):
            return f"{val:.{decimals}f}{suffix}"
        return f"{val}{suffix}"