"""Typed application configuration (shared contract, owned by the primary agent).

Values are read from the process environment first, then `.env.local`, then `.env`.
Unrelated keys in those files (OpenAI, OAuth, Google Cloud) are ignored: M1 never
reads them.

Secrets are `SecretStr` so they are masked in `repr()`, logs and tracebacks.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# SPDX identifiers of OSI-approved licenses that GitHub's license detection reports.
# Source: https://spdx.org/licenses/ ("OSI Approved" column) cross-checked against
# https://opensource.org/licenses. Kept explicit so the policy is reviewable.
# NOASSERTION ("Other") and missing licenses are never accepted.
DEFAULT_LICENSE_ALLOWLIST: tuple[str, ...] = (
    "0BSD",
    "AFL-3.0",
    "AGPL-3.0",
    "AGPL-3.0-only",
    "AGPL-3.0-or-later",
    "Apache-2.0",
    "Artistic-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "BSD-3-Clause-Clear",
    "BSL-1.0",
    "CECILL-2.1",
    "ECL-2.0",
    "EPL-1.0",
    "EPL-2.0",
    "EUPL-1.1",
    "EUPL-1.2",
    "GPL-2.0",
    "GPL-2.0-only",
    "GPL-2.0-or-later",
    "GPL-3.0",
    "GPL-3.0-only",
    "GPL-3.0-or-later",
    "ISC",
    "LGPL-2.1",
    "LGPL-2.1-only",
    "LGPL-2.1-or-later",
    "LGPL-3.0",
    "LGPL-3.0-only",
    "LGPL-3.0-or-later",
    "LPPL-1.3c",
    "MIT",
    "MIT-0",
    "MPL-2.0",
    "MS-PL",
    "MS-RL",
    "MulanPSL-2.0",
    "NCSA",
    "OFL-1.1",
    "OSL-3.0",
    "PostgreSQL",
    "UPL-1.0",
    "Unlicense",
    "Zlib",
)


class Settings(BaseSettings):
    """All M1 runtime configuration. Construct via `get_settings()` in app code.

    Tests must construct `Settings(_env_file=None, ...)` so real secrets are never read.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),  # later files take priority
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Credentials / connectivity -------------------------------------------------
    github_token: SecretStr | None = None
    database_url: SecretStr | None = None
    # Direct (non-pooled) URL. Used for migrations and ingestion, because ingestion holds
    # session-level advisory locks that a transaction-mode pooler cannot provide.
    database_direct_url: SecretStr | None = None

    # --- GitHub client ---------------------------------------------------------------
    github_api_url: str = "https://api.github.com"
    github_api_version: str = "2022-11-28"
    github_max_concurrency: int = Field(default=5, ge=1, le=20)
    # Search is limited to 30 req/min and is the main secondary-limit risk: serialise it.
    github_search_concurrency: int = Field(default=1, ge=1, le=3)
    github_search_min_interval_seconds: float = Field(default=2.1, ge=0)
    github_max_retries: int = Field(default=4, ge=0, le=10)
    github_request_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    github_backoff_base_seconds: float = Field(default=1.0, gt=0)
    github_backoff_max_seconds: float = Field(default=120.0, gt=0)
    # Longest we will sleep for a primary-limit reset before giving up (run ends `partial`).
    github_max_rate_limit_wait_seconds: float = Field(default=900.0, ge=0)

    # --- Ingestion limits ------------------------------------------------------------
    ingest_batch_size: int = Field(default=100, ge=1, le=100)  # == GitHub max per_page
    ingest_max_repositories: int = Field(default=1000, ge=1)
    # Default raised from the proposed 500: each accepted repository costs ~1 README
    # request, so 1,000 repositories cannot fit in 500 requests.
    ingest_max_requests: int = Field(default=2000, ge=1)
    ingest_max_partitions: int = Field(default=200, ge=1)
    # Measured ~0.63 organisations per accepted repository in live runs (M1.md).
    ingest_max_organizations: int = Field(default=1500, ge=1)
    ingest_max_repos_per_org: int = Field(default=30, ge=1)
    ingest_max_org_expansions: int = Field(default=25, ge=0)
    ingest_max_readme_fetches: int = Field(default=1500, ge=0)
    ingest_max_pages_per_partition: int = Field(default=10, ge=1, le=10)  # 10*100 = 1,000 cap
    ingest_partition_seed: int = 20261207
    # Lease protecting a sync_state row from concurrent runs.
    ingest_partition_lease_seconds: int = Field(default=900, ge=30)

    # --- README / content ------------------------------------------------------------
    readme_max_bytes: int = Field(default=262_144, ge=1024)  # max downloaded bytes
    readme_max_retained_chars: int = Field(default=32_000, ge=500)  # max stored chars
    eligibility_min_text_chars: int = Field(default=120, ge=0)

    # --- Policy ----------------------------------------------------------------------
    # Comma-separated in the environment, e.g. LICENSE_ALLOWLIST=MIT,Apache-2.0
    license_allowlist: Annotated[tuple[str, ...], NoDecode] = DEFAULT_LICENSE_ALLOWLIST

    # --- Misc ------------------------------------------------------------------------
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["text", "json"] = "text"
    report_dir: str = "reports"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("license_allowlist", mode="before")
    @classmethod
    def _parse_allowlist(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(item.strip() for item in value.split(",") if item.strip())
        return value

    def require_github_token(self) -> str:
        if self.github_token is None or not self.github_token.get_secret_value():
            raise RuntimeError("GITHUB_TOKEN is not configured")
        return self.github_token.get_secret_value()

    def ingestion_database_url(self) -> str:
        """Direct URL when available (migrations, ingestion), else the pooled URL."""
        chosen = self.database_direct_url or self.database_url
        if chosen is None or not chosen.get_secret_value():
            raise RuntimeError("DATABASE_DIRECT_URL or DATABASE_URL must be configured")
        return chosen.get_secret_value()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
