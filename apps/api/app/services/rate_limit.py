
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.login_attempt import LoginAttempt


class LoginRateLimited(Exception):
    """Raised when too many recent login attempts were recorded."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many login attempts")
        self.retry_after_seconds = retry_after_seconds


async def check_login_rate_limit(
    db: AsyncSession,
    email: str,
    ip_address: str,
) -> None:
    """Raise LoginRateLimited when the email or IP is locked out."""

    cutoff = datetime.now(timezone.utc) - timedelta(
        minutes=settings.login_lockout_minutes
    )

    last_email_success = await db.scalar(
        select(func.max(LoginAttempt.attempted_at)).where(
            LoginAttempt.email == email,
            LoginAttempt.succeeded.is_(True),
            LoginAttempt.attempted_at >= cutoff,
        )
    )

    email_window_start = (
        max(cutoff, last_email_success)
        if last_email_success is not None
        else cutoff
    )

    email_failures = await db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(
            LoginAttempt.email == email,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.attempted_at > email_window_start,
        )
    )

    last_ip_success = await db.scalar(
        select(func.max(LoginAttempt.attempted_at)).where(
            LoginAttempt.ip_address == ip_address,
            LoginAttempt.succeeded.is_(True),
            LoginAttempt.attempted_at >= cutoff,
        )
    )

    ip_window_start = (
        max(cutoff, last_ip_success)
        if last_ip_success is not None
        else cutoff
    )

    ip_failures = await db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(
            LoginAttempt.ip_address == ip_address,
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.attempted_at > ip_window_start,
        )
    )

    if (
        (email_failures or 0) >= settings.login_max_attempts
        or (ip_failures or 0) >= settings.login_ip_max_attempts
    ):
        raise LoginRateLimited(
            settings.login_lockout_minutes * 60
        )


async def record_login_attempt(
    db: AsyncSession,
    email: str,
    ip_address: str,
    succeeded: bool,
) -> None:
    """Persist a login attempt for rate limiting and auditing."""

    db.add(
        LoginAttempt(
            email=email[:320],
            ip_address=ip_address[:45],
            succeeded=succeeded,
        )
    )

    await db.flush()
