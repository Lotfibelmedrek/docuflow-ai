
import asyncio

from contextlib import asynccontextmanager
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.api.v1.auth import router as auth_router
from app.api.v1.documents import router as documents_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.organizations import router as organizations_router
from app.api.v1.reviews import router as reviews_router
from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.services.document_intelligence import (
    backfill_document_intelligence,
)
from app.services.job_service import (
    enqueue_missing_jobs,
    requeue_stale_jobs,
)
from app.services.storage_service import ensure_bucket_exists
from app.services.throttling import purge_expired_counters
from app.workers.processing_worker import (
    start_processing_workers,
    stop_processing_workers,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create the documents bucket on first boot when storage is reachable.
    # A storage outage must not prevent the API from starting.
    try:
        await run_in_threadpool(ensure_bucket_exists)
    except Exception:
        pass

    # Resume durable extraction: abandon jobs left by a crashed process,
    # backfill jobs for documents that have none, then start the worker
    # slots. Failures here must not block startup.
    try:
        async with AsyncSessionLocal() as db:
            await requeue_stale_jobs(db)
            await enqueue_missing_jobs(db)
    except Exception:
        pass

    # Rate-limit counters are only useful for their window; drop the
    # rows that expired more than a day ago so the table stays small.
    try:
        async with AsyncSessionLocal() as db:
            await purge_expired_counters(db)
    except Exception:
        pass

    workers = start_processing_workers()

    async def _backfill_intelligence() -> None:
        try:
            async with AsyncSessionLocal() as db:
                await backfill_document_intelligence(db)
        except Exception:
            pass

    backfill_task = asyncio.create_task(_backfill_intelligence())

    yield

    backfill_task.cancel()
    await asyncio.gather(backfill_task, return_exceptions=True)
    await stop_processing_workers(workers)

    await engine.dispose()


app = FastAPI(
    title="DocuFlow AI API",
    description="Enterprise Document Intelligence Platform",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in settings.cors_origins.split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Attach baseline security headers to every API response."""

    response = await call_next(request)

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = (
        "max-age=63072000; includeSubDomains"
    )
    response.headers["Content-Security-Policy"] = "default-src 'none'"
    response.headers["Cache-Control"] = "no-store"

    return response

# Authentication routes
app.include_router(
    auth_router,
    prefix="/api/v1",
)
# Documents routes
app.include_router(
    documents_router,
    prefix="/api/v1",
)
# Processing job routes
app.include_router(
    jobs_router,
    prefix="/api/v1",
)
# Human review routes
app.include_router(
    reviews_router,
    prefix="/api/v1",
)
# Organization management routes
app.include_router(
    organizations_router,
    prefix="/api/v1",
)


@app.get("/")
async def root():
    return {
        "message": "Welcome to DocuFlow AI",
        "version": "0.2.0",
    }


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "docuflow-api",
        "version": "0.2.0",
    }


@app.get("/health/database")
async def database_health_check():
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

        return {
            "status": "ok",
            "database": "PostgreSQL",
            "connection": "successful",
        }

    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection failed",
        ) from exc


def _google_gsi_reachable() -> bool:
    """Check that this host can reach Google's token signing keys.

    These are the keys `google-auth` downloads to verify every ID
    token, so this probe reflects the real dependency of the login
    endpoint (accounts.google.com rejects non-browser user agents).
    """

    request = Request(
        "https://www.googleapis.com/oauth2/v3/certs",
        headers={
            "User-Agent": "DocuFlow-AI/0.2 (+diagnostics)",
        },
    )

    try:
        with urlopen(request, timeout=5) as response:
            return 200 <= response.status < 400
    except Exception:
        return False


@app.get("/health/google")
async def google_health_check():
    """Non-secret diagnostics for the Google Sign-In setup.

    The client ID is public (it is shipped to every browser) and the
    origins below are already part of the CORS configuration. No
    credential or secret is exposed here.
    """

    return {
        "google_client_id": settings.google_client_id,
        "frontend_url": settings.frontend_url,
        "cors_origins": [
            origin.strip()
            for origin in settings.cors_origins.split(",")
            if origin.strip()
        ],
        "gsi_reachable": await run_in_threadpool(
            _google_gsi_reachable
        ),
        "smtp_configured": bool(settings.smtp_host),
        "require_email_verification": settings.require_email_verification,
    }
