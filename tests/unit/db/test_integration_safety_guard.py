"""The integration-test guard must refuse anything but a local `_test` database."""

from __future__ import annotations

import pytest

from tests.integration.safety import (
    DEFAULT_TEST_DATABASE_URL,
    TEST_DATABASE_URL_ENV,
    display_url,
    resolve_test_database_url,
    unsafe_reason,
)


@pytest.mark.parametrize(
    "url",
    [
        DEFAULT_TEST_DATABASE_URL,
        "postgresql://u:p@127.0.0.1:5432/app_test",
        "postgresql+asyncpg://u:p@[::1]/x_test",
    ],
)
def test_local_test_databases_are_accepted(url: str) -> None:
    assert unsafe_reason(url) is None


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("postgresql://u:p@ep-x-pooler.us-east-2.aws.neon.tech/neondb_test", "not local"),
        ("postgresql://u:p@db.example.com/app_test", "not local"),
        ("postgresql://u:p@localhost/git_affinity", "_test"),
        ("postgresql://u:p@localhost/test_db", "_test"),
        ("postgresql://u:p@localhost", "_test"),
        ("mysql://u:p@localhost/app_test", "scheme"),
        ("garbage", "parsed"),
    ],
)
def test_unsafe_databases_are_refused(url: str, fragment: str) -> None:
    reason = unsafe_reason(url)
    assert reason is not None and fragment in reason
    assert ":p@" not in reason


def test_url_comes_only_from_dedicated_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@remote.example.com/prod")
    monkeypatch.delenv(TEST_DATABASE_URL_ENV, raising=False)
    assert resolve_test_database_url() == DEFAULT_TEST_DATABASE_URL
    monkeypatch.setenv(TEST_DATABASE_URL_ENV, "postgresql://u:p@localhost/other_test")
    assert resolve_test_database_url() == "postgresql://u:p@localhost/other_test"


def test_display_url_masks_password() -> None:
    assert "s3cret" not in display_url("postgresql://u:s3cret@localhost/x_test")
