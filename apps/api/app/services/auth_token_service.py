
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tokens import generate_token, hash_token
from app.models.auth_token import AuthToken


EMAIL_VERIFICATION = "email_verification"
PASSWORD_RESET = "password_reset"


class InvalidAuthToken(Exception):
    """Raised when a token is unknown, already used, or expired."""


async def issue_token(
    db: AsyncSession,
    user_id: uuid.UUID,
    purpose: str,
    expires_in: timedelta,
) -> str:
    """Invalidate previous tokens and issue a new single-use token."""

    now = datetime.now(timezone.utc)

    result = await db.execute(
        select(AuthToken).where(
            AuthToken.user_id == user_id,
            AuthToken.purpose == purpose,
            AuthToken.used_at.is_(None),
        )
    )

    for existing_token in result.scalars():
        existing_token.used_at = now

    raw_token = generate_token()

    db.add(
        AuthToken(
            user_id=user_id,
            purpose=purpose,
            token_hash=hash_token(raw_token),
            expires_at=now + expires_in,
        )
    )

    await db.flush()

    return raw_token


async def consume_token(
    db: AsyncSession,
    raw_token: str,
    purpose: str,
) -> AuthToken:
    """Consume a valid single-use token or raise InvalidAuthToken."""

    now = datetime.now(timezone.utc)

    token = await db.scalar(
        select(AuthToken)
        .where(
            AuthToken.token_hash == hash_token(raw_token),
            AuthToken.purpose == purpose,
        )
        .with_for_update()
    )

    if (
        token is None
        or token.used_at is not None
        or token.expires_at <= now
    ):
        raise InvalidAuthToken()

    token.used_at = now
    await db.flush()

    return token
