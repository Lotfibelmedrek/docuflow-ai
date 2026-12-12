
import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config


# Make the API package importable when Alembic runs.
API_DIR = Path(__file__).resolve().parents[1]

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))


from app.core.database import DATABASE_URL
from app.db.base import Base
from app.models import (
    AuthSession,
    AuthToken,
    LoginAttempt,
    Membership,
    OAuthAccount,
    Organization,
    User,
)


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


# Use the same PostgreSQL URL as the FastAPI application.
database_url = DATABASE_URL.render_as_string(
    hide_password=False
)

# Escape percent characters for ConfigParser.
config.set_main_option(
    "sqlalchemy.url",
    database_url.replace("%", "%%"),
)


# Load all SQLAlchemy models.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
