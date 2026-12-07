"""Safety guard for integration tests that DROP and recreate the test database schema.

Only loopback hosts and database names ending in `_test` are accepted. `DATABASE_URL` /
`DATABASE_DIRECT_URL` are never consulted.
"""

from __future__ import annotations

import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

TEST_DATABASE_URL_ENV = "GIT_AFFINITY_TEST_DATABASE_URL"
DEFAULT_TEST_DATABASE_URL = (
    "postgresql://git_affinity:git_affinity@localhost:55432/git_affinity_test"
)
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def resolve_test_database_url() -> str:
    return os.environ.get(TEST_DATABASE_URL_ENV) or DEFAULT_TEST_DATABASE_URL


def unsafe_reason(url: str) -> str | None:
    """None when `url` is safe to wipe; otherwise a reason (never contains the password)."""
    try:
        parsed = make_url(url)
    except ArgumentError:
        return "the test database URL could not be parsed"
    if parsed.drivername.split("+", 1)[0] not in {"postgresql", "postgres"}:
        return f"unsupported scheme {parsed.drivername!r}"
    host = (parsed.host or "").lower().strip("[]")
    if host not in LOCAL_HOSTS:
        return f"host {parsed.host!r} is not local (allowed: {sorted(LOCAL_HOSTS)})"
    if not (parsed.database or "").endswith("_test"):
        return f"database {parsed.database!r} does not end with '_test'"
    return None


def display_url(url: str) -> str:
    return make_url(url).render_as_string(hide_password=True)
