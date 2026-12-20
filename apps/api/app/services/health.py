"""Readiness checks for operational probes.

Liveness must stay a pure process check; readiness aggregates the
dependencies required to serve traffic: PostgreSQL, object storage, the
processing worker and (when configured) Redis.
"""

import asyncio
from datetime import datetime, timezone
from urllib.parse import urlparse

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.observability import request_logger
from app.services.storage_service import ensure_bucket_exists
from app.workers.processing_worker import worker_health

JOB_STATUSES = ("queued", "running", "succeeded", "failed")


def _parse_redis_target() -> tuple[str, int] | None:
    raw = settings.redis_url

    if not raw:
        return None

    parsed = urlparse(raw)

    if parsed.scheme not in ("redis", "rediss", "unix"):
        return None

    if parsed.scheme == "unix":
        return None

    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 6379

    return host, port


async def check_redis(timeout_seconds: float = 1.0) -> dict:
    if not settings.redis_url:
        return {"status": "disabled"}

    target = _parse_redis_target()

    if target is None:
        return {"status": "error", "detail": "Unsupported REDIS_URL"}

    host, port = target
    writer = None

    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=timeout_seconds,
        )
        return {"status": "ok"}
    except Exception:
        return {"status": "error", "detail": "Redis connection failed"}
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


def _safe_storage_error_message(exc: Exception) -> str:
    """Return a short diagnostic message with configured secrets masked."""

    message = str(exc)
    for secret in (
        settings.s3_access_key,
        settings.s3_secret_key.get_secret_value(),
        settings.postgres_password.get_secret_value(),
        settings.jwt_secret_key.get_secret_value(),
    ):
        if secret:
            message = message.replace(secret, "***")
    return " ".join(message.split())[:200]


async def check_storage() -> dict:
    timeout = max(0.5, settings.readiness_timeout_seconds)

    try:
        await asyncio.wait_for(
            run_in_threadpool(ensure_bucket_exists),
            timeout=timeout,
        )
        return {"status": "ok"}
    except asyncio.TimeoutError:
        return {"status": "error", "detail": "Storage probe timed out"}
    except Exception as exc:
        # Expose only a sanitized error code/message (never credentials) so
        # readiness probes and logs can distinguish a bad key from a bad
        # bucket/endpoint/network configuration.
        if isinstance(exc, ClientError):
            raw_code = str(exc.response.get("Error", {}).get("Code") or "")
            code = raw_code if raw_code.isalnum() and len(raw_code) <= 64 else "ClientError"
        elif isinstance(exc, BotoCoreError):
            code = type(exc).__name__
        elif isinstance(exc, ValueError):
            code = "InvalidConfiguration"
        else:
            code = type(exc).__name__

        message = _safe_storage_error_message(exc)
        request_logger.warning(
            "storage readiness check failed",
            exc_info=True,
            extra={"event": "storage_check_failed", "error_type": code},
        )
        return {
            "status": "error",
            "detail": "Storage unavailable",
            "error_code": code,
            "error_message": message,
        }


async def check_database(db: AsyncSession) -> tuple[dict, dict]:
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        return (
            {"status": "error", "detail": "Database unavailable"},
            {"status": "unavailable"},
        )

    counts = {name: 0 for name in JOB_STATUSES}

    try:
        rows = (
            await db.execute(
                text(
                    """
                    SELECT status, COUNT(*) AS count
                    FROM processing_jobs
                    GROUP BY status
                    """
                )
            )
        ).mappings().all()

        for row in rows:
            key = str(row["status"])
            if key in counts:
                counts[key] = int(row["count"] or 0)

        queue = {
            "status": "ok",
            "queued": counts["queued"],
            "running": counts["running"],
            "succeeded": counts["succeeded"],
            "failed": counts["failed"],
        }
        return {"status": "ok"}, queue
    except Exception:
        return (
            {"status": "ok"},
            {"status": "error", "detail": "Queue metrics unavailable"},
        )


def _check_worker() -> dict:
    state = worker_health()
    enabled = bool(state.get("enabled"))
    active = int(state.get("active_tasks") or 0)

    if not enabled:
        return state | {"status": "disabled"}

    if active <= 0:
        return state | {"status": "error", "detail": "No active worker"}

    return state | {"status": "ok"}


async def build_readiness(db: AsyncSession) -> tuple[dict, bool]:
    database, queue = await check_database(db)
    storage = await check_storage()
    redis = await check_redis()
    worker = _check_worker()

    ready = (
        database["status"] == "ok"
        and storage["status"] == "ok"
        and redis["status"] in ("ok", "disabled")
        and worker["status"] in ("ok", "disabled")
    )

    payload = {
        "status": "ready" if ready else "not_ready",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "database": database,
            "storage": storage,
            "redis": redis,
            "worker": worker,
        },
        "queue": queue,
    }

    return payload, ready


def liveness_payload() -> dict:
    state = worker_health()
    return {
        "status": "alive",
        "service": "docuflow-api",
        "version": "0.2.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "worker_enabled": bool(state.get("enabled")),
    }
