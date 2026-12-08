"""Embedding contracts (M2, primary-agent owned).

Terminology (see .kiro/specs/m2-embeddings/design.md):
- space: (provider, model, dimensions, format version). Vectors from different spaces are
  never compared. `space_key` example: "gemini-embedding-2:768:f1".
- document: provider-independent text for one subject + representation (builder-versioned).
- prepared input: the exact string sent to a provider after formatting and token capping.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Provider(StrEnum):
    GEMINI = "gemini"
    OPENAI = "openai"


class Representation(StrEnum):
    PROFILE = "profile"  # one canonical repository-level vector
    CHUNK = "chunk"  # README sections


class SubjectKind(StrEnum):
    CATALOG = "catalog"  # repositories table (searchable when eligible)
    EXTERNAL = "external"  # external_repositories (never searchable)


class SectionKind(StrEnum):
    INTRO = "intro"
    OVERVIEW = "overview"
    FEATURES = "features"
    INSTALL = "install"
    GETTING_STARTED = "getting_started"
    USAGE = "usage"
    DEVELOPMENT = "development"
    BUILDING = "building"
    TESTING = "testing"
    CONTRIBUTING = "contributing"
    ARCHITECTURE = "architecture"
    API = "api"
    EXAMPLES = "examples"
    FAQ = "faq"
    OTHER = "other"
    # Dropped (never embedded):
    LICENSE = "license"
    BADGES = "badges"
    CHANGELOG = "changelog"
    CONTRIBUTORS = "contributors"
    SPONSORS = "sponsors"
    ACKNOWLEDGEMENTS = "acknowledgements"
    CITATION = "citation"
    TOC = "toc"


DROPPED_SECTIONS: frozenset[SectionKind] = frozenset(
    {
        SectionKind.LICENSE,
        SectionKind.BADGES,
        SectionKind.CHANGELOG,
        SectionKind.CONTRIBUTORS,
        SectionKind.SPONSORS,
        SectionKind.ACKNOWLEDGEMENTS,
        SectionKind.CITATION,
        SectionKind.TOC,
    }
)
CONTRIBUTION_SECTIONS: frozenset[SectionKind] = frozenset(
    {
        SectionKind.CONTRIBUTING,
        SectionKind.DEVELOPMENT,
        SectionKind.GETTING_STARTED,
        SectionKind.INSTALL,
        SectionKind.BUILDING,
        SectionKind.TESTING,
    }
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SpaceSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: Provider
    model_id: str
    dimensions: int
    format_version: str
    max_input_tokens: int
    price_per_mtok_usd: float

    @property
    def space_key(self) -> str:
        return f"{self.model_id}:{self.dimensions}:{self.format_version}"


class SourceDocument(BaseModel):
    """Provider-independent document produced by a builder."""

    model_config = ConfigDict(frozen=True)

    subject_kind: SubjectKind
    subject_id: int  # repositories.github_id or external_repositories.github_id
    builder_version: str
    representation: Representation
    chunk_index: int = 0  # 0 for profile
    section_kind: SectionKind | None = None
    section_title: str | None = None
    title: str  # e.g. full_name; used by Gemini document formatting
    text: str
    # Freshness key over ALL builder inputs (documents.source_key, version sk1): content
    # hash + full name + organisation + language + license. Column name kept from M2.
    source_content_hash: str | None

    @property
    def text_sha256(self) -> str:
        return sha256_text(f"{self.title}\x1f{self.text}")


class PreparedInput(BaseModel):
    """Exact provider input. `input_sha256` is the cache key within a space."""

    model_config = ConfigDict(frozen=True)

    text: str
    input_sha256: str
    estimated_tokens: int
    original_tokens: int
    truncated: bool


class EmbeddingVector(BaseModel):
    model_config = ConfigDict(frozen=True)

    values: list[float]
    input_tokens: int | None  # provider-reported per-input tokens, if available
    tokens_estimated: bool
    provider_truncated: bool = False  # provider says it truncated (should never happen)


class EmbedResponse(BaseModel):
    """One provider request's outcome."""

    model_config = ConfigDict(frozen=True)

    vectors: list[EmbeddingVector]
    total_tokens: int | None  # provider-reported request total
    model_version: str | None
    latency_ms: float
    attempts: int


class LedgerStatus(StrEnum):
    RESERVED = "reserved"
    COMMITTED = "committed"
    RELEASED = "released"  # provably not billed
    UNKNOWN = "unknown"  # may have been billed (timeout, cancellation, crash)


class EmbeddingRunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"  # spend limit reached
    FAILED = "failed"
    CANCELLED = "cancelled"


class EmbeddingRunCounters(BaseModel):
    documents_in_scope: int = 0
    inputs_unique: int = 0
    cache_hits: int = 0
    embedded: int = 0
    truncated: int = 0
    requests: int = 0
    failed_requests: int = 0
    retries: int = 0
    input_tokens: int = 0
    tokens_estimated: int = 0
    cost_usd: float = 0.0
    unknown_cost_usd: float = 0.0
    index_entries_activated: int = 0
    latencies_ms: list[float] = Field(default_factory=list)


class EmbeddingRunRecord(BaseModel):
    id: UUID
    space_key: str
    builder_version: str
    scope: str
    status: EmbeddingRunStatus
    counters: EmbeddingRunCounters
    started_at: datetime
    completed_at: datetime | None = None
