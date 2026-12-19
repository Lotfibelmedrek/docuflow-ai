
import ssl
from collections.abc import AsyncIterator

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings


def build_postgres_connect_args(
    ssl_mode: str | None,
    ssl_ca_file: str | None = None,
) -> dict:
    """Translate POSTGRES_SSL_MODE into asyncpg connect args.

    The default (``disable``) keeps local development and CI unchanged.
    ``require`` encrypts without certificate verification, while ``verify-ca``
    and ``verify-full`` verify the server certificate (against the system
    trust store or ``POSTGRES_SSL_CA_FILE``).
    """

    mode = (ssl_mode or "disable").strip().lower()

    if mode in ("", "disable"):
        return {}

    if mode not in ("require", "verify-ca", "verify-full"):
        raise ValueError(f"Unsupported POSTGRES_SSL_MODE: {ssl_mode!r}")

    context = ssl.create_default_context(cafile=ssl_ca_file or None)

    if mode == "require":
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    elif mode == "verify-ca":
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
    else:
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED

    return {"ssl": context}


# Build the PostgreSQL connection URL safely.
DATABASE_URL = URL.create(
    drivername="postgresql+asyncpg",
    username=settings.postgres_user,
    password=settings.postgres_password.get_secret_value(),
    host=settings.postgres_host,
    port=settings.postgres_port,
    database=settings.postgres_db,
)


# Create the asynchronous database engine.
engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    connect_args=build_postgres_connect_args(
        settings.postgres_ssl_mode,
        settings.postgres_ssl_ca_file,
    ),
)


# Create database sessions.
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Reusable database dependency for FastAPI endpoints.
async def get_db() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session
