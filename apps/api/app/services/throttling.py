
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.rate_limit_counter import RateLimitCounter


class RateLimitExceeded(Exception):
    """Raised when a request would exceed its fixed-window quota."""

    def __init__(self, retry_after_seconds: float) -> None:
        super().__init__("Rate limit exceeded")
        self.retry_after_seconds = max(1, int(retry_after_seconds))


async def enforce_rate_limit(
    db: AsyncSession,
    *,
    bucket: str,
    key: str,
    limit: int,
    window_seconds: int,
) -> None:
    """Count one request for ``bucket``/``key`` and reject over-quota ones.

    The increment and the read happen in a single ``INSERT ... ON
    CONFLICT DO UPDATE`` statement, so two concurrent requests cannot
    both observe the same pre-increment value.
    """

    if limit <= 0:
        return

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=window_seconds)

    statement = (
        pg_insert(RateLimitCounter)
        .values(
            bucket=bucket[:64],
            counter_key=key[:255],
            window_start=now,
            count=1,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[
                RateLimitCounter.bucket,
                RateLimitCounter.counter_key,
            ],
            set_={
                "count": case(
                    (
                        RateLimitCounter.window_start < cutoff,
                        1,
                    ),
                    else_=RateLimitCounter.count + 1,
                ),
                "window_start": case(
                    (
                        RateLimitCounter.window_start < cutoff,
                        now,
                    ),
                    else_=RateLimitCounter.window_start,
                ),
                "updated_at": now,
            },
        )
        .returning(
            RateLimitCounter.count,
            RateLimitCounter.window_start,
        )
    )

    count, window_start = (await db.execute(statement)).one()

    if count > limit:
        elapsed = (now - window_start).total_seconds()
        raise RateLimitExceeded(window_seconds - elapsed + 1)


async def purge_expired_counters(
    db: AsyncSession,
    older_than_seconds: int = 86_400,
) -> int:
    """Delete counters whose window closed long ago."""

    cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=older_than_seconds
    )

    result = await db.execute(
        delete(RateLimitCounter).where(
            RateLimitCounter.window_start < cutoff
        )
    )

    await db.commit()

    return int(result.rowcount or 0)
