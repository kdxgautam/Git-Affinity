"""Root test configuration (primary-agent owned).

Unit tests must never read real credentials: `make_settings` builds Settings with
`_env_file=None` and dummy secrets, and the autouse fixture strips credential
variables from the process environment.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from git_affinity.config import Settings

_CREDENTIAL_VARS = (
    "GITHUB_TOKEN",
    "DATABASE_URL",
    "DATABASE_DIRECT_URL",
    "OPENAI_API_KEY",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GEMINI_API_KEY",
)


@pytest.fixture(autouse=True)
def _no_real_credentials(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in _CREDENTIAL_VARS:
        monkeypatch.delenv(name, raising=False)
    yield


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    def _factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "github_token": "test-token-not-real",
            "database_url": "postgresql://user:pass@localhost:5432/git_affinity_test",
            "github_backoff_base_seconds": 0.001,
            "github_backoff_max_seconds": 0.01,
            "github_search_min_interval_seconds": 0.0,
            "openai_api_key": "sk-test-not-real",
            "google_cloud_project": "test-project",
            "embed_backoff_base_seconds": 0.001,
            "embed_backoff_max_seconds": 0.01,
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return _factory
