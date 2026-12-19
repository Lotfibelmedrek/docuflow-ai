import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_user,
    get_membership,
    require_membership_role,
)
from app.api.v1.auth import client_ip
from app.core.database import get_db
from app.core.permissions import EXPORT_ANALYTICS_ROLES
from app.models.user import User
from app.services.analytics import (
    build_analytics_csv,
    build_analytics_overview,
)
from app.services.audit_service import record_audit_event
from app.services.document_intelligence import SUPPORTED_DOCUMENT_TYPES


router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("/overview")
async def get_analytics_overview(
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """SQL-aggregated business analytics for extracted documents."""

    await get_membership(organization_id, user, db)

    return await build_analytics_overview(db, organization_id)


@router.get("/export")
async def export_analytics_csv(
    request: Request,
    organization_id: uuid.UUID,
    document_type: str | None = Query(default=None, max_length=40),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export extracted document records as CSV (reviewer roles only)."""

    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        EXPORT_ANALYTICS_ROLES,
        "export analytics",
    )

    if (
        document_type is not None
        and document_type not in SUPPORTED_DOCUMENT_TYPES
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unknown document type filter",
        )

    csv_text, row_count, truncated = await build_analytics_csv(
        db,
        organization_id,
        document_type,
    )

    await record_audit_event(
        db,
        "analytics.exported",
        actor_user_id=user.id,
        organization_id=organization_id,
        metadata={
            "document_type": document_type,
            "row_count": row_count,
            "truncated": truncated,
            "ip_address": client_ip(request),
        },
    )
    await db.commit()

    filename = (
        "docuflow-analytics-"
        f"{datetime.now(timezone.utc).date().isoformat()}.csv"
    )

    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Rows": str(row_count),
            "X-Export-Truncated": "true" if truncated else "false",
            "Cache-Control": "no-store",
        },
    )
