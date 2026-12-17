
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document
from app.models.processing_job import ProcessingJob


ACTIVE_JOB_STATUSES = ("queued", "running")


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def enqueue_job(
    db: AsyncSession,
    *,
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
) -> ProcessingJob:
    """Queue extraction for a document, reusing an active job if any."""

    existing = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.document_id == document_id,
            ProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
        )
    )

    if existing is not None:
        return existing

    job = ProcessingJob(
        document_id=document_id,
        organization_id=organization_id,
        max_attempts=max(1, settings.processing_job_max_attempts),
        available_at=_now(),
    )

    try:
        # A savepoint keeps the surrounding upload transaction usable if a
        # concurrent request queued the same document first (partial
        # unique index on active jobs).
        async with db.begin_nested():
            db.add(job)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(ProcessingJob).where(
                ProcessingJob.document_id == document_id,
                ProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
            )
        )

        if existing is None:
            raise

        return existing

    return job


async def requeue_document_job(
    db: AsyncSession,
    *,
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
) -> ProcessingJob:
    """Reset an active job (or create one) after a manual reprocess."""

    existing = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.document_id == document_id,
            ProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
        )
    )

    if existing is None:
        return await enqueue_job(
            db,
            document_id=document_id,
            organization_id=organization_id,
        )

    existing.status = "queued"
    existing.attempts = 0
    existing.available_at = _now()
    existing.started_at = None
    existing.finished_at = None
    existing.worker_id = None
    existing.error_code = None
    existing.error_detail = None
    existing.updated_at = _now()

    await db.flush()

    return existing


async def claim_next_job(
    db: AsyncSession,
    worker_id: str,
) -> ProcessingJob | None:
    """Atomically claim the oldest due job for this worker."""

    now = _now()

    candidate = (
        select(ProcessingJob.id)
        .where(
            ProcessingJob.status == "queued",
            ProcessingJob.available_at <= now,
        )
        .order_by(
            ProcessingJob.available_at.asc(),
            ProcessingJob.created_at.asc(),
        )
        .with_for_update(skip_locked=True)
        .limit(1)
        .scalar_subquery()
    )

    result = await db.execute(
        update(ProcessingJob)
        .where(ProcessingJob.id == candidate)
        .values(
            status="running",
            worker_id=worker_id,
            started_at=now,
            finished_at=None,
            attempts=ProcessingJob.attempts + 1,
            error_code=None,
            error_detail=None,
            updated_at=now,
        )
        .returning(ProcessingJob.id)
    )

    job_id = result.scalar_one_or_none()

    await db.commit()

    if job_id is None:
        return None

    return await db.get(ProcessingJob, job_id)


async def mark_job_succeeded(
    db: AsyncSession,
    job_id: uuid.UUID,
) -> None:
    job = await db.get(ProcessingJob, job_id)

    if job is None:
        return

    job.status = "succeeded"
    job.finished_at = _now()
    job.error_code = None
    job.error_detail = None
    job.updated_at = _now()

    await db.commit()


async def mark_job_failed(
    db: AsyncSession,
    job_id: uuid.UUID,
    *,
    error_code: str,
    error_detail: str | None,
) -> str:
    """Record a failure and either reschedule or give up.

    Returns the resulting job status (``queued`` or ``failed``).
    """

    job = await db.get(ProcessingJob, job_id)

    if job is None:
        return "missing"

    now = _now()
    detail = (error_detail or "Extraction failed")[:2000]

    job.error_code = error_code[:64]
    job.error_detail = detail
    job.updated_at = now

    document = await db.get(Document, job.document_id)

    if job.attempts < job.max_attempts:
        backoff = settings.processing_job_backoff_seconds * (
            2 ** max(0, job.attempts - 1)
        )

        job.status = "queued"
        job.available_at = now + timedelta(seconds=backoff)
        job.worker_id = None
        job.started_at = None
        job.finished_at = None

        if document is not None:
            # Keep the document in the queue view while a retry is due.
            document.status = "uploaded"
            document.processing_error = detail
            document.extracted_text = None
            document.extraction_method = None
            document.processed_at = None

        await db.commit()

        return "queued"

    job.status = "failed"
    job.finished_at = now

    if document is not None:
        document.status = "failed"
        document.processing_error = detail
        document.extraction_method = None
        document.processed_at = now

    await db.commit()

    return "failed"


async def requeue_stale_jobs(db: AsyncSession) -> int:
    """Return jobs abandoned by a crashed process to the queue."""

    result = await db.execute(
        update(ProcessingJob)
        .where(ProcessingJob.status == "running")
        .values(
            status="queued",
            worker_id=None,
            started_at=None,
            available_at=_now(),
            updated_at=_now(),
        )
    )

    await db.commit()

    return int(result.rowcount or 0)


async def enqueue_missing_jobs(
    db: AsyncSession,
    limit: int = 200,
) -> int:
    """Backfill jobs for documents left without an active job."""

    active_documents = select(ProcessingJob.document_id).where(
        ProcessingJob.status.in_(ACTIVE_JOB_STATUSES)
    )

    result = await db.execute(
        select(Document.id, Document.organization_id)
        .where(
            Document.status.in_(["uploaded", "processing"]),
            Document.id.not_in(active_documents),
        )
        .order_by(Document.created_at.asc())
        .limit(limit)
    )

    rows = result.all()

    for document_id, organization_id in rows:
        await enqueue_job(
            db,
            document_id=document_id,
            organization_id=organization_id,
        )

    await db.commit()

    return len(rows)
