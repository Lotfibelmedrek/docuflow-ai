import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.idempotency_key import IdempotencyKey

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")

SCOPE_DOCUMENT_UPLOAD = "document.upload"
SCOPE_DOCUMENT_REPROCESS = "document.reprocess"


def normalize_idempotency_key(value: str | None) -> str | None:
    """Trim and validate an Idempotency-Key header value."""

    if value is None:
        return None

    key = value.strip()

    if not key:
        return None

    if not IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise ValueError(
            "Idempotency-Key must be 1-200 characters using letters, "
            "digits, '.', '_', ':' or '-'"
        )

    return key


async def find_idempotent_document(
    db: AsyncSession,
    organization_id: uuid.UUID,
    scope: str,
    key: str,
) -> Document | None:
    record = await db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.organization_id == organization_id,
            IdempotencyKey.scope == scope,
            IdempotencyKey.key == key,
        )
    )

    if record is None:
        return None

    document = await db.get(Document, record.document_id)

    if document is None or document.organization_id != organization_id:
        return None

    return document


def remember_idempotency_key(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    scope: str,
    key: str,
    document_id: uuid.UUID,
    created_by: uuid.UUID | None,
) -> IdempotencyKey:
    record = IdempotencyKey(
        organization_id=organization_id,
        scope=scope,
        key=key,
        document_id=document_id,
        created_by=created_by,
    )
    db.add(record)
    return record
