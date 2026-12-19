
import asyncio
import secrets
import time
import uuid

from contextlib import asynccontextmanager
from urllib.request import Request as UrlRequest, urlopen

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.analytics import router as analytics_router
from app.api.v1.auth import router as auth_router
from app.api.v1.documents import router as documents_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.organizations import router as organizations_router
from app.api.v1.reviews import router as reviews_router
from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.core.metrics import request_metrics
from app.core.observability import (
    METRICS_TOKEN_HEADER,
    REQUEST_ID_HEADER,
    configure_logging,
    normalize_request_id,
    report_exception,
    request_id_context,
    request_logger,
)
from app.services.health import build_readiness, liveness_payload
from app.services.document_intelligence import (
    backfill_document_intelligence,
)
from app.services.job_service import (
    enqueue_missing_jobs,
    requeue_stale_jobs,
)
from app.services.rag_index import backfill_document_chunks
from app.services.storage_service import ensure_bucket_exists
from app.services.throttling import purge_expired_counters
from app.workers.processing_worker import (
    start_processing_workers,
    stop_processing_workers,
    worker_health,
)

configure_logging()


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

        try:
            async with AsyncSessionLocal() as db:
                await backfill_document_chunks(db)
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


ERROR_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def error_code_for(status_code: int) -> str:
    return ERROR_CODES.get(status_code, "error")


def error_payload(
    request: Request,
    detail,
    status_code: int,
) -> dict:
    return {
        "detail": detail,
        "error_code": error_code_for(status_code),
        "request_id": getattr(request.state, "request_id", None),
    }


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_payload(request, exc.detail, exc.status_code),
        headers=dict(exc.headers or {}),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=error_payload(
            request,
            jsonable_encoder(exc.errors()),
            status.HTTP_422_UNPROCESSABLE_ENTITY,
        ),
    )


def _metric_route(request: Request, status_code: int) -> str:
    route = request.scope.get("route")
    route_path = getattr(route, "path", None)

    if route_path:
        return route_path

    if status_code in (404, 405):
        return "unmatched"

    return request.url.path


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Attach a request id to responses and structured request logs."""

    request_id = normalize_request_id(
        request.headers.get(REQUEST_ID_HEADER)
    ) or uuid.uuid4().hex

    token = request_id_context.set(request_id)
    request.state.request_id = request_id
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        await run_in_threadpool(
            report_exception,
            exc,
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            duration_ms=duration_ms,
        )
        request_metrics.observe(
            method=request.method,
            route=_metric_route(
                request, status.HTTP_500_INTERNAL_SERVER_ERROR
            ),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            duration_ms=duration_ms,
        )
        response = JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Internal server error",
                "error_code": "internal_error",
                "request_id": request_id,
            },
        )
    else:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        request_logger.info(
            "request completed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "route": _metric_route(request, response.status_code),
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        request_metrics.observe(
            method=request.method,
            route=_metric_route(request, response.status_code),
            status_code=response.status_code,
            duration_ms=duration_ms,
        )

    response.headers[REQUEST_ID_HEADER] = request_id
    request_id_context.reset(token)

    return response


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
# Business analytics routes
app.include_router(
    analytics_router,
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


@app.get("/health/live")
async def health_live():
    """Liveness probe: process is running and able to answer."""

    return liveness_payload()


@app.get("/health/ready")
async def health_ready():
    """Readiness probe: dependencies required to serve traffic."""

    async with AsyncSessionLocal() as db:
        payload, ready = await build_readiness(db)

    return JSONResponse(
        status_code=(
            status.HTTP_200_OK
            if ready
            else status.HTTP_503_SERVICE_UNAVAILABLE
        ),
        content=payload,
    )


@app.get("/health/metrics")
async def health_metrics(request: Request):
    """Low-cardinality request metrics, gated by METRICS_TOKEN."""

    expected = settings.metrics_token

    if expected is None or not expected.get_secret_value():
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content=error_payload(
                request,
                "Not Found",
                status.HTTP_404_NOT_FOUND,
            ),
        )

    provided = request.headers.get(METRICS_TOKEN_HEADER)

    if not provided or not secrets.compare_digest(
        provided, expected.get_secret_value()
    ):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=error_payload(
                request,
                "Invalid metrics token",
                status.HTTP_401_UNAUTHORIZED,
            ),
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {
        "metrics": request_metrics.snapshot(),
        "worker": worker_health(),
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

    request = UrlRequest(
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
