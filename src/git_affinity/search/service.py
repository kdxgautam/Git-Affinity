"""`SearchService`: four independent retrieval sources behind one result contract.

Round trips per request (design §12, R11):
1. semantic requested: ONE `get_query_vectors` statement (query cache). A miss with
   `cache_only=False` goes through the M2 budgeted path (`eval.harness.embed_queries`:
   ledger reservation, provider call, settlement, request log, `put_query_vectors`);
   those statements are reported separately in `query_embedding.statements`.
2. ONE transaction: one prelude statement (`set_config(..., true)` settings + `as_of`
   parts), then one statement per executed source, plus at most one `exact_fallback`
   statement for an underfilled HNSW page. Sources that need no SQL (`not_name_like`,
   `no_lexemes` detected in Python, `query_not_cached`, `unavailable`, `depth_limit`)
   issue none. Capabilities are detected once per service instance.

Pagination limitations (R10.5):
- Approximate retrieval: HNSW pages can miss results that exact search returns, and
  consecutive HNSW pages are not guaranteed to be monotonic against the exact order;
  depth is bounded by `hnsw.ef_search` and `hnsw.max_scan_tuples` (underfilled pages
  fall back to exact by default).
- Changing catalogue: pages are not a snapshot. Repositories added, refreshed,
  re-embedded or made ineligible between pages can appear, disappear, repeat or move
  across page boundaries. `index_changed` reports a different `as_of` (lexical refresh
  runs and production index entries); it does not track ingestion edits.
- Depth is capped at `max_page_depth` (500) hits per source (`depth_limit`).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final, Protocol

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from git_affinity.config import Settings
from git_affinity.db.embedding_models import EMBEDDING_DIMENSIONS
from git_affinity.db.embedding_store import hnsw_index_name
from git_affinity.documents.source_key import SOURCE_KEY_VERSION
from git_affinity.errors import GitAffinityError
from git_affinity.quality.features import FEATURE_VERSION
from git_affinity.schemas.embeddings import Representation
from git_affinity.search.capabilities import (
    Capabilities,
    SemanticMode,
    detect_capabilities,
    select_semantic_path,
)
from git_affinity.search.contract import (
    ALL_SOURCES,
    IndexMetadata,
    MatchReason,
    QueryEmbeddingInfo,
    RepositoryCard,
    SearchResponse,
    ServedBy,
    SourceHit,
    SourceName,
    SourcePage,
    SourceStatus,
)
from git_affinity.search.cursor import (
    Cursor,
    InvalidCursorError,
    decode_cursor,
    encode_cursor,
    request_sha256,
)
from git_affinity.search.documents import LEXICAL_KEY_VERSION, LEXICAL_RANK, LEXICAL_VERSION
from git_affinity.search.filters import SearchFilters, compile_filters
from git_affinity.search.query import LexicalMode, parse_lexical, parse_name
from git_affinity.search.sources import (
    LEXICAL_PLANNER_SETTINGS,
    Keyset,
    Statement,
    exact_name_statement,
    fuzzy_name_statement,
    lexical_statement,
    prelude_statement,
    reset_statement,
    semantic_statement,
    settings_statement,
)
from git_affinity.search.tokenmap import TOKENMAP_SHA256, TOKENMAP_VERSION

log = logging.getLogger(__name__)

PRODUCTION_SPACE_KEY: Final = "gemini-embedding-2:768:f1"
PRODUCTION_BUILDER: Final = "v1"
PRODUCTION_REPRESENTATION: Final = Representation.PROFILE
MAX_LIMIT: Final = 100
EF_SEARCH_MAX: Final = 1000
# Execution order inside the transaction (independent sources; order only fixes the
# statement sequence). Lexical is last because its planner settings
# (LEXICAL_PLANNER_SETTINGS) stay in effect until the transaction ends.
SOURCE_ORDER: Final = (
    SourceName.EXACT_NAME,
    SourceName.FUZZY_NAME,
    SourceName.SEMANTIC,
    SourceName.LEXICAL,
)


class SnapshotChangedError(InvalidCursorError):
    """`strict_snapshot=True` and the index changed since the cursor's first page."""


