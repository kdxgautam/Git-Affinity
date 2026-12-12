"""Interfaces for M2 (primary-agent owned).

- `embeddings.gemini.GeminiProvider` and `embeddings.openai_provider.OpenAIProvider`
  implement `EmbeddingProvider`.
- `db.embedding_store.PostgresEmbeddingStore` implements `EmbeddingStoreProtocol`.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from git_affinity.db.locks import LockGuard
from git_affinity.schemas.embeddings import (
    EmbeddingRunCounters,
    EmbeddingRunRecord,
    EmbeddingRunStatus,
    EmbeddingVector,
    EmbedResponse,
    LedgerStatus,
    PreparedInput,
    Representation,
    SourceDocument,
    SpaceSpec,
    SubjectKind,
)


class EmbeddingProvider(Protocol):
    """Async embedding provider. No SDK-level retries: `embed_*` performs ONE request.

    Raises (git_affinity.errors): EmbeddingRateLimitedError, EmbeddingTransientError,
    EmbeddingPermanentError, ContextLengthError, EmbeddingTimeoutError. Never swallows
    CancelledError. Retries, budgets and batching live in the pipeline.
    """

    @property
    def space(self) -> SpaceSpec: ...

    @property
    def sdk_version(self) -> str: ...

    @property
    def max_batch_size(self) -> int: ...

    async def prepare_document(self, title: str, text: str) -> PreparedInput:
        """Format a document and enforce the token limit (truncating, and recording it)."""
        ...

    async def prepare_query(self, query: str) -> PreparedInput: ...

    async def embed(self, inputs: Sequence[PreparedInput]) -> EmbedResponse:
        """One request for up to `max_batch_size` already-prepared inputs (order kept)."""
        ...

    async def aclose(self) -> None: ...


class StoredDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    doc: SourceDocument


class IndexHit(BaseModel):
    """One scored index entry (chunk or profile) before repository-level aggregation."""

    model_config = ConfigDict(frozen=True)

    repository_id: int
    document_id: int
    representation: Representation
    chunk_index: int
    score: float  # cosine similarity (1 - cosine distance)


class CacheEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_sha256: str
    vector: EmbeddingVector
    original_tokens: int
    truncated: bool
    model_version: str | None


class EmbeddingStoreProtocol(Protocol):
    # Spaces / documents ---------------------------------------------------------------
    async def ensure_space(
        self, space: SpaceSpec, *, builder_versions: Sequence[str] = ...
    ) -> None: ...

    async def register_documents(
        self,
        subject_kind: SubjectKind,
        subject_id: int,
        builder_version: str,
        documents: Sequence[SourceDocument],
    ) -> list[StoredDocument]:
        """One transaction: supersede changed documents of this subject+builder (and
        deactivate their index entries), insert new ones, return the current set."""
        ...

    async def current_documents(
        self,
        builder_version: str,
        *,
        repository_ids: Sequence[int] | None = None,
        representations: Sequence[Representation] | None = None,
    ) -> list[StoredDocument]: ...

    async def unindexed_documents(
        self, space_key: str, builder_version: str, *, repository_ids: Sequence[int] | None
    ) -> list[StoredDocument]:
        """Current catalogue documents in scope without an active entry in this space."""
        ...

    # Cache / index --------------------------------------------------------------------
    async def get_cached(
        self, space_key: str, input_sha256s: Sequence[str]
    ) -> dict[str, CacheEntry]: ...

    async def store_vectors_and_index(
        self,
        run_id: UUID,
        space_key: str,
        *,
        cache_entries: Sequence[CacheEntry],
        index: Sequence[tuple[int, str]],  # (document_id, input_sha256)
    ) -> int:
        """One transaction: insert cache rows (ON CONFLICT DO NOTHING), then activate index
        entries for current documents. Returns the number of entries activated."""
        ...

    # Budget ledger ----------------------------------------------------------------------
    async def reserve_spend(
        self,
        run_id: UUID,
        space_key: str,
        estimated_usd: float,
        *,
        run_limit_usd: float,
        total_limit_usd: float,
        daily_scope_limit_usd: float | None = None,
    ) -> int:
        """Atomic, globally serialised reservation; raises SpendLimitExceededError."""
        ...

    async def settle_spend(
        self,
        ledger_id: int,
        status: LedgerStatus,
        *,
        actual_usd: float | None = None,
        tokens: int | None = None,
    ) -> None: ...

    async def expire_stale_reservations(self, older_than_seconds: int) -> int: ...

    async def spend_summary(self) -> dict[str, float]: ...

    # Runs and request log -----------------------------------------------------------------
    async def create_embedding_run(
        self, space_key: str, builder_version: str, scope: str, params: dict[str, object]
    ) -> EmbeddingRunRecord: ...

    async def update_embedding_run(
        self,
        run_id: UUID,
        *,
        status: EmbeddingRunStatus | None = None,
        counters: EmbeddingRunCounters | None = None,
        failures: Sequence[dict[str, object]] | None = None,
        completed: bool = False,
    ) -> None: ...

    async def log_request(
        self,
        run_id: UUID,
        space_key: str,
        *,
        n_inputs: int,
        input_tokens: int | None,
        tokens_estimated: bool,
        cost_usd: float | None,
        latency_ms: float | None,
        attempts: int,
        status: str,
        error_type: str | None,
        sdk_version: str,
        model_version: str | None,
        ledger_id: int | None,
    ) -> None: ...

    def space_lock(self, space_key: str) -> AbstractAsyncContextManager[LockGuard]:
        """Session advisory lock: one embedding run per space at a time."""
        ...

    # Retrieval ------------------------------------------------------------------------
    async def search(
        self,
        space_key: str,
        builder_version: str,
        representation: Representation,
        query_vector: Sequence[float],
        *,
        limit: int,
        repository_ids: Sequence[int] | None = None,
        exact: bool = True,
        ef_search: int | None = None,
    ) -> list[IndexHit]:
        """Isolated by space, builder, representation and activity; eligible catalogue
        repositories whose content_hash matches the document only."""
        ...

    async def get_query_vector(self, space_key: str, query_sha256: str) -> list[float] | None: ...

    async def put_query_vector(
        self,
        space_key: str,
        query_sha256: str,
        text: str,
        vector: Sequence[float],
        tokens: int | None,
    ) -> None: ...

    async def get_query_vectors(
        self, space_key: str, query_sha256s: Sequence[str]
    ) -> dict[str, list[float]]: ...

    async def put_query_vectors(
        self, space_key: str, rows: Sequence[tuple[str, str, Sequence[float], int | None]]
    ) -> None: ...
