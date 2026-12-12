"""Resumable, budget-guarded embedding pipeline (design sections 4 and 5).

Flow for one (space, builder version, scope):
  documents without an active index entry in the space
  → provider.prepare_document (format + token validation/truncation)
  → de-duplicate by input_sha256 → cache lookup (hits are indexed with no API call)
  → batches (≤ provider.max_batch_size), bounded concurrency
  → per attempt: reserve spend (global ledger) → ONE provider request → settle
  → one transaction: cache rows + index entries.

Guarantees:
- A persisted vector for (space, input) is never requested again (lookup before reserve).
- A crash between a provider response and the commit can repeat one external call on
  resume; the first call's reservation stays `reserved` and is expired to `unknown`
  (counted as spent at its estimate), so spend is never under-counted.
- Attempts that fail with `billable_unknown` errors, and cancelled attempts, settle as
  `unknown`; rate-limited/permanent rejections, and attempts cancelled before the
  provider call, settle as `released`.
- Cancellation (SIGTERM, Ctrl-C) never leaves a reservation `reserved`: reserving,
  persisting and settling finish before the cancellation propagates.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import subprocess
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from git_affinity.config import Settings
from git_affinity.db.locks import LockGuard
from git_affinity.embeddings.retry import call_with_retries
from git_affinity.errors import (
    AmbiguousOutcomeError,
    EmbeddingProviderError,
    PersistenceError,
    SpendLimitExceededError,
)
from git_affinity.logging_config import redact
from git_affinity.schemas.embedding_protocols import (
    CacheEntry,
    EmbeddingProvider,
    EmbeddingStoreProtocol,
    StoredDocument,
)
from git_affinity.schemas.embeddings import (
    EmbeddingRunCounters,
    EmbeddingRunRecord,
    EmbeddingRunStatus,
    EmbeddingVector,
    EmbedResponse,
    LedgerStatus,
    PreparedInput,
    Representation,
)

log = logging.getLogger(__name__)

ESTIMATE_MARGIN = 1.10
PREPARE_CONCURRENCY = 8  # bounded parallel formatting/token counting (count_tokens calls)
STALE_RESERVATION_SECONDS = 600
MAX_FAILURES = 100


def git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except OSError:
        return None
    return out.stdout.strip() or None


DB_RETRIES = 4  # bounded retries for idempotent database writes/reads


async def with_db_retries[T](fn: Callable[[], Awaitable[T]], *, what: str) -> T:
    """Retry an IDEMPOTENT store call on transient database/network errors with
    exponential backoff (0.5, 1, 2, 4 s + jitter). Not used for `reserve_spend`."""
    for attempt in range(DB_RETRIES + 1):
        try:
            return await fn()
        except (PersistenceError, OSError, TimeoutError) as exc:
            if attempt >= DB_RETRIES:
                raise
            delay = 0.5 * 2**attempt * random.uniform(0.8, 1.2)
            log.warning(
                "database call failed; retrying",
                extra={
                    "ctx": {
                        "call": what,
                        "attempt": attempt + 1,
                        "error": type(exc).__name__,
                        "delay_s": round(delay, 2),
                    }
                },
            )
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")


async def finish_before_cancelling[T](aw: Awaitable[T]) -> T:
    """Run `aw` to completion even if the caller is cancelled, then re-raise the
    cancellation. For short bookkeeping that must not be cut in half (a hard kill can
    still interrupt it; that case is covered by reservation expiry)."""
    task = asyncio.ensure_future(aw)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def cost_usd(tokens: int, price_per_mtok: float) -> float:
    return tokens * price_per_mtok / 1_000_000


@dataclass
class _Pending:
    prepared: PreparedInput
    document_ids: list[int] = field(default_factory=list)


@dataclass
class EmbeddingPlan:
    """Result of planning without API calls (used by `embed estimate` and runs)."""

    documents: int
    unique_inputs: int
    cache_hits: int
    to_embed: int
    estimated_tokens: int
    estimated_cost_usd: float
    truncated: int
    max_input_tokens: int


class EmbeddingPipeline:
    def __init__(
        self,
        settings: Settings,
        provider: EmbeddingProvider,
        store: EmbeddingStoreProtocol,
        *,
        rng: random.Random | None = None,
        daily_scope_limit_usd: float | None = None,
    ) -> None:
        self._daily_scope_limit_usd = daily_scope_limit_usd
        self._settings = settings
        self._provider = provider
        self._store = store
        self._rng = rng or random.Random()
        concurrency = (
            settings.embed_gemini_concurrency
            if provider.space.provider.value == "gemini"
            else settings.embed_openai_concurrency
        )
        self._semaphore = asyncio.Semaphore(concurrency)
        self._counters = EmbeddingRunCounters()
        self._failures: list[dict[str, object]] = []
        self._run: EmbeddingRunRecord | None = None
        self._stop_reason: str | None = None
        self._failed_batches = 0
        self._guard: LockGuard | None = None

    # --- planning --------------------------------------------------------------------

    async def _prepare(
        self, documents: Sequence[StoredDocument]
    ) -> tuple[dict[str, _Pending], dict[str, CacheEntry]]:
        pending: dict[str, _Pending] = {}
        durable = await self._durable_counter()
        gate = asyncio.Semaphore(PREPARE_CONCURRENCY)

        async def prep(stored: StoredDocument) -> PreparedInput:
            async with gate:
                return await self._provider.prepare_document(stored.doc.title, stored.doc.text)

        try:
            prepared_all = await asyncio.gather(*(prep(d) for d in documents))
        finally:
            if durable is not None:
                await asyncio.shield(durable.flush())  # keep counting progress
                log.info(
                    "token counts",
                    extra={"ctx": {"cached": durable.hits, "counted": durable.misses}},
                )
        for stored, prepared in zip(documents, prepared_all, strict=True):  # order kept
            slot = pending.setdefault(prepared.input_sha256, _Pending(prepared))
            slot.document_ids.append(stored.id)
        cached = await self._store.get_cached(self._provider.space.space_key, list(pending))
        return pending, cached

    async def _durable_counter(self) -> Any:
        use = getattr(self._provider, "use_token_count_store", None)
        load = getattr(self._store, "load_token_counts", None)
        if use is None or load is None:
            return None
        durable = use(self._store)
        durable._memo.update(await load(durable.counter_key))
        return durable

    @staticmethod
    def _filter(
        documents: list[StoredDocument], representations: Sequence[Representation] | None
    ) -> list[StoredDocument]:
        if representations is None:
            return documents
        wanted = set(representations)
        return [d for d in documents if d.doc.representation in wanted]

    async def plan(
        self,
        builder_version: str,
        repository_ids: Sequence[int] | None,
        *,
        representations: Sequence[Representation] | None = None,
    ) -> EmbeddingPlan:
        space = self._provider.space
        await self._store.ensure_space(space)
        documents = self._filter(
            await self._store.unindexed_documents(
                space.space_key, builder_version, repository_ids=repository_ids
            ),
            representations,
        )
        pending, cached = await self._prepare(documents)
        misses = [p for h, p in pending.items() if h not in cached]
        tokens = sum(p.prepared.estimated_tokens for p in misses)
        return EmbeddingPlan(
            documents=len(documents),
            unique_inputs=len(pending),
            cache_hits=len(pending) - len(misses),
            to_embed=len(misses),
            estimated_tokens=tokens,
            estimated_cost_usd=cost_usd(tokens, space.price_per_mtok_usd),
            truncated=sum(1 for p in pending.values() if p.prepared.truncated),
            max_input_tokens=max(
                (p.prepared.estimated_tokens for p in pending.values()), default=0
            ),
        )

    # --- run -------------------------------------------------------------------------

    async def run(
        self,
        builder_version: str,
        repository_ids: Sequence[int] | None,
        *,
        scope: str,
        run_limit_usd: float | None = None,
        representations: Sequence[Representation] | None = None,
        cache_only: bool = False,
    ) -> EmbeddingRunRecord:
        space = self._provider.space
        await self._store.ensure_space(space)
        limit = (
            self._settings.embed_max_cost_usd_per_run if run_limit_usd is None else run_limit_usd
        )
        async with self._store.space_lock(space.space_key) as guard:
            self._guard = guard
            expired = await self._store.expire_stale_reservations(STALE_RESERVATION_SECONDS)
            if expired:
                log.warning("expired stale reservations", extra={"ctx": {"count": expired}})
            self._run = await self._store.create_embedding_run(
                space.space_key,
                builder_version,
                scope,
                {
                    "git_commit": git_commit(),
                    "sdk_version": self._provider.sdk_version,
                    "batch_size": self._provider.max_batch_size,
                    "run_limit_usd": limit,
                    "daily_scope_limit_usd": self._daily_scope_limit_usd,
                    "total_limit_usd": self._settings.embed_max_cost_usd_total,
                    "price_per_mtok_usd": space.price_per_mtok_usd,
                    "max_input_tokens": space.max_input_tokens,
                    "token_margin": self._settings.embed_token_margin,
                    "cache_only": cache_only,
                    "representations": (
                        sorted(r.value for r in representations) if representations else "all"
                    ),
                },
            )
            status = EmbeddingRunStatus.COMPLETED
            try:
                await self._execute(
                    builder_version, repository_ids, limit, representations, cache_only
                )
                if self._stop_reason is not None:
                    status = EmbeddingRunStatus.PARTIAL
                elif self._failed_batches:
                    status = EmbeddingRunStatus.FAILED
            except asyncio.CancelledError:
                if not guard.lost:  # after lock loss: no further writes
                    await asyncio.shield(self._finish(EmbeddingRunStatus.CANCELLED))
                raise
            except Exception as exc:
                self._record_failure("run", exc)
                await self._finish(EmbeddingRunStatus.FAILED)
                raise
            await self._finish(status)
        return self._run.model_copy(update={"status": status, "counters": self._counters})

    async def _finish(self, status: EmbeddingRunStatus) -> None:
        assert self._run is not None
        await self._store.update_embedding_run(
            self._run.id,
            status=status,
            counters=self._counters,
            failures=self._failures,
            completed=True,
        )

    def _record_failure(self, where: str, exc: BaseException) -> None:
        if len(self._failures) < MAX_FAILURES:
            self._failures.append(
                {"where": where, "error": type(exc).__name__, "message": redact(str(exc))[:300]}
            )

    async def _execute(
        self,
        builder_version: str,
        repository_ids: Sequence[int] | None,
        limit: float,
        representations: Sequence[Representation] | None,
        cache_only: bool = False,
    ) -> None:
        assert self._run is not None
        space = self._provider.space
        documents = self._filter(
            await self._store.unindexed_documents(
                space.space_key, builder_version, repository_ids=repository_ids
            ),
            representations,
        )
        c = self._counters
        c.documents_in_scope = len(documents)
        pending, cached = await self._prepare(documents)
        c.inputs_unique = len(pending)
        c.truncated = sum(1 for p in pending.values() if p.prepared.truncated)

        hits = [(doc_id, h) for h in cached for doc_id in pending[h].document_ids]
        if hits:
            c.index_entries_activated += await self._store.store_vectors_and_index(
                self._run.id, space.space_key, cache_entries=[], index=hits
            )
        c.cache_hits = len(cached)
        misses = [] if cache_only else [p for h, p in pending.items() if h not in cached]
        # Largest inputs first so a budget stop leaves cheap work, deterministic order.
        misses.sort(key=lambda p: (-p.prepared.estimated_tokens, p.prepared.input_sha256))
        size = self._provider.max_batch_size
        batches = [misses[i : i + size] for i in range(0, len(misses), size)]
        log.info(
            "embedding plan",
            extra={
                "ctx": {
                    "space": space.space_key,
                    "documents": len(documents),
                    "unique": len(pending),
                    "cache_hits": len(cached),
                    "batches": len(batches),
                }
            },
        )

        async def worker(batch: list[_Pending]) -> None:
            if self._stop_reason is not None:
                return
            async with self._semaphore:
                if self._stop_reason is not None:
                    return
                await self._embed_batch(batch, limit)

        async with asyncio.TaskGroup() as group:
            for batch in batches:
                group.create_task(worker(batch))

    async def _embed_batch(self, batch: list[_Pending], limit: float) -> None:
        assert self._run is not None
        space = self._provider.space
        run_id: UUID = self._run.id
        inputs = [p.prepared for p in batch]
        estimate = cost_usd(sum(i.estimated_tokens for i in inputs), space.price_per_mtok_usd)
        estimate *= ESTIMATE_MARGIN
        ledger_ids: list[int] = []
        ambiguous = 0

        async def attempt() -> tuple[EmbedResponse, int]:
            nonlocal ambiguous
            if ambiguous > self._settings.embed_max_ambiguous_retries:
                # The provider may already have processed (and billed) this batch:
                # stop instead of paying again. The batch stays unindexed for a later run.
                raise AmbiguousOutcomeError(
                    f"stopped after {ambiguous} ambiguous provider outcome(s) for this batch"
                )
            reserve = asyncio.ensure_future(
                self._store.reserve_spend(
                    run_id,
                    space.space_key,
                    estimate,
                    run_limit_usd=limit,
                    total_limit_usd=self._settings.embed_max_cost_usd_total,
                    daily_scope_limit_usd=self._daily_scope_limit_usd,
                )
            )
            try:
                ledger_id = await asyncio.shield(reserve)
            except asyncio.CancelledError:
                # Cancelled while reserving: the row may already be committed. Nothing
                # was sent to the provider, so release it instead of leaving it
                # `reserved` (it would later be expired and counted as spent).
                with contextlib.suppress(Exception):
                    orphan = await reserve
                    await self._store.settle_spend(orphan, LedgerStatus.RELEASED)
                raise
            ledger_ids.append(ledger_id)
            self._counters.requests += 1
            try:
                response = await self._provider.embed(inputs)
            except EmbeddingProviderError as exc:
                status = LedgerStatus.UNKNOWN if exc.billable_unknown else LedgerStatus.RELEASED
                await self._store.settle_spend(ledger_id, status)
                self._counters.failed_requests += 1
                if exc.billable_unknown:
                    self._counters.unknown_cost_usd += estimate
                    ambiguous += 1
                await self._log(
                    len(inputs), None, None, None, status.value, type(exc).__name__, None, ledger_id
                )
                raise
            except BaseException:
                # Cancellation or unexpected error after sending: may have been billed.
                await finish_before_cancelling(
                    self._store.settle_spend(ledger_id, LedgerStatus.UNKNOWN)
                )
                self._counters.unknown_cost_usd += estimate
                raise
            return response, ledger_id

        try:
            result = await call_with_retries(
                attempt,
                max_retries=self._settings.embed_max_retries,
                base=self._settings.embed_backoff_base_seconds,
                cap=self._settings.embed_backoff_max_seconds,
                rng=self._rng,
            )
        except SpendLimitExceededError as exc:
            self._stop_reason = str(exc)
            self._record_failure("budget", exc)
            log.warning("spend limit reached; stopping", extra={"ctx": {"error": str(exc)}})
            return
        except EmbeddingProviderError as exc:
            self._failed_batches += 1
            self._record_failure("batch", exc)
            log.warning(
                "batch failed", extra={"ctx": {"error": type(exc).__name__, "inputs": len(inputs)}}
            )
            return
        response, ledger_id = result.value
        c = self._counters
        c.retries += result.attempts - 1

        total_tokens, estimated = self._tokens(inputs, response)
        actual = cost_usd(total_tokens, space.price_per_mtok_usd)
        per_input = self._per_input_tokens(inputs, response, total_tokens)
        entries = []
        for pending, vector, tokens in zip(batch, response.vectors, per_input, strict=True):
            entries.append(
                CacheEntry(
                    input_sha256=pending.prepared.input_sha256,
                    vector=EmbeddingVector(
                        values=vector.values,
                        input_tokens=tokens,
                        tokens_estimated=vector.input_tokens is None,
                        provider_truncated=vector.provider_truncated,
                    ),
                    original_tokens=pending.prepared.original_tokens,
                    truncated=pending.prepared.truncated,
                    model_version=response.model_version,
                )
            )
        index = [(doc_id, p.prepared.input_sha256) for p in batch for doc_id in p.document_ids]
        if self._guard is not None:
            self._guard.ensure()

        # Paid vectors are persisted FIRST (idempotent, retried), then the reservation
        # is settled. The pair runs to completion even if the run is cancelled (SIGTERM,
        # Ctrl-C): a cancel between the two used to leave a stored, paid batch
        # `reserved`. If the process is killed before the vectors commit, the
        # reservation stays `reserved` and is later counted as `unknown` spend.
        async def persist_and_settle() -> int:
            n = await with_db_retries(
                lambda: self._store.store_vectors_and_index(
                    run_id, space.space_key, cache_entries=entries, index=index
                ),
                what="store_vectors_and_index",
            )
            await with_db_retries(
                lambda: self._store.settle_spend(
                    ledger_id, LedgerStatus.COMMITTED, actual_usd=actual, tokens=total_tokens
                ),
                what="settle_spend",
            )
            return n

        activated = await finish_before_cancelling(persist_and_settle())
        await self._log(
            len(inputs),
            total_tokens,
            actual,
            response.latency_ms,
            "committed",
            None,
            response.model_version,
            ledger_id,
            attempts=result.attempts,
            tokens_estimated=estimated,
        )
        c.embedded += len(batch)
        c.index_entries_activated += activated
        c.input_tokens += total_tokens
        c.tokens_estimated += total_tokens if estimated else 0
        c.cost_usd += actual
        c.latencies_ms.append(round(response.latency_ms, 1))
        await with_db_retries(
            lambda: self._store.update_embedding_run(run_id, counters=c),
            what="update_embedding_run",
        )

    @staticmethod
    def _tokens(inputs: Sequence[PreparedInput], response: EmbedResponse) -> tuple[int, bool]:
        if response.total_tokens is not None:
            return response.total_tokens, False
        reported = [v.input_tokens for v in response.vectors]
        if all(t is not None for t in reported):
            return sum(t for t in reported if t is not None), False
        return sum(i.estimated_tokens for i in inputs), True

    @staticmethod
    def _per_input_tokens(
        inputs: Sequence[PreparedInput], response: EmbedResponse, total: int
    ) -> list[int]:
        """Reported per-input tokens, else the request total apportioned by estimates."""
        if all(v.input_tokens is not None for v in response.vectors):
            return [int(v.input_tokens or 0) for v in response.vectors]
        weights = [max(1, i.estimated_tokens) for i in inputs]
        scale = total / sum(weights)
        return [round(w * scale) for w in weights]

    async def _log(
        self,
        n_inputs: int,
        tokens: int | None,
        cost: float | None,
        latency: float | None,
        status: str,
        error_type: str | None,
        model_version: str | None,
        ledger_id: int | None,
        *,
        attempts: int = 1,
        tokens_estimated: bool = False,
    ) -> None:
        assert self._run is not None
        await self._store.log_request(
            self._run.id,
            self._provider.space.space_key,
            n_inputs=n_inputs,
            input_tokens=tokens,
            tokens_estimated=tokens_estimated,
            cost_usd=cost,
            latency_ms=latency,
            attempts=attempts,
            status=status,
            error_type=error_type,
            sdk_version=self._provider.sdk_version,
            model_version=model_version,
            ledger_id=ledger_id,
        )
