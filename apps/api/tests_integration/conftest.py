"""Integration test harness backed by an ephemeral PostgreSQL database."""

import asyncio
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import httpx
import pytest_asyncio
from sqlalchemy import text

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.core.config import settings  # noqa: E402

TEST_DB_NAME = f"docuflow_it_{uuid.uuid4().hex[:10]}"

TABLES = (
    "users",
    "organizations",
    "auth_sessions",
    "auth_tokens",
    "oauth_accounts",
    "memberships",
    "login_attempts",
    "document_chunks",
    "documents",
    "processing_jobs",
    "idempotency_keys",
    "audit_events",
    "review_events",
    "rate_limit_counters",
)


async def _admin_execute(sql: str) -> None:
    connection = await asyncpg.connect(
        user=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        host=settings.postgres_host,
        port=settings.postgres_port,
        database="postgres",
    )

    try:
        await connection.execute(sql)
    finally:
        await connection.close()


def pytest_sessionstart(session) -> None:
    asyncio.run(
        _admin_execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    )
    settings.postgres_db = TEST_DB_NAME
    os.environ["POSTGRES_DB"] = TEST_DB_NAME

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API_ROOT,
        env={**os.environ, "POSTGRES_DB": TEST_DB_NAME},
        check=True,
        capture_output=True,
    )


def pytest_sessionfinish(session, exitstatus) -> None:
    try:
        asyncio.run(
            _admin_execute(
                f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)'
            )
        )
    except Exception:
        pass


@dataclass
class Principal:
    organization_id: uuid.UUID
    user_id: uuid.UUID
    session_id: uuid.UUID
    email: str
    headers: dict[str, str]


@pytest_asyncio.fixture(scope="session")
async def _engine_ready():
    # Import after pytest_sessionstart has pointed settings at the test DB.
    from app.core.database import engine

    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def clean_database(_engine_ready):
    table_list = ", ".join(TABLES)

    async with _engine_ready.begin() as connection:
        await connection.execute(
            text(f"TRUNCATE TABLE {table_list} CASCADE")
        )

    yield

    async with _engine_ready.begin() as connection:
        await connection.execute(
            text(f"TRUNCATE TABLE {table_list} CASCADE")
        )


@pytest_asyncio.fixture
async def client():
    from app.main import app

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as http_client:
        yield http_client


@pytest_asyncio.fixture
async def make_principal():
    from app.core.security import create_access_token
    from app.core.database import AsyncSessionLocal
    from app.models.membership import Membership
    from app.models.organization import Organization
    from app.models.user import User
    from app.services.session_service import create_session

    async def _make(
        role: str = "owner",
        organization_id: uuid.UUID | None = None,
    ) -> Principal:
        suffix = uuid.uuid4().hex[:10]
        email = f"user-{suffix}@example.test"

        async with AsyncSessionLocal() as db:
            user = User(
                email=email,
                full_name=f"Test {suffix}",
                is_verified=True,
                is_active=True,
            )
            db.add(user)

            if organization_id is None:
                organization = Organization(
                    name=f"Org {suffix}",
                    slug=f"org-{suffix}",
                )
                db.add(organization)
                await db.flush()
                organization_id = organization.id

            await db.flush()

            db.add(
                Membership(
                    user_id=user.id,
                    organization_id=organization_id,
                    role=role,
                )
            )

            session, _refresh = await create_session(
                db,
                user.id,
                "pytest",
                "127.0.0.1",
            )
            await db.commit()

            token = create_access_token(user.id, session.id)

        return Principal(
            organization_id=organization_id,
            user_id=user.id,
            session_id=session.id,
            email=email,
            headers={"Authorization": f"Bearer {token}"},
        )

    return _make


@pytest_asyncio.fixture
async def make_document():
    from app.core.database import AsyncSessionLocal
    from app.models.document import Document

    async def _make(
        organization_id: uuid.UUID,
        uploaded_by: uuid.UUID | None = None,
        **overrides,
    ) -> Document:
        suffix = uuid.uuid4().hex[:10]
        values = {
            "organization_id": organization_id,
            "uploaded_by": uploaded_by,
            "filename": f"invoice-{suffix}.pdf",
            "storage_key": f"tests/{suffix}.pdf",
            "content_type": "application/pdf",
            "file_size": 1024,
            "status": "processed",
            "extracted_text": "Invoice INV-1 total 100 EUR",
            "page_count": 1,
            "word_count": 5,
            "extraction_method": "native",
            "document_type": "invoice",
            "language": "fr",
            "classification_confidence": 0.9,
            "structured_data": {
                "document_number": "INV-1",
                "total_amount": 100.0,
            },
            "validation_status": "unvalidated",
            "review_version": 0,
        }
        values.update(overrides)

        async with AsyncSessionLocal() as db:
            document = Document(**values)
            db.add(document)
            await db.commit()
            await db.refresh(document)

        return document

    return _make
