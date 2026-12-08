"""Async Alembic environment for GitAffinity.

URL resolution order (first non-empty wins):
1. ``config.attributes["database_url"]`` (set by ``git_affinity.db.migrate``)
2. ``-x dburl=...`` on the alembic command line
3. ``Settings().ingestion_database_url()`` (DATABASE_DIRECT_URL, else DATABASE_URL)

The URL goes through ``prepare_async_url`` so libpq parameters (``sslmode``,
``channel_binding``) become verified-TLS asyncpg ``connect_args``. The URL is never
logged.

Online migrations run the async engine with ``asyncio.run``. That requires that no
event loop is running in the calling thread; async callers must use
``await asyncio.to_thread(upgrade_to_head, url)``.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from git_affinity.db import (
    embedding_models,  # noqa: F401  (registers M2 tables on Base)
    search_models,  # noqa: F401  (registers M3 tables on Base)
)
from git_affinity.db.engine import prepare_async_url
from git_affinity.db.models import Base

config = context.config

# Programmatic callers pass configure_logger=False so the application's logging
# (with its redaction filter) is not replaced by alembic.ini's configuration.
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _resolve_url() -> str:
    url = config.attributes.get("database_url")
    if isinstance(url, str) and url:
        return url
    x_url = context.get_x_argument(as_dictionary=True).get("dburl")
    if x_url:
        return x_url
    from git_affinity.config import Settings  # imported lazily: reads .env files

    return Settings().ingestion_database_url()


def _configure_and_run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        transaction_per_migration=False,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations(url: str) -> None:
    async_url, connect_args = prepare_async_url(url)
    engine = create_async_engine(async_url, poolclass=NullPool, connect_args=connect_args)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_configure_and_run)
    finally:
        await engine.dispose()


def run_migrations_offline() -> None:
    """Emit SQL without connecting (``alembic upgrade head --sql``); needs no URL."""
    context.configure(
        dialect_name="postgresql",
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if isinstance(connection, Connection):
        _configure_and_run(connection)
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(_run_async_migrations(_resolve_url()))
        return
    raise RuntimeError(
        "Alembic migrations cannot run inside a running event loop; "
        "call `await asyncio.to_thread(upgrade_to_head, url)` instead"
    )


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
