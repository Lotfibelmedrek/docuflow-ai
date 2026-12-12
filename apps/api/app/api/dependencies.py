
import uuid
from datetime import datetime, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import Role, has_any_role
from app.core.security import decode_access_token
from app.models.auth_session import AuthSession
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User


bearer_scheme = HTTPBearer(auto_error=False)


def unauthorized_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(
        bearer_scheme
    ),
    db: AsyncSession = Depends(get_db),
) -> tuple[User, AuthSession]:
    """Return the user and the active session behind an access token."""

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized_exception()

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
        session_id = uuid.UUID(payload["sid"])
    except (jwt.InvalidTokenError, ValueError, KeyError, TypeError):
        raise unauthorized_exception()

    now = datetime.now(timezone.utc)

    result = await db.execute(
        select(User, AuthSession)
        .join(AuthSession, AuthSession.user_id == User.id)
        .where(
            User.id == user_id,
            AuthSession.id == session_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
    )

    row = result.first()

    if row is None:
        raise unauthorized_exception()

    user, session = row

    if not user.is_active:
        raise unauthorized_exception()

    if settings.require_email_verification and not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "email_not_verified",
                "message": (
                    "Verify your email address before using the API."
                ),
            },
        )

    return user, session


async def get_current_user(
    auth: tuple[User, AuthSession] = Depends(get_current_auth),
) -> User:
    """Return the user associated with a valid DocuFlow access token."""

    return auth[0]


async def get_membership(
    organization_id: uuid.UUID,
    user: User,
    db: AsyncSession,
) -> Membership:
    """Return the user's active membership in an active organization.

    The organization status is checked in the same query so a suspended
    tenant cannot be accessed even if the membership row still exists.
    """

    result = await db.execute(
        select(Membership)
        .join(
            Organization,
            Organization.id == Membership.organization_id,
        )
        .where(
            Membership.organization_id == organization_id,
            Membership.user_id == user.id,
            Organization.is_active.is_(True),
        )
    )

    membership = result.scalar_one_or_none()

    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "You do not belong to this organization "
                "or it is inactive"
            ),
        )

    return membership


def require_membership_role(
    membership: Membership,
    allowed_roles: frozenset[Role],
    action: str,
) -> None:
    """Raise 403 unless the membership role allows the requested action."""

    if not has_any_role(membership.role, allowed_roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Your role cannot {action}",
        )
