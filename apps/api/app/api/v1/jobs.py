
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_membership
from app.core.database import get_db
from app.core.permissions import (
    PROCESSING_DETAILS_ROLES,
    has_any_role,
)
from app.models.document import Document
from app.models.processing_job import ProcessingJob
from app.models.user import User


router = APIRouter(prefix="/jobs", tags=["Processing jobs"])

JOB_STATUSES = (
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
)

GENERIC_JOB_ERROR = "Processing failed. Retry the document to try again."


@router.get("")
async def list_processing_jobs(
    organization_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the extraction queue and recent job history for a workspace."""

    membership = await get_membership(organization_id, user, db)

    include_details = has_any_role(
        membership.role,
        PROCESSING_DETAILS_ROLES,
    )

    rows = (
        await db.execute(
            select(ProcessingJob, Document.filename)
            .join(Document, Document.id == ProcessingJob.document_id)
            .where(ProcessingJob.organization_id == organization_id)
            .order_by(ProcessingJob.created_at.desc())
            .limit(limit)
        )
    ).all()

    count_rows = (
        await db.execute(
            select(ProcessingJob.status, func.count(ProcessingJob.id))
            .where(ProcessingJob.organization_id == organization_id)
            .group_by(ProcessingJob.status)
        )
    ).all()

    counts = {status: 0 for status in JOB_STATUSES}

    for job_status, job_count in count_rows:
        counts[str(job_status)] = int(job_count)

    return {
        "organization_id": str(organization_id),
        "counts": counts,
        "jobs": [
            {
                "id": str(job.id),
                "document_id": str(job.document_id),
                "filename": filename,
                "status": job.status,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "available_at": job.available_at.isoformat(),
                "started_at": (
                    job.started_at.isoformat()
                    if job.started_at
                    else None
                ),
                "finished_at": (
                    job.finished_at.isoformat()
                    if job.finished_at
                    else None
                ),
                "error_code": job.error_code,
                "error_detail": (
                    job.error_detail
                    if include_details
                    else (
                        GENERIC_JOB_ERROR
                        if job.error_detail
                        else None
                    )
                ),
                "created_at": job.created_at.isoformat(),
            }
            for job, filename in rows
        ],
    }
