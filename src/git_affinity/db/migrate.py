"""Programmatic Alembic entry points (used by `git-affinity db migrate`).

`upgrade_to_head` is SYNCHRONOUS and must not be called from a thread that is running an
event loop (migrations/env.py drives the async engine with `asyncio.run`). From async
code call it as::

    await asyncio.to_thread(upgrade_to_head, database_url)

Migrations are additive; tooling never runs `downgrade`.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = _PROJECT_ROOT / "migrations"
ALEMBIC_INI = _PROJECT_ROOT / "alembic.ini"


def alembic_config(database_url: str | None = None) -> Config:
    """Alembic Config pointing at the repository's `migrations/` directory.

    The URL is passed via `attributes` (never written into the ini/main options, so it
    cannot be echoed by Alembic).
    """
    if not MIGRATIONS_DIR.is_dir():
        raise RuntimeError(f"Alembic migrations directory not found at {MIGRATIONS_DIR}")
    cfg = Config(str(ALEMBIC_INI)) if ALEMBIC_INI.is_file() else Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["configure_logger"] = False
    if database_url is not None:
        cfg.attributes["database_url"] = database_url
    return cfg


def upgrade_to_head(database_url: str) -> None:
    """Apply all pending migrations. Idempotent: a no-op when already at head."""
    command.upgrade(alembic_config(database_url), "head")


def head_revision() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


async def current_revision(engine: AsyncEngine) -> str | None:
    """Revision recorded in `alembic_version`, or None for an unmigrated database."""

    def _current(connection: Connection) -> str | None:
        return MigrationContext.configure(connection).get_current_revision()

    async with engine.connect() as connection:
        return await connection.run_sync(_current)
