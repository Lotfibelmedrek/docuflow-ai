
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tokens import generate_token, hash_token
from app.models.auth_session import AuthSession


class InvalidRefreshToken(Exception):
    """Raised when a refresh token is unknown, expired, or revoked."""


class RefreshTokenReuseDetected(Exception):
    """Raised when a rotated refresh token is presented again."""


class RefreshTokenInProgress(Exception):
    """Raised while a refresh is retried during the rotation grace period."""


def _next_expiry(now: datetime) -> datetime:
    return now + timedelta(days=settings.refresh_token_expire_days)


async def create_session(
    db: AsyncSession,
    user_id: uuid.UUID,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[AuthSession, str]:
    """Create a login session and return its refresh token."""

    now = datetime.now(timezone.utc)
    raw_token = generate_token()

    session = AuthSession(
        user_id=user_id,
        refresh_token_hash=hash_token(raw_token),
        user_agent=(user_agent or "")[:512] or None,
        ip_address=(ip_address or "")[:45] or None,
        expires_at=_next_expiry(now),
    )

    db.add(session)
    await db.flush()

    return session, raw_token


async def rotate_session(
    db: AsyncSession,
    raw_token: str,
) -> tuple[AuthSession, str]:
    """Rotate a refresh token, detecting replay of the previous token."""

    now = datetime.now(timezone.utc)
    token_hash = hash_token(raw_token)

    session = await db.scalar(
        select(AuthSession)
        .where(AuthSession.refresh_token_hash == token_hash)
        .with_for_update()
    )

    if session is None:
        reused_session = await db.scalar(
            select(AuthSession)
            .where(AuthSession.previous_token_hash == token_hash)
            .with_for_update()
        )

        if reused_session is not None:
            recently_rotated = (
                reused_session.last_used_at is not None
                and now - reused_session.last_used_at
                <= timedelta(seconds=settings.refresh_reuse_grace_seconds)
            )

            if recently_rotated:
                # The token was rotated moments ago by another client:
                # treat this presentation as a concurrent retry instead of
                # an attack while the reuse-detection grace window applies.
                raise RefreshTokenInProgress()

            await revoke_all_sessions(
                db,
                reused_session.user_id,
                reason="refresh_token_reuse",
            )
            raise RefreshTokenReuseDetected()

        raise InvalidRefreshToken()

    if session.revoked_at is not None:
        raise InvalidRefreshToken()

    if session.expires_at <= now:
        session.revoked_at = now
        session.revoked_reason = "expired"
        await db.flush()
        raise InvalidRefreshToken()

    new_raw_token = generate_token()

    session.previous_token_hash = session.refresh_token_hash
    session.refresh_token_hash = hash_token(new_raw_token)
    session.last_used_at = now
    session.expires_at = _next_expiry(now)

    await db.flush()

    return session, new_raw_token


async def revoke_session(
    db: AsyncSession,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str = "user_revoked",
) -> bool:
    """Revoke one session owned by the user."""

    now = datetime.now(timezone.utc)

    session = await db.scalar(
        select(AuthSession)
        .where(
            AuthSession.id == session_id,
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
        )
        .with_for_update()
    )

    if session is None:
        return False

    session.revoked_at = now
    session.revoked_reason = reason
    await db.flush()

    return True


async def revoke_session_by_token(
    db: AsyncSession,
    raw_token: str,
    reason: str = "logout",
) -> bool:
    """Revoke the session matching a refresh token."""

    now = datetime.now(timezone.utc)
    token_hash = hash_token(raw_token)

    session = await db.scalar(
        select(AuthSession)
        .where(
            or_(
                AuthSession.refresh_token_hash == token_hash,
                AuthSession.previous_token_hash == token_hash,
            ),
            AuthSession.revoked_at.is_(None),
        )
        .with_for_update()
    )

    if session is None:
        return False

    session.revoked_at = now
    session.revoked_reason = reason
    await db.flush()

    return True


async def revoke_all_sessions(
    db: AsyncSession,
    user_id: uuid.UUID,
    reason: str,
    except_session_id: uuid.UUID | None = None,
) -> int:
    """Revoke every active session for a user."""

    now = datetime.now(timezone.utc)

    conditions = [
        AuthSession.user_id == user_id,
        AuthSession.revoked_at.is_(None),
    ]

    if except_session_id is not None:
        conditions.append(AuthSession.id != except_session_id)

    result = await db.execute(
        select(AuthSession)
        .where(*conditions)
        .with_for_update()
    )

    sessions = result.scalars().all()

    for session in sessions:
        session.revoked_at = now
        session.revoked_reason = reason

    await db.flush()

    return len(sessions)


async def get_active_sessions(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> list[AuthSession]:
    """Return the user's active sessions, most recently used first."""

    now = datetime.now(timezone.utc)

    result = await db.execute(
        select(AuthSession)
        .where(
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .order_by(
            AuthSession.last_used_at.desc().nullslast(),
            AuthSession.created_at.desc(),
        )
    )

    return list(result.scalars().all())