class SimilarToNotImplementedError(GitAffinityError, NotImplementedError):
    """`similar_to` is defined for M6 but not implemented in M3."""


@dataclass(frozen=True, slots=True)
class SearchConfig:
    default_limit: int = 20
    max_page_depth: int = 500
    semantic_mode: SemanticMode = "hnsw"
    hnsw_ef_search: int = 100
    # Selective-filter routing (M3.md §5): with metadata filters that leave fewer than
    # this many eligible repositories, the HNSW modes run exact search instead (faster
    # and exact below ~400 candidates in the sel-v2 study). 0 disables it.
    exact_below_candidates: int = 400
    hnsw_max_scan_tuples: int = 20_000
    overfetch_factor: int = 4
    fallback_exact: bool = True
    lexical_mode: LexicalMode = "any"
    fuzzy_threshold: float = 0.3

    @classmethod
    def from_settings(cls, s: Settings) -> SearchConfig:
        return cls(
            default_limit=s.search_default_limit,
            max_page_depth=s.search_max_page_depth,
            semantic_mode=s.search_semantic_mode,
            hnsw_ef_search=s.search_hnsw_ef_search,
            exact_below_candidates=s.search_exact_below_candidates,
            hnsw_max_scan_tuples=s.search_hnsw_max_scan_tuples,
            overfetch_factor=s.search_overfetch_factor,
            fallback_exact=s.search_fallback_exact,
            lexical_mode=s.search_lexical_mode,
            fuzzy_threshold=s.search_fuzzy_threshold,
        )


class QueryVectorSource(Protocol):
    """Query vectors for the production space (query cache first)."""

    @property
    def space_key(self) -> str: ...

    async def lookup(self, texts: Sequence[str]) -> dict[str, list[float]]:
        """Cached vectors only; ONE database statement for any number of texts."""
        ...

    async def embed(self, texts: Sequence[str]) -> dict[str, list[float]]:
        """Embed cache misses through the budgeted M2 path (ledger + query cache)."""
        ...


class ProviderQueryVectors:
    """`QueryVectorSource` over an M2 provider and `PostgresEmbeddingStore`."""

    def __init__(
        self,
        settings: Settings,
        provider: Any,
        store: Any,
        *,
        public_engine: AsyncEngine | None = None,
    ) -> None:
        self._public_engine = public_engine
        self._settings = settings
        self._provider = provider
        self._store = store

    @property
    def space_key(self) -> str:
        return str(self._provider.space.space_key)

    async def lookup(self, texts: Sequence[str]) -> dict[str, list[float]]:
        prepared = {t: await self._provider.prepare_query(t) for t in texts}
        found: dict[str, list[float]] = await self._store.get_query_vectors(
            self.space_key, [p.input_sha256 for p in prepared.values()]
        )
        return {t: found[p.input_sha256] for t, p in prepared.items() if p.input_sha256 in found}

    async def embed(self, texts: Sequence[str]) -> dict[str, list[float]]:
        from git_affinity.eval.harness import embed_queries

        if self._public_engine is None:
            return await embed_queries(
                self._settings, self._provider, self._store, list(texts), scope="search"
            )

        from git_affinity.api.limits import allow
        from git_affinity.db.abuse import claim

        # Public searches and recommendation interests share the same cache and cap.
        # Use the provider's canonical input hash so equivalent texts cannot race.
        result: dict[str, list[float]] = {}
        for phrase in dict.fromkeys(texts):
            digest = (await self._provider.prepare_query(phrase)).input_sha256
            async with claim(self._public_engine, self.space_key + ":query", [digest]) as owned:
                if not owned:
                    # Briefly let the owner finish; otherwise use existing fallback.
                    for delay in (0.1, 0.2, 0.4):
                        await asyncio.sleep(delay)
                        result.update(await self.lookup([phrase]))
                        if phrase in result:
                            break
                    continue
                result.update(await self.lookup([phrase]))
                if phrase in result or not await allow(self._public_engine, "query", ""):
                    continue
                result.update(
                    await embed_queries(
                        self._settings, self._provider, self._store, [phrase], scope="search"
                    )
                )
        return result


