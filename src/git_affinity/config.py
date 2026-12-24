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
    # M1.1 (audit R3): lower per-organisation cap; expansion needs repeated search hits.
    ingest_max_repos_per_org: int = Field(default=10, ge=1)
    ingest_expansion_min_eligible_hits: int = Field(default=2, ge=1)
    # Skip expanding organisations whose eligible hits are all zero-star repositories
    # created on the same UTC day (bulk-created organisations, M1 audit).
    ingest_expansion_skip_bursts: bool = True
    # M1.1 (audit R2): maximum share of SEARCH ITEMS SEEN in a run per creation-window
    # tier, enforced on actual progress (split children included).
    ingest_max_recent90_share: float = Field(default=0.34, gt=0, le=1)
    ingest_max_recent365_share: float = Field(default=0.34, gt=0, le=1)
    ingest_quota_min_items: int = Field(default=200, ge=0)
    ingest_max_domain_share: float = Field(default=0.25, gt=0, le=1)
    # Split children are queued separately (not ahead of everything) and capped per run.
    ingest_max_split_children: int = Field(default=40, ge=0)
    ingest_max_org_expansions: int = Field(default=25, ge=0)
    ingest_max_readme_fetches: int = Field(default=1500, ge=0)
    ingest_max_pages_per_partition: int = Field(default=10, ge=1, le=10)  # 10*100 = 1,000 cap
    ingest_partition_seed: int = 20261207
    # Lease protecting a sync_state row from concurrent runs.
    ingest_partition_lease_seconds: int = Field(default=900, ge=30)
    # Keep-alive for session advisory-lock connections (Neon closes idle connections).
    db_lock_heartbeat_seconds: float = Field(default=30.0, gt=0, le=300)

    # --- README / content ------------------------------------------------------------
    readme_max_bytes: int = Field(default=262_144, ge=1024)  # max downloaded bytes
    readme_max_retained_chars: int = Field(default=32_000, ge=500)  # max stored chars
    eligibility_min_text_chars: int = Field(default=120, ge=0)

    # --- Policy ----------------------------------------------------------------------
    # Comma-separated in the environment, e.g. LICENSE_ALLOWLIST=MIT,Apache-2.0
    license_allowlist: Annotated[tuple[str, ...], NoDecode] = DEFAULT_LICENSE_ALLOWLIST

    # --- Embeddings (M2) --------------------------------------------------------------
    # Vertex AI uses Application Default Credentials; only the project is configured.
    google_cloud_project: str | None = None
    openai_api_key: SecretStr | None = None
    embed_gemini_model: str = "gemini-embedding-2"
    # Verified 2026-12-07: `global` and `us` serve gemini-embedding-2; regional ids 404.
    embed_gemini_location: str = "global"
    embed_openai_model: str = "text-embedding-3-large"
    embed_dimensions: int = Field(default=768, ge=64, le=3072)
    embed_format_version: str = "f1"
    embed_gemini_price_per_mtok: float = Field(default=0.20, ge=0)  # Vertex online, text
    embed_openai_price_per_mtok: float = Field(default=0.13, ge=0)
    embed_max_cost_usd_per_run: float = Field(default=1.00, ge=0)
    embed_max_cost_usd_total: float = Field(default=5.00, ge=0)
    # M4.1 LLM judging: a separate budget (judge_spend_ledger). The total defaults to 0
    # so that no paid judging happens until a budget is set explicitly.
    judge_max_cost_usd_total: float = Field(default=0.0, ge=0, le=100)
    judge_location: str = "global"
    embed_gemini_concurrency: int = Field(default=4, ge=1, le=32)
    embed_openai_concurrency: int = Field(default=4, ge=1, le=32)
    embed_gemini_batch_size: int = Field(default=32, ge=1, le=250)  # API max 250
    embed_openai_batch_size: int = Field(default=64, ge=1, le=2048)
    embed_max_input_tokens: int = Field(default=8192, ge=256)
    # Safety margin below the provider limit for tokenizer disagreement.
    embed_token_margin: int = Field(default=192, ge=0)
    embed_max_retries: int = Field(default=5, ge=0, le=10)
    # Retries allowed after an ambiguous (possibly billed) failure of the same batch.
    embed_max_ambiguous_retries: int = Field(default=1, ge=0, le=3)
    embed_request_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    embed_backoff_base_seconds: float = Field(default=1.0, gt=0)
    embed_backoff_max_seconds: float = Field(default=60.0, gt=0)
    embed_chunk_target_chars: int = Field(default=1600, ge=200)
    embed_max_chunks: int = Field(default=8, ge=1, le=64)
    embed_profile_max_chars: int = Field(default=24_000, ge=1000)

    # --- Search (M3) ------------------------------------------------------------------
    search_default_limit: int = Field(default=20, ge=1, le=100)
    search_max_page_depth: int = Field(default=500, ge=1, le=1000)
    # Production default (M3.md §4, §9): HNSW with ef_search=100 (unfiltered recall@10
    # 0.993 at the same latency as 40). `exact` stays available via SEARCH_SEMANTIC_MODE.
    search_semantic_mode: Literal["auto", "exact", "hnsw"] = "hnsw"
    search_hnsw_ef_search: int = Field(default=100, ge=1, le=1000)
    # HNSW modes use exact search when filters leave fewer eligible repositories than
    # this (measured crossover, M3.md §5); 0 disables.
    search_exact_below_candidates: int = Field(default=400, ge=0, le=100_000)
    search_hnsw_max_scan_tuples: int = Field(default=20_000, ge=1000, le=1_000_000)
    search_overfetch_factor: int = Field(default=4, ge=1, le=10)
    search_fallback_exact: bool = True
    search_lexical_mode: Literal["any", "all"] = "any"
    search_fuzzy_threshold: float = Field(default=0.3, ge=0.1, le=1.0)
    search_refresh_batch_size: int = Field(default=200, ge=1, le=1000)

    # --- GitHub OAuth sign-in (public web app) -----------------------------------------
    # Sign-in is disabled unless the client id, client secret and session secret are set.
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_redirect_uri: str | None = None
    session_secret: SecretStr | None = None  # HMAC key for the `ga_session` cookie
    session_max_age_seconds: int = Field(default=30 * 24 * 3600, ge=60)

    # --- M23 recommendation & developer-profile flags (all default off/safe) --------
    recommend_eligibility_policy: Literal["off", "stars30"] = "off"
    recommend_contrib_policy_version: Literal["m20", "v2.1"] = "m20"
    recommend_dev_profile_mode: Literal["off", "deterministic", "gemini_opt_in"] = "off"
    recommend_sections: Literal["default", "profile_aware"] = "default"
    recommend_feedback_rerank: bool = False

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

    def require_openai_key(self) -> str:
        if self.openai_api_key is None or not self.openai_api_key.get_secret_value():
            raise RuntimeError("OPENAI_API_KEY is not configured")
        return self.openai_api_key.get_secret_value()

    def require_google_project(self) -> str:
        if not self.google_cloud_project:
            raise RuntimeError("GOOGLE_CLOUD_PROJECT is not configured")
        return self.google_cloud_project

    def ingestion_database_url(self) -> str:
        """Direct URL when available (migrations, ingestion), else the pooled URL."""
        chosen = self.database_direct_url or self.database_url
        if chosen is None or not chosen.get_secret_value():
            raise RuntimeError("DATABASE_DIRECT_URL or DATABASE_URL must be configured")
        return chosen.get_secret_value()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
