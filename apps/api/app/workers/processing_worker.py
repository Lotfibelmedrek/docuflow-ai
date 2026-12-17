
import asyncio
import logging
import socket
import uuid

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.document import Document
from app.services.document_processing import process_document
from app.services.job_service import (
    claim_next_job,
    mark_job_failed,
    mark_job_succeeded,
)


logger = logging.getLogger(__name__)


class ProcessingWorker:
    """Poll the job table and run extraction outside the request path.

    One worker equals one asyncio loop slot. ``process_document`` runs its
    CPU-bound OCR in a threadpool, so ``processing_worker_concurrency``
    bounds how many documents are processed at the same time.
    """

    def __init__(self, index: int = 0) -> None:
        self.worker_id = (
            f"{socket.gethostname()[:24]}:{uuid.uuid4().hex[:8]}:{index}"
        )

    async def run_once(self) -> bool:
        async with AsyncSessionLocal() as db:
            job = await claim_next_job(db, self.worker_id)

        if job is None:
            return False

        await process_document(job.document_id)

        async with AsyncSessionLocal() as db:
            document = await db.get(Document, job.document_id)

            if document is None:
                await mark_job_succeeded(db, job.id)
                return True

            if document.status == "processed":
                await mark_job_succeeded(db, job.id)
                return True

            await mark_job_failed(
                db,
                job.id,
                error_code="extraction_failed",
                error_detail=document.processing_error,
            )

        return True

    async def run_forever(self) -> None:
        logger.info("Processing worker %s started", self.worker_id)

        try:
            while True:
                try:
                    worked = await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception(
                        "Processing worker %s failed while polling",
                        self.worker_id,
                    )
                    worked = False

                if not worked:
                    await asyncio.sleep(
                        max(0.2, settings.processing_worker_poll_seconds)
                    )
        finally:
            logger.info("Processing worker %s stopped", self.worker_id)


def start_processing_workers() -> list[asyncio.Task]:
    if not settings.processing_worker_enabled:
        return []

    concurrency = max(1, settings.processing_worker_concurrency)

    return [
        asyncio.create_task(ProcessingWorker(index).run_forever())
        for index in range(concurrency)
    ]


async def stop_processing_workers(
    tasks: list[asyncio.Task],
) -> None:
    for task in tasks:
        task.cancel()

    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
