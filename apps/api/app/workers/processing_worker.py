
import asyncio
import logging
import socket
import threading
import uuid
from datetime import datetime, timezone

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

_worker_lock = threading.Lock()
_worker_state: dict[str, object] = {
    "enabled": bool(settings.processing_worker_enabled),
    "configured_concurrency": max(
        1, settings.processing_worker_concurrency
    ),
    "active_tasks": 0,
    "started_at": None,
    "stopped_at": None,
    "last_heartbeat_at": None,
    "processed_jobs": 0,
    "poll_failures": 0,
}


def _update_worker_state(**fields: object) -> None:
    with _worker_lock:
        _worker_state.update(fields)


def worker_health() -> dict[str, object]:
    """Return a point-in-time snapshot of the in-process worker state."""

    with _worker_lock:
        return dict(_worker_state)


def _record_job_processed() -> None:
    with _worker_lock:
        _worker_state["processed_jobs"] = (
            int(_worker_state.get("processed_jobs") or 0) + 1
        )


def _record_poll_failure() -> None:
    with _worker_lock:
        _worker_state["poll_failures"] = (
            int(_worker_state.get("poll_failures") or 0) + 1
        )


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
                _update_worker_state(
                    last_heartbeat_at=datetime.now(timezone.utc).isoformat()
                )
                try:
                    worked = await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    _record_poll_failure()
                    logger.exception(
                        "Processing worker %s failed while polling",
                        self.worker_id,
                    )
                    worked = False

                if worked:
                    _record_job_processed()
                else:
                    await asyncio.sleep(
                        max(0.2, settings.processing_worker_poll_seconds)
                    )
        finally:
            logger.info("Processing worker %s stopped", self.worker_id)


def start_processing_workers() -> list[asyncio.Task]:
    if not settings.processing_worker_enabled:
        _update_worker_state(
            enabled=False,
            active_tasks=0,
            started_at=None,
            stopped_at=datetime.now(timezone.utc).isoformat(),
        )
        return []

    concurrency = max(1, settings.processing_worker_concurrency)
    tasks = [
        asyncio.create_task(ProcessingWorker(index).run_forever())
        for index in range(concurrency)
    ]
    now = datetime.now(timezone.utc).isoformat()
    _update_worker_state(
        enabled=True,
        configured_concurrency=concurrency,
        active_tasks=len(tasks),
        started_at=now,
        stopped_at=None,
        last_heartbeat_at=now,
        processed_jobs=0,
        poll_failures=0,
    )

    return tasks


async def stop_processing_workers(
    tasks: list[asyncio.Task],
) -> None:
    for task in tasks:
        task.cancel()

    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

    _update_worker_state(
        active_tasks=0,
        stopped_at=datetime.now(timezone.utc).isoformat(),
    )
