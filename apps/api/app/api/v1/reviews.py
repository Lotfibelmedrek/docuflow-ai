import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_membership
from app.api.v1.documents import (
    VALIDATION_STATUSES,
    document_summary_columns,
    serialize_document_row,
)
from app.core.database import get_db
from app.core.permissions import (
    PROCESSING_DETAILS_ROLES,
    has_any_role,
)
from app.models.document import Document
from app.models.user import User


router = APIRouter(prefix="/reviews", tags=["Human review"])

MAX_PAGE_SIZE = 100


@router.get("/queue")
async def review_queue(
    organization_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Processed documents still waiting for a human validation decision."""

    membership = await get_membership(organization_id, user, db)

    filters = (
        Document.organization_id == organization_id,
        Document.status == "processed",
        Document.validation_status == "unvalidated",
    )

    total = await db.scalar(
        select(func.count())
        .select_from(Document)
        .where(*filters)
    )

    count_rows = (
        await db.execute(
            select(Document.validation_status, func.count(Document.id))
            .where(
                Document.organization_id == organization_id,
                Document.status == "processed",
            )
            .group_by(Document.validation_status)
        )
    ).all()

    counts = {status: 0 for status in VALIDATION_STATUSES}

    for validation_status_value, count in count_rows:
        counts[str(validation_status_value)] = int(count)

    rows = (
        await db.execute(
            select(*document_summary_columns())
            .where(*filters)
            .order_by(Document.created_at.asc(), Document.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    include_details = has_any_role(
        membership.role,
        PROCESSING_DETAILS_ROLES,
    )

    return {
        "organization_id": str(organization_id),
        "total": int(total or 0),
        "limit": limit,
        "offset": offset,
        "counts": {
            "pending": counts["unvalidated"],
            "validated": counts["validated"],
            "rejected": counts["rejected"],
        },
        "documents": [
            serialize_document_row(
                row,
                include_error_details=include_details,
            )
            for row in rows
        ],
    }
