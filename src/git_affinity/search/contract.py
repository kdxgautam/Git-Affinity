"""Result contract (design §10, R9).

Every source returns the same candidate shape (`SourcePage` of `SourceHit`s: repository
id, per-source score, 1-based rank, match reasons), so M4 hybrid ranking can consume
sources uniformly. Scores are per source and never combined: semantic = 1 - cosine
distance, lexical = ts_rank_cd, exact-name = 1.0 (full name) / 0.5 (bare name),
fuzzy-name = trigram similarity. `RepositoryCard.scores` holds each source's score for
that repository on this page (None where the source did not return it).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from git_affinity.search.filters import SearchFilters


class SourceName(StrEnum):
    SEMANTIC = "semantic"
    LEXICAL = "lexical"
    EXACT_NAME = "exact_name"
    FUZZY_NAME = "fuzzy_name"


ALL_SOURCES: frozenset[SourceName] = frozenset(SourceName)


class SourceStatus(StrEnum):
    OK = "ok"
    NO_LEXEMES = "no_lexemes"
    NOT_NAME_LIKE = "not_name_like"
    QUERY_NOT_CACHED = "query_not_cached"
    UNAVAILABLE = "unavailable"
    UNDERFILLED = "underfilled"
    DEPTH_LIMIT = "depth_limit"


class ServedBy(StrEnum):
    LEXICAL_GIN = "lexical_gin"
    EXACT_NAME = "exact_name_btree"
    FUZZY_NAME = "fuzzy_name_trgm"
    EXACT = "exact"
    HNSW_ITERATIVE_STRICT = "hnsw_iterative_strict"
    HNSW_OVERFETCH = "hnsw_overfetch"
    EXACT_FALLBACK = "exact_fallback"


class MatchReason(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: SourceName
    field: str
    detail: str | None = None
    value: float | None = None


class SourceHit(BaseModel):
    repository_id: int
    score: float
    rank: int
    match_reasons: list[MatchReason] = Field(default_factory=list)
    distance: float | None = None  # semantic only


class SourcePage(BaseModel):
    source: SourceName
    status: SourceStatus
    served_by: ServedBy | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    hits: list[SourceHit] = Field(default_factory=list)
    next_cursor: str | None = None
    depth: int = 0  # hits served before this page
    timing_ms: float = 0.0
    statements: int = 0
    underfilled: bool = False


class RepositoryCard(BaseModel):
    repository_id: int
    full_name: str
    html_url: str
    description: str | None = None
    primary_language: str | None = None
    license_spdx_id: str | None = None
    stargazers_count: int | None = None
    forks_count: int | None = None
    open_issues_count: int | None = None
    topics: list[str] = Field(default_factory=list)
    github_created_at: datetime | None = None
    github_pushed_at: datetime | None = None
    ingestion_source: str
    quality: dict[str, Any] | None = None
    scores: dict[SourceName, float | None] = Field(
        default_factory=lambda: dict.fromkeys(SourceName)
    )
    match_reasons: list[MatchReason] = Field(default_factory=list)


class IndexMetadata(BaseModel):
    space_key: str
    builder_version: str
    representation: str
    lexical_version: str
    tokenmap_version: str
    tokenmap_sha256: str
    lexical_rank: str
    lexical_key_version: str
    semantic_source_key_version: str
    feature_version: str
    vector_version: str | None
    pg_trgm_version: str | None
    as_of: str | None = None

    def request_part(self) -> dict[str, Any]:
        return self.model_dump(exclude={"as_of"})


class QueryEmbeddingInfo(BaseModel):
    requested: bool = False
    cache_hit: bool | None = None
    embedded: bool = False
    cost_usd: float = 0.0
    statements: int = 0


class SearchResponse(BaseModel):
    query: str
    normalised_query: str
    filters: SearchFilters
    sources: dict[SourceName, SourcePage]
    repositories: dict[int, RepositoryCard]
    ordered: list[int] | None = None
    index: IndexMetadata
    index_changed: bool = False
    query_embedding: QueryEmbeddingInfo = Field(default_factory=QueryEmbeddingInfo)
    statements: int = 0  # search transaction statements (excludes query embedding)
    # Wall-clock phases in ms: query_vector (cache lookup + any embedding), connect (pool
    # checkout incl. pre-ping, and BEGIN), prelude, sources (sum), commit, total.
    timings_ms: dict[str, float] = Field(default_factory=dict)