@contextlib.contextmanager
def count_statements(engine: AsyncEngine) -> Iterator[list[str]]:
    """Statements executed on `engine` while the block runs (round-trip accounting)."""
    seen: list[str] = []

    def listener(
        conn: Connection, cursor: Any, statement: str, params: Any, context: Any, many: bool
    ) -> None:
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", listener)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", listener)


@dataclass(slots=True)
class _Plan:
    source: SourceName
    page: SourcePage
    request: str
    cursor: Cursor | None
    page_limit: int
    path: ServedBy | None = None


class SearchService:
    """Library entry point (no HTTP). One instance per process is the intended use."""

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        config: SearchConfig | None = None,
        query_vectors: QueryVectorSource | None = None,
        space_key: str = PRODUCTION_SPACE_KEY,
        builder_version: str = PRODUCTION_BUILDER,
        capabilities: Capabilities | None = None,
    ) -> None:
        self._engine = engine
        self.config = config or SearchConfig()
        self._vectors = query_vectors
        self.space_key = space_key
        self.builder_version = builder_version
        self.representation = PRODUCTION_REPRESENTATION.value
        self._caps = capabilities
        if query_vectors is not None and query_vectors.space_key != space_key:
            raise ValueError(
                f"query vectors are for {query_vectors.space_key!r}, search space is {space_key!r}"
            )

    @property
    def hnsw_index(self) -> str:
        return hnsw_index_name(self.space_key, PRODUCTION_REPRESENTATION, self.builder_version)

    async def capabilities(self) -> Capabilities:
        if self._caps is None:
            async with self._engine.connect() as conn:
                self._caps = await detect_capabilities(conn, self.hnsw_index)
        return self._caps

    def index_metadata(self, caps: Capabilities, as_of: str | None = None) -> IndexMetadata:
        return IndexMetadata(
            space_key=self.space_key,
            builder_version=self.builder_version,
            representation=self.representation,
            lexical_version=LEXICAL_VERSION,
            tokenmap_version=TOKENMAP_VERSION,
            tokenmap_sha256=TOKENMAP_SHA256,
            lexical_rank=LEXICAL_RANK,
            lexical_key_version=LEXICAL_KEY_VERSION,
            semantic_source_key_version=SOURCE_KEY_VERSION,
            feature_version=FEATURE_VERSION,
            vector_version=caps.vector_version,
            pg_trgm_version=caps.pg_trgm_version,
            as_of=as_of,
        )

    async def similar_to(
        self,
        repository_id: int,
        *,
        filters: SearchFilters | None = None,
        limit: int = 20,
        cursor: str | None = None,
        semantic_mode: SemanticMode = "auto",
    ) -> SearchResponse:
        """Content-based neighbours of a catalogue repository (M6 contract; design §16).

        Defined, not implemented in M3. Contract: load the repository's fresh production
        profile vector (semantic freshness predicate; status `not_indexed` when absent),
        then run the semantic statement with that vector as a bind parameter and
        `e.repository_id <> :rid`, same filters, ordering, keyset pagination and
        `SearchResponse` shape (source `similar`). Two statements: a vector taken from a
        joined row prevents the HNSW index scan. No new vectors; the canonical profile
        vector per repository is unchanged.
        """
        raise SimilarToNotImplementedError("similar_to is defined for M6, not implemented in M3")

    # -- main entry point ----------------------------------------------------------------

    async def search(
        self,
        query: str,
        *,
        sources: Sequence[SourceName] | frozenset[SourceName] = ALL_SOURCES,
        filters: SearchFilters | None = None,
        limit: int | None = None,
        semantic_mode: SemanticMode | None = None,
        ef_search: int | None = None,
        fallback_exact: bool | None = None,
        lexical_mode: LexicalMode | None = None,
        fuzzy_threshold: float | None = None,
        order_by: SourceName | None = None,
        cursors: Mapping[SourceName, str] | None = None,
        cache_only: bool = True,
        strict_snapshot: bool = False,
        exact_below_candidates: int | None = None,
        vector: list[float] | None = None,
    ) -> SearchResponse:
        """`vector`: search semantic with this vector instead of embedding `query` (used
        by recommendations: a pooled user vector or a repository's own vector). `query`
        is then only a label."""
        cfg = self.config
        limit = cfg.default_limit if limit is None else limit
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit must be an integer in 1..{MAX_LIMIT}")
        mode: SemanticMode = semantic_mode or cfg.semantic_mode
        if mode not in ("auto", "exact", "hnsw"):
            raise ValueError("semantic mode must be auto, exact or hnsw")
        ef = cfg.hnsw_ef_search if ef_search is None else ef_search
        if isinstance(ef, bool) or not 1 <= ef <= EF_SEARCH_MAX:
            raise ValueError(f"ef_search must be in 1..{EF_SEARCH_MAX}")
        fallback = cfg.fallback_exact if fallback_exact is None else fallback_exact
        lmode: LexicalMode = lexical_mode or cfg.lexical_mode
        threshold = cfg.fuzzy_threshold if fuzzy_threshold is None else fuzzy_threshold
        if not 0.1 <= threshold <= 1.0:
            raise ValueError("fuzzy threshold must be in 0.1..1.0")
        requested = frozenset(SourceName(s) for s in sources)
        if not requested:
            raise ValueError("at least one source is required")
        if not query.strip():
            # Every source would return nothing; semantic would otherwise fail inside the
            # embedding layer. Reject it here like any other invalid argument.
            raise ValueError("query must contain non-whitespace text")
        if order_by is not None and order_by not in requested:
            raise ValueError("order_by must be one of the requested sources")
        cursors = dict(cursors or {})
        if set(cursors) - requested:
            raise ValueError("cursor given for a source that was not requested")
        filters = filters or SearchFilters()
        fsql = compile_filters(filters, "r")
        has_filters = bool(fsql[0])

        lex = parse_lexical(query, lmode)
        name = parse_name(query)
        caps = await self.capabilities()
        index = self.index_metadata(caps)

        source_params: dict[SourceName, dict[str, Any]] = {
            SourceName.LEXICAL: {"lexical_mode": lmode, "normalised": lex.normalised},
            SourceName.EXACT_NAME: {"normalised": name.normalised},
            SourceName.FUZZY_NAME: {"normalised": name.normalised, "threshold": threshold},
            SourceName.SEMANTIC: {
                "query": " ".join(query.split()),
                "mode": mode,
                "ef_search": ef,
                "fallback_exact": fallback,
                "max_scan_tuples": cfg.hnsw_max_scan_tuples,
            },
        }
        plans: dict[SourceName, _Plan] = {}
        for src in SOURCE_ORDER:
            if src not in requested:
                continue
            req = request_sha256(
                {
                    "source": src.value,
                    "params": source_params[src],
                    "filters": filters.canonical(),
                    "index": index.request_part(),
                }
            )
            cur = None
            if src in cursors:
                cur = decode_cursor(
                    cursors[src], source=src, request=req, max_depth=cfg.max_page_depth
                )
            depth = cur.depth if cur else 0
            page = SourcePage(source=src, status=SourceStatus.OK, depth=depth)
            page.params = {k: v for k, v in source_params[src].items() if k != "normalised"}
            page_limit = min(limit, cfg.max_page_depth - depth)
            plans[src] = _Plan(src, page, req, cur, page_limit)
            if page_limit <= 0:
                page.status = SourceStatus.DEPTH_LIMIT

        # Gating that needs no SQL.
        for src, plan in plans.items():
            if plan.page.status is not SourceStatus.OK:
                continue
            gated = _gate(src, name, lex, caps)
            if gated is not None:
                plan.page.status = gated

        # Query vector (one statement; misses embedded only when allowed).
        info = QueryEmbeddingInfo()
        timings: dict[str, float] = {}
        t_start = time.perf_counter()
        sem = plans.get(SourceName.SEMANTIC)
        if sem is not None and sem.page.status is SourceStatus.OK:
            t0 = time.perf_counter()
            if vector is None:
                vector, info = await self._query_vector(query, cache_only=cache_only)
            else:
                info = QueryEmbeddingInfo(requested=False)
            timings["query_vector"] = _ms(t0)
            if vector is None:
                sem.page.status = SourceStatus.QUERY_NOT_CACHED
            else:
                sem.path = select_semantic_path(
                    caps,
                    mode=mode,
                    has_filters=has_filters,
                    depth_end=sem.page.depth + sem.page_limit,
                )

        settings: dict[str, str] = {"plan_cache_mode": "force_custom_plan"}
        # Planner settings that make the HNSW paths actually use the HNSW index. With
        # statistics the planner otherwise picks a sequential or bitmap scan plus a sort,
        # i.e. an exact search labelled as HNSW (M3.md §5). They are applied just before
        # the semantic statement (the name sources run earlier and need sorts and their
        # btree indexes) and lexical, which runs last, restores them.
        sem_planner: dict[str, str] = {}
        if sem is not None and sem.path in (
            ServedBy.HNSW_ITERATIVE_STRICT,
            ServedBy.HNSW_OVERFETCH,
        ):
            sem_planner = {"enable_seqscan": "off", "enable_sort": "off"}
        if sem is not None and sem.path is ServedBy.HNSW_ITERATIVE_STRICT:
            effective_ef = min(EF_SEARCH_MAX, max(ef, sem.page.depth + sem.page_limit))
            settings |= {
                "hnsw.iterative_scan": "strict_order",
                "hnsw.ef_search": str(effective_ef),
                "hnsw.max_scan_tuples": str(cfg.hnsw_max_scan_tuples),
            }
            sem.page.params |= {"effective_ef_search": effective_ef}
        elif sem is not None and sem.path is ServedBy.HNSW_OVERFETCH:
            over = min(EF_SEARCH_MAX, (sem.page.depth + sem.page_limit) * cfg.overfetch_factor)
            settings["hnsw.ef_search"] = str(max(over, ef))
            if caps.iterative_scan:
                settings["hnsw.iterative_scan"] = "off"  # over-fetch semantics on pgvector >= 0.8
            sem.page.params |= {"effective_ef_search": max(over, ef), "overfetch_limit": over}
        fuzzy = plans.get(SourceName.FUZZY_NAME)
        if fuzzy is not None and fuzzy.page.status is SourceStatus.OK:
            settings["pg_trgm.similarity_threshold"] = str(threshold)

        route_below = (
            cfg.exact_below_candidates if exact_below_candidates is None else exact_below_candidates
        )
        count_candidates = (
            sem is not None
            and sem.path in (ServedBy.HNSW_ITERATIVE_STRICT, ServedBy.HNSW_OVERFETCH)
            and has_filters
            and route_below > 0
        )

        cards: dict[int, RepositoryCard] = {}
        statements = 0
        index_changed = False
        t0 = time.perf_counter()
        async with self._engine.connect() as conn:
            async with conn.begin():
                timings["connect"] = _ms(t0)
                t0 = time.perf_counter()
                prelude = prelude_statement(
                    settings,
                    space_key=self.space_key,
                    builder_version=self.builder_version,
                    representation=self.representation,
                    search_table=caps.search_table,
                    candidates=(fsql, route_below) if count_candidates else None,
                )
                row = (await conn.execute(text(prelude.sql), prelude.params)).mappings().one()
                if count_candidates and sem is not None:
                    n = int(row["filter_candidates"])
                    sem.page.params["filter_candidates"] = n
                    sem.page.params["filter_candidates_capped"] = n >= route_below
                    if n < route_below:
                        # Too few candidates for HNSW to pay off: exact, no planner overrides.
                        sem.path = ServedBy.EXACT
                        sem_planner = {}
                        sem.page.params["routing"] = "exact_selective_filter"
                        sem.page.params.pop("effective_ef_search", None)
                        sem.page.params.pop("overfetch_limit", None)
                statements += 1
                timings["prelude"] = _ms(t0)
                t0 = time.perf_counter()
                as_of = hashlib.sha256(
                    f"{row['last_refresh'] or ''}|{row['index_state'] or ''}".encode()
                ).hexdigest()[:32]
                index = index.model_copy(update={"as_of": as_of})
                for plan in plans.values():
                    if plan.cursor is not None and plan.cursor.as_of != as_of:
                        if strict_snapshot:
                            raise SnapshotChangedError(
                                "the index changed since the first page (strict_snapshot)"
                            )
                        index_changed = True
                for src in SOURCE_ORDER:
                    if src not in plans or plans[src].page.status is not SourceStatus.OK:
                        continue
                    plan = plans[src]
                    keyset = (
                        Keyset(plan.cursor.key, plan.cursor.repository_id) if plan.cursor else None
                    )
                    started = time.perf_counter()
                    if src is SourceName.SEMANTIC:
                        assert vector is not None and plan.path is not None
                        await self._run_semantic(
                            conn, plan, vector, fsql, keyset, fallback, cards, sem_planner
                        )
                    else:
                        stmt = self._statement(src, lex, name, fsql, plan, keyset, threshold)
                        if src is SourceName.LEXICAL:
                            await _execute(conn, settings_statement(LEXICAL_PLANNER_SETTINGS))
                            plan.page.statements += 1
                        rows = await _execute(conn, stmt)
                        plan.page.statements += 1
                        self._fill(plan, rows, cards)
                    plan.page.timing_ms = round((time.perf_counter() - started) * 1000, 3)
                    statements += plan.page.statements
                    self._finish(plan, as_of)
                timings["sources"] = _ms(t0)
                t0 = time.perf_counter()
            timings["commit"] = _ms(t0)
        timings["total"] = _ms(t_start)

        pages = {src: plan.page for src, plan in plans.items()}
        ordered = None
        if order_by is not None:
            ordered = [h.repository_id for h in pages[order_by].hits]
        return SearchResponse(
            query=query,
            normalised_query=lex.normalised,
            filters=filters,
            sources=pages,
            repositories=cards,
            ordered=ordered,
            index=index,
            index_changed=index_changed,
            query_embedding=info,
            statements=statements,
            timings_ms=timings,
        )

    # -- helpers ---------------------------------------------------------------------------

    async def _query_vector(
        self, query: str, *, cache_only: bool
    ) -> tuple[list[float] | None, QueryEmbeddingInfo]:
        info = QueryEmbeddingInfo(requested=True)
        if self._vectors is None:
            info.cache_hit = False
            return None, info
        with count_statements(self._engine) as seen:
            found = await self._vectors.lookup([query])
        info.statements = len(seen)
        if query in found:
            info.cache_hit = True
            return found[query], info
        info.cache_hit = False
        if cache_only:
            return None, info
        with count_statements(self._engine) as seen:
            embedded = await self._vectors.embed([query])
        info.statements += len(seen)
        info.embedded = query in embedded
        return embedded.get(query), info

    def _statement(
        self,
        src: SourceName,
        lex: Any,
        name: Any,
        fsql: tuple[list[str], dict[str, Any]],
        plan: _Plan,
        keyset: Keyset | None,
        threshold: float,
    ) -> Statement:
        if src is SourceName.LEXICAL:
            plan.page.served_by = ServedBy.LEXICAL_GIN
            return lexical_statement(lex, fsql, limit=plan.page_limit, keyset=keyset)
        if src is SourceName.EXACT_NAME:
            plan.page.served_by = ServedBy.EXACT_NAME
            return exact_name_statement(name, fsql, limit=plan.page_limit, keyset=keyset)
        plan.page.served_by = ServedBy.FUZZY_NAME
        return fuzzy_name_statement(
            name, fsql, limit=plan.page_limit, threshold=threshold, keyset=keyset
        )

    async def _run_semantic(
        self,
        conn: AsyncConnection,
        plan: _Plan,
        vector: list[float],
        fsql: tuple[list[str], dict[str, Any]],
        keyset: Keyset | None,
        fallback: bool,
        cards: dict[int, RepositoryCard],
        planner: dict[str, str],
    ) -> None:
        path = plan.path
        assert path is not None
        sql_limit = plan.page_limit
        if path is ServedBy.HNSW_OVERFETCH:
            sql_limit = int(plan.page.params["overfetch_limit"])

        def build(exact: bool, limit: int) -> Statement:
            return semantic_statement(
                vector,
                fsql,
                space_key=self.space_key,
                builder_version=self.builder_version,
                representation=self.representation,
                limit=limit,
                exact=exact,
                keyset=keyset,
            )

        if planner:
            await _execute(conn, settings_statement(planner))
            plan.page.statements += 1
        rows = await _execute(conn, build(path is ServedBy.EXACT, max(sql_limit, plan.page_limit)))
        plan.page.statements += 1
        plan.page.served_by = path
        rows, dropped = _dedupe(rows)
        rows = rows[: plan.page_limit]
        underfilled = len(rows) < plan.page_limit and path is not ServedBy.EXACT
        if underfilled and fallback:
            if planner:
                # The exact plan needs the planner's normal choices (measured: 590 ms
                # instead of 0.1 ms on the test fixture with sorting disabled).
                await _execute(conn, reset_statement(sorted(planner)))
                plan.page.statements += 1
            rows = await _execute(conn, build(True, plan.page_limit))
            plan.page.statements += 1
            plan.page.served_by = ServedBy.EXACT_FALLBACK
            rows, dropped2 = _dedupe(rows)
            dropped += dropped2
            underfilled = False
        if dropped:
            log.warning(
                "duplicate active profiles in semantic results",
                extra={"ctx": {"dropped": dropped}},
            )
            underfilled = True
        plan.page.underfilled = underfilled
        if underfilled:
            plan.page.status = SourceStatus.UNDERFILLED
        plan.page.params |= {"path": plan.page.served_by.value if plan.page.served_by else None}
        self._fill(plan, rows, cards)

    def _fill(
        self, plan: _Plan, rows: Sequence[Mapping[str, Any]], cards: dict[int, RepositoryCard]
    ) -> None:
        src = plan.source
        if src is SourceName.LEXICAL and rows and rows[0]["q_nodes"] == 0:
            plan.page.status = SourceStatus.NO_LEXEMES
            return
        seen: set[int] = set()
        for row in rows:
            rid = row["repository_id"]
            if rid is None or rid in seen:
                continue
            seen.add(int(rid))
            distance = None
            if src is SourceName.SEMANTIC:
                distance = float(row["distance"])
                score = 1.0 - distance
            else:
                score = float(row["score"])
            reasons = _reasons(src, row, score, plan)
            hit = SourceHit(
                repository_id=int(rid),
                score=score,
                rank=plan.page.depth + len(plan.page.hits) + 1,
                match_reasons=reasons,
                distance=distance,
            )
            plan.page.hits.append(hit)
            card = cards.get(hit.repository_id)
            if card is None:
                card = _card(row)
                cards[hit.repository_id] = card
            card.scores[src] = score
            card.match_reasons.extend(reasons)

    def _finish(self, plan: _Plan, as_of: str) -> None:
        page = plan.page
        if not page.hits or page.status not in (SourceStatus.OK, SourceStatus.UNDERFILLED):
            return
        served = page.depth + len(page.hits)
        if len(page.hits) < plan.page_limit and page.status is SourceStatus.OK:
            return  # population exhausted
        if served >= self.config.max_page_depth:
            return
        last = page.hits[-1]
        key = last.distance if plan.source is SourceName.SEMANTIC else last.score
        assert key is not None
        first_as_of = plan.cursor.as_of if plan.cursor else as_of
        page.next_cursor = encode_cursor(
            Cursor(plan.source, key, last.repository_id, served, plan.request, first_as_of)
        )


