
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.api.v1.auth import router as auth_router
from app.api.v1.documents import router as documents_router
from app.api.v1.organizations import router as organizations_router
from app.core.config import settings
from app.core.database import engine
from app.services.storage_service import ensure_bucket_exists


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create the documents bucket on first boot when storage is reachable.
    # A storage outage must not prevent the API from starting.
    try:
        await run_in_threadpool(ensure_bucket_exists)
    except Exception:
        pass

    yield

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
