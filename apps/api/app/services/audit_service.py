
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent


class AuditServiceError(Exception):
    """Raised when an audit event cannot be persisted."""


async def record_audit_event(
    db: AsyncSession,
    event_type: str,
    actor_user_id: uuid.UUID | None = None,
    target_user_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Persist an immutable audit event for security and compliance."""

    event = AuditEvent(
        event_type=event_type,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        organization_id=organization_id,
        metadata_json=metadata,
    )

    db.add(event)
    await db.flush()

    return event