def _gate(src: SourceName, name: Any, lex: Any, caps: Capabilities) -> SourceStatus | None:
    """Status for a source that must not (or need not) run SQL, else None."""
    if src is SourceName.EXACT_NAME:
        return None if name.identifier_like else SourceStatus.NOT_NAME_LIKE
    if src is SourceName.FUZZY_NAME:
        if not name.name_like:
            return SourceStatus.NOT_NAME_LIKE
        return None if caps.fuzzy_available else SourceStatus.UNAVAILABLE
    if src is SourceName.LEXICAL:
        if not caps.lexical_available:
            return SourceStatus.UNAVAILABLE
        return None if lex.gate_text.strip() else SourceStatus.NO_LEXEMES
    return None if caps.semantic_available else SourceStatus.UNAVAILABLE


async def _execute(conn: AsyncConnection, stmt: Statement) -> list[Mapping[str, Any]]:
    clause = text(stmt.sql)
    if stmt.vector_param:
        clause = clause.bindparams(bindparam("qv", type_=Vector(EMBEDDING_DIMENSIONS)))
    result = await conn.execute(clause, stmt.params)
    return [dict(row) for row in result.mappings().all()]


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


def _dedupe(rows: list[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], int]:
    seen: set[int] = set()
    out = []
    for row in rows:
        rid = int(row["repository_id"])
        if rid in seen:
            continue
        seen.add(rid)
        out.append(row)
    return out, len(rows) - len(out)


