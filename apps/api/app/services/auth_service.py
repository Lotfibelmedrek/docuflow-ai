
import re
import uuid

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token as google_id_token
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User


class InvalidGoogleCredential(Exception):
    """Raised when a Google credential cannot be trusted."""


def verify_google_credential(credential: str) -> dict:
    """
    Verify Google's ID token signature, issuer, audience and expiry.
    This function performs network I/O and should run in a threadpool.
    """
    try:
        claims = google_id_token.verify_oauth2_token(
            credential,
            GoogleRequest(),
            settings.google_client_id,
        )
    except (ValueError, GoogleAuthError) as exc:
        raise InvalidGoogleCredential(
            "Invalid Google credential"
        ) from exc

    if claims.get("email_verified") is not True:
        raise InvalidGoogleCredential(
            "Google email is not verified"
        )

    if not claims.get("sub") or not claims.get("email"):
        raise InvalidGoogleCredential(
            "Required Google identity claims are missing"
        )

    return claims


def make_workspace_slug(name: str) -> str:
    """Generate a unique, URL-friendly workspace slug."""
    normalized = name.lower().strip()
    base = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")

    if not base:
        base = "workspace"

    # Random suffix avoids slug collisions.
    return f"{base[:65]}-{uuid.uuid4().hex[:8]}"


async def create_workspace(
    db: AsyncSession,
    user: User,
    organization_name: str,
) -> tuple[Organization, Membership]:
    """Create an organization and make its creator the owner."""

    organization = Organization(
        name=organization_name.strip(),
        slug=make_workspace_slug(organization_name),
    )

    db.add(organization)
    await db.flush()

    membership = Membership(
        user_id=user.id,
        organization_id=organization.id,
        role="owner",
    )

    db.add(membership)
    await db.flush()

    return organization, membership


async def get_primary_workspace(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> tuple[Membership, Organization] | None:
    """Get the user's first organization membership."""

    result = await db.execute(
        select(Membership, Organization)
        .join(
            Organization,
            Organization.id == Membership.organization_id,
        )
        .where(
            Membership.user_id == user_id,
            Organization.is_active.is_(True),
        )
        .order_by(Membership.created_at.asc())
        .limit(1)
    )

    row = result.first()

    if row is None:
        return None

    return row[0], row[1]


def build_auth_response(
    user: User,
    membership: Membership,
    organization: Organization,
    session_id: uuid.UUID,
    refresh_token: str,
) -> dict:
    """Build the common authentication response."""

    return {
        "access_token": create_access_token(user.id, session_id),
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_expire_minutes * 60,
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "is_verified": user.is_verified,
        },
        "workspace": {
            "id": organization.id,
            "name": organization.name,
            "slug": organization.slug,
            "role": membership.role,
        },
    }
