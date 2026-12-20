"""Metadata-only usage logging and daily quota queries."""

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.entities import UsageLog, utc_now

logger = logging.getLogger("localmind.usage")


def start_of_utc_day(now: datetime | None = None) -> datetime:
    """Return midnight UTC for the current day."""
    ref = now or utc_now()
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    else:
        ref = ref.astimezone(timezone.utc)
    return ref.replace(hour=0, minute=0, second=0, microsecond=0)


class UsageService:
    """Records request metadata (never prompts, responses, or raw API keys)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record_usage(
        self,
        *,
        request_id: str,
        endpoint: str,
        method: str,
        status_code: int,
        latency_ms: float,
        client_id: str | None = None,
        api_key_id: str | None = None,
        model_identifier: str | None = None,
        tool_name: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        error_code: str | None = None,
    ) -> UsageLog:
        """Persist a single usage log record safely."""
        entry = UsageLog(
            request_id=request_id,
            client_id=client_id,
            api_key_id=api_key_id,
            endpoint=endpoint,
            method=method.upper()[:10],
            model_identifier=model_identifier,
            tool_name=tool_name,
            status_code=status_code,
            latency_ms=max(0.0, round(latency_ms, 3)),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            error_code=error_code,
            timestamp=utc_now(),
        )
        self._session.add(entry)
        self._session.commit()
        self._session.refresh(entry)
        return entry

    def count_daily_requests(self, api_key_id: str, now: datetime | None = None) -> int:
        """Count quota-consuming requests made by an API key in the current UTC day."""
        day_start = start_of_utc_day(now)
        stmt = select(func.count(UsageLog.id)).where(
            UsageLog.api_key_id == api_key_id,
            UsageLog.timestamp >= day_start,
            UsageLog.status_code != 429,
        )
        return int(self._session.execute(stmt).scalar_one() or 0)