_LEXICAL_FIELDS: Final = (
    ("hit_name", "name"),
    ("hit_topics_org", "topics_org"),
    ("hit_description", "description"),
    ("hit_readme", "readme"),
)


def _reasons(
    src: SourceName, row: Mapping[str, Any], score: float, plan: _Plan
) -> list[MatchReason]:
    if src is SourceName.LEXICAL:
        out = [MatchReason(source=src, field=f) for col, f in _LEXICAL_FIELDS if row[col]]
        if row["all_terms"]:
            out.append(MatchReason(source=src, field="all_terms"))
        return out
    if src is SourceName.EXACT_NAME:
        return [MatchReason(source=src, field="full_name" if score == 1.0 else "name")]
    if src is SourceName.FUZZY_NAME:
        threshold = float(plan.page.params["threshold"])
        out = []
        for col, f in (("name_similarity", "name"), ("full_name_similarity", "full_name")):
            value = float(row[col])
            if value >= threshold:
                out.append(MatchReason(source=src, field=f, value=round(value, 6)))
        return out
    served = plan.page.served_by.value if plan.page.served_by else None
    return [MatchReason(source=src, field="profile", detail=served, value=round(score, 6))]


def _card(row: Mapping[str, Any]) -> RepositoryCard:
    quality = row["quality"]
    if isinstance(quality, str):
        quality = json.loads(quality)
    if isinstance(quality, dict):
        quality = {k: v for k, v in quality.items() if k != "repository_id"}
    return RepositoryCard(
        repository_id=int(row["repository_id"]),
        full_name=row["full_name"],
        html_url=row["html_url"],
        description=row["description"],
        primary_language=row["primary_language"],
        license_spdx_id=row["license_spdx_id"],
        stargazers_count=row["stargazers_count"],
        forks_count=row["forks_count"],
        open_issues_count=row["open_issues_count"],
        topics=list(row["topics"] or []),
        github_created_at=row["github_created_at"],
        github_pushed_at=row["github_pushed_at"],
        ingestion_source=row["ingestion_source"],
        quality=quality,
    )


def with_config(service: SearchService, **changes: Any) -> SearchService:
    """A copy of `service` sharing engine, vectors and detected capabilities."""
    clone = SearchService(
        service._engine,
        config=replace(service.config, **changes),
        query_vectors=service._vectors,
        space_key=service.space_key,
        builder_version=service.builder_version,
        capabilities=service._caps,
    )
    return clone
