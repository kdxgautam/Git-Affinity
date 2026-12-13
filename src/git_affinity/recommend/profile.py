"""Public GitHub activity -> repository vectors (M6).

`Activity` is the interface between "who the user is" and the recommendation engine:
it is built here from a public username (no login). A later GitHub OAuth flow only
needs to produce the same `Activity` (from the authenticated user's token) and can
reuse everything else.

- Starred (newest first, with `starred_at`) and owned repositories (no forks), with
  bounded pagination. Rate limits or GitHub failures mid-way give a partial profile
  (`complete=False`, with a note), never an error, once at least one page arrived.
- Activity is cached per login (`github_user_profiles`, default 24 h).
- Vectors: catalogue repositories reuse their active profile vector. Repositories
  outside the catalogue get a profile document built exactly like catalogue profiles
  (same builder, README included) and embedded through the existing cache, spend
  ledger and index (`subject_kind = external`; never searchable). At most
  `max_new_external` new embeddings per profile, newest activity first.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.errors import (
    GitHubError,
    NotFoundError,
    RateLimitExhaustedError,
)

Relation = Literal["starred", "owned"]
SPACE_KEY: Final = "gemini-embedding-2:768:f1"
BUILDER: Final = "v1"
MAX_STAR_PAGES: Final = 3  # 300 most recent stars
MAX_OWNED_PAGES: Final = 1  # 100 most recently pushed owned repositories
PROFILE_TTL: Final = timedelta(hours=24)


class UserNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class RepoRef:
    github_id: int
    full_name: str
    relation: Relation
    at: str | None  # starred_at (stars) or pushed_at (owned), ISO 8601
    description: str | None = None
    topics: tuple[str, ...] = ()
    language: str | None = None
    license: str | None = None
    owner_login: str = ""
    owner_type: str | None = None
    stars: int | None = None

    @property
    def when(self) -> datetime | None:
        return datetime.fromisoformat(self.at) if self.at else None


@dataclass
class Activity:
    login: str | None
    items: list[RepoRef]
    complete: bool = True
    notes: list[str] = field(default_factory=list)
    fetched_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    cached: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "login": self.login,
            "items": [asdict(i) | {"topics": list(i.topics)} for i in self.items],
            "complete": self.complete,
            "notes": self.notes,
            "fetched_at": self.fetched_at,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Activity:
        items = [RepoRef(**(i | {"topics": tuple(i["topics"])})) for i in d["items"]]
        return cls(d["login"], items, d["complete"], list(d["notes"]), d["fetched_at"], True)


def _ref(repo: Any, relation: Relation, at: datetime | None) -> RepoRef:
    return RepoRef(
        github_id=int(repo.id),
        full_name=repo.full_name,
        relation=relation,
        at=at.isoformat() if at else None,
        description=repo.description,
        topics=tuple(repo.topics or ()),
        language=repo.language,
        license=repo.license.spdx_id if getattr(repo, "license", None) else None,
        owner_login=repo.owner.login,
        owner_type=repo.owner.type,
        stars=repo.stargazers_count,
    )


async def fetch_activity(
    gh: Any,
    login: str,
    *,
    max_star_pages: int = MAX_STAR_PAGES,
    max_owned_pages: int = MAX_OWNED_PAGES,
) -> Activity:
    items: list[RepoRef] = []
    notes: list[str] = []
    complete = True
    seen: set[int] = set()

    async def pages(kind: str, n: int, sink: list[RepoRef]) -> None:
        nonlocal complete
        for page in range(1, n + 1):
            try:
                if kind == "starred":
                    rows, more = await gh.list_user_starred(login, page=page)
                    batch = [_ref(r, "starred", at) for at, r in rows]
                else:
                    repos, more = await gh.list_user_repositories(login, page=page)
                    batch = [_ref(r, "owned", r.pushed_at) for r in repos if not r.fork]
            except NotFoundError:
                raise
            except (GitHubError, RateLimitExhaustedError) as exc:
                complete = False
                notes.append(f"{kind} repositories partly fetched: GitHub {type(exc).__name__}")
                return
            sink.extend(batch)
            if not more:
                return
        complete = False
        notes.append(f"only the {n * 100} most recent {kind} repositories are used")

    try:
        # Owned and starred pages are fetched concurrently; owned entries take
        # precedence when a user starred their own repository.
        owned, starred = await asyncio.gather(
            _collect(pages, "owned", max_owned_pages), _collect(pages, "starred", max_star_pages)
        )
    except NotFoundError:
        raise UserNotFoundError(login) from None
    for ref in [*owned, *starred]:
        if ref.github_id not in seen:
            seen.add(ref.github_id)
            items.append(ref)
    return Activity(login, items, complete, notes)


async def _collect(pages: Any, kind: str, n: int) -> list[RepoRef]:
    sink: list[RepoRef] = []
    await pages(kind, n, sink)
    return sink


# --- cache -----------------------------------------------------------------------------


async def load_cached(
    engine: AsyncEngine, login: str, ttl: timedelta = PROFILE_TTL
) -> Activity | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT fetched_at, payload FROM github_user_profiles WHERE login = :l"),
                {"l": login.lower()},
            )
        ).first()
    if row is None:
        return None
    # Incomplete (rate-limited) profiles are refreshed sooner.
    limit = ttl if row[1].get("complete", True) else min(ttl, timedelta(hours=1))
    if datetime.now(UTC) - row[0] > limit:
        return None
    return Activity.from_json(dict(row[1]))


async def save_cached(engine: AsyncEngine, activity: Activity) -> None:
    assert activity.login is not None
    from git_affinity.db.sessions import guard_write

    async with engine.begin() as conn:
        await guard_write(conn)
        await conn.execute(
            text(
                "INSERT INTO github_user_profiles (login, fetched_at, complete, payload) "
                "VALUES (:l, now(), :c, CAST(:p AS jsonb)) ON CONFLICT (login) DO UPDATE SET "
                "fetched_at = now(), complete = EXCLUDED.complete, payload = EXCLUDED.payload"
            ),
            {
                "l": activity.login.lower(),
                "c": activity.complete,
                "p": json.dumps(activity.to_json()),
            },
        )


# --- vectors ---------------------------------------------------------------------------


async def catalog_vectors(engine: AsyncEngine, ids: list[int]) -> dict[int, list[float]]:
    """Active production profile vectors of eligible catalogue repositories."""
    from git_affinity.documents.source_key import source_key_sql

    if not ids:
        return {}
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT e.repository_id, e.embedding::text FROM embedding_index_entries e "  # noqa: S608
                    "JOIN repositories r ON r.github_id = e.repository_id "
                    "JOIN embedding_documents d ON d.id=e.document_id "
                    f"WHERE d.is_current AND d.source_content_hash={source_key_sql('r')} "
                    "AND e.space_key = :s AND e.builder_version = :b "
                    "AND e.representation = 'profile' AND e.is_active "
                    "AND r.eligibility_status = 'eligible' "
                    "AND e.repository_id = ANY(CAST(:ids AS bigint[]))"
                ),
                {"s": SPACE_KEY, "b": BUILDER, "ids": ids},
            )
        ).all()
    return {int(r[0]): json.loads(r[1]) for r in rows}


async def external_vectors(engine: AsyncEngine, ids: list[int]) -> dict[int, list[float]]:
    if not ids:
        return {}
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT e.external_repository_id, e.embedding::text "
                    "FROM embedding_index_entries e WHERE e.space_key = :s "
                    "AND e.builder_version = :b AND e.representation = 'profile' "
                    "AND e.is_active AND e.subject_kind = 'external' "
                    "AND e.external_repository_id = ANY(CAST(:ids AS bigint[]))"
                ),
                {"s": SPACE_KEY, "b": BUILDER, "ids": ids},
            )
        ).all()
    return {int(r[0]): json.loads(r[1]) for r in rows}


@dataclass
class ExternalStats:
    embedded: int = 0
    reused: int = 0
    skipped: int = 0
    cost_usd: float = 0.0
    notes: list[str] = field(default_factory=list)


async def embed_external(
    settings: Any,
    provider: Any,
    store: Any,
    gh: Any,
    engine: AsyncEngine,
    refs: list[RepoRef],
    *,
    max_new: int,
    run_limit_usd: float,
    daily_cap_usd: float | None = None,
    allow: Any = None,
) -> tuple[dict[int, list[float]], ExternalStats]:
    """Vectors for repositories outside the catalogue: cached ones are reused; up to
    `max_new` are embedded (README fetched; ledger-accounted within `run_limit_usd`).
    `allow()` (optional) is asked before each new embedding (public daily caps)."""
    from git_affinity.discovery.normalize import (
        compute_content_hash,
        normalize_description,
        normalize_topics,
    )
    from git_affinity.discovery.readme import process_readme
    from git_affinity.documents.builder import RepositoryContent, build_documents
    from git_affinity.schemas.embeddings import Representation, SubjectKind

    stats = ExternalStats()
    found = await external_vectors(engine, [r.github_id for r in refs])
    stats.reused = len(found)
    todo = [r for r in refs if r.github_id not in found]
    if not todo:
        return found, stats
    if max_new <= 0:
        stats.skipped = len(todo)
        return found, stats
    selected, stats.skipped = todo[:max_new], max(0, len(todo) - max_new)
    allowed = []
    for ref in selected:
        if allow is not None and not allow():
            stats.skipped += 1
            if "daily limit for new repository embeddings reached" not in stats.notes:
                stats.notes.append("daily limit for new repository embeddings reached")
            continue
        allowed.append(ref)
    gate = asyncio.Semaphore(8)

    async def build(ref: RepoRef) -> tuple[RepoRef, Any]:
        owner, name = ref.full_name.split("/", 1)
        readme_text = None
        async with gate:
            with contextlib.suppress(GitHubError, RateLimitExhaustedError):  # metadata only
                readme_text = process_readme(
                    await gh.get_readme(owner, name),
                    max_retained_chars=settings.readme_max_retained_chars,
                ).text
            desc = normalize_description(ref.description)
            topics = normalize_topics(ref.topics)
            content = RepositoryContent(
                github_id=ref.github_id,
                full_name=ref.full_name,
                organization_login=ref.owner_login or owner,
                description=desc,
                topics=topics,
                primary_language=ref.language,
                license_spdx_id=ref.license,
                readme_text=readme_text,
                content_hash=compute_content_hash(desc, topics, readme_text),
            )
            profile = next(
                d
                for d in build_documents(content, subject_kind=SubjectKind.EXTERNAL)
                if d.representation is Representation.PROFILE
            )
            await _upsert_external(engine, ref, content, readme_text)
            stored = await store.register_documents(
                SubjectKind.EXTERNAL, ref.github_id, BUILDER, [profile]
            )
        return ref, stored[0]

    from git_affinity.db.abuse import claim

    # The same external repository can appear in many users' queues or a
    # simultaneous public "similar" request. Recheck after acquiring the lease.
    pending = {str(r.github_id): r for r in allowed}
    async with claim(engine, "external", list(pending)) as owned:
        fresh = await external_vectors(engine, [r.github_id for r in allowed])
        found.update(fresh)
        stats.reused += len(fresh)
        selected = [r for key, r in pending.items() if key in owned and r.github_id not in fresh]
        stats.skipped += len(pending) - len(fresh) - len(selected)
        if not selected:
            return found, stats
        docs: list[tuple[RepoRef, Any]] = list(await asyncio.gather(*(build(r) for r in selected)))
        vectors, cost = await _embed_documents(
            settings, provider, store, docs, run_limit_usd, daily_cap_usd
        )
    stats.embedded, stats.cost_usd = len(vectors), cost
    if len(vectors) < len(docs):
        stats.notes.append("some repositories could not be embedded (budget)")
        stats.skipped += len(docs) - len(vectors)
    found.update(vectors)
    return found, stats


async def _upsert_external(
    engine: AsyncEngine, ref: RepoRef, content: Any, readme_text: str | None
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO external_repositories (github_id, full_name, owner_login, "
                "owner_type, description, topics, primary_language, license_spdx_id, "
                "readme_text, content_hash, source, last_verified_at) VALUES (:id, :fn, :ol, "
                ":ot, :d, :t, :l, :lic, :rt, :ch, 'user_profile', now()) "
                "ON CONFLICT (github_id) DO UPDATE SET full_name = EXCLUDED.full_name, "
                "owner_login = EXCLUDED.owner_login, owner_type = EXCLUDED.owner_type, "
                "description = EXCLUDED.description, topics = EXCLUDED.topics, "
                "primary_language = EXCLUDED.primary_language, "
                "license_spdx_id = EXCLUDED.license_spdx_id, readme_text = EXCLUDED.readme_text, "
                "content_hash = EXCLUDED.content_hash, last_verified_at = now()"
            ),
            {
                "id": ref.github_id,
                "fn": ref.full_name,
                "ol": ref.owner_login,
                "ot": ref.owner_type,
                "d": content.description,
                "t": list(content.topics),
                "l": ref.language,
                "lic": ref.license,
                "rt": readme_text,
                "ch": content.content_hash,
            },
        )


async def _embed_documents(
    settings: Any,
    provider: Any,
    store: Any,
    docs: list[tuple[RepoRef, Any]],
    run_limit_usd: float,
    daily_cap_usd: float | None,
) -> tuple[dict[int, list[float]], float]:
    """Embed stored external profile documents (cache first), ledger-accounted, and
    activate their index entries. Mirrors the query embedding path (`embed_queries`)."""
    from git_affinity.embeddings.pipeline import ESTIMATE_MARGIN, cost_usd, git_commit
    from git_affinity.embeddings.retry import call_with_retries
    from git_affinity.errors import EmbeddingProviderError, SpendLimitExceededError
    from git_affinity.schemas.embedding_protocols import CacheEntry
    from git_affinity.schemas.embeddings import (
        EmbeddingRunCounters,
        EmbeddingRunStatus,
        EmbeddingVector,
        LedgerStatus,
    )

    space = provider.space
    await store.ensure_space(space)
    gate = asyncio.Semaphore(8)

    async def prep(doc: Any) -> Any:
        async with gate:
            return await provider.prepare_document(doc.doc.title, doc.doc.text)

    prepared = list(await asyncio.gather(*(prep(s) for _, s in docs)))
    cached = await store.get_cached(space.space_key, [p.input_sha256 for p in prepared])
    run = await store.create_embedding_run(
        space.space_key,
        BUILDER,
        "recommend-external",
        {"git_commit": git_commit(), "documents": len(docs)},
    )
    counters = EmbeddingRunCounters(inputs_unique=len(docs))
    entries: list[Any] = []
    out: dict[int, list[float]] = {}
    total = 0.0
    misses = [(i, p) for i, p in enumerate(prepared) if p.input_sha256 not in cached]
    for i, p in enumerate(prepared):
        if p.input_sha256 in cached:
            out[docs[i][0].github_id] = cached[p.input_sha256].vector.values
    size = provider.max_batch_size
    status = EmbeddingRunStatus.COMPLETED
    for start in range(0, len(misses), size):
        batch = misses[start : start + size]
        inputs = [p for _, p in batch]
        estimate = cost_usd(sum(x.estimated_tokens for x in inputs), space.price_per_mtok_usd)
        holder: dict[str, int] = {}

        async def attempt(
            inputs: list[Any] = inputs,
            est: float = estimate * ESTIMATE_MARGIN,
            holder: dict[str, int] = holder,
        ) -> Any:
            lid = await store.reserve_spend(
                run.id,
                space.space_key,
                est,
                run_limit_usd=run_limit_usd,
                total_limit_usd=settings.embed_max_cost_usd_total,
                daily_scope_limit_usd=daily_cap_usd,
            )
            holder["ledger"] = lid
            try:
                return await provider.embed(inputs)
            except EmbeddingProviderError as exc:
                await store.settle_spend(
                    lid, LedgerStatus.UNKNOWN if exc.billable_unknown else LedgerStatus.RELEASED
                )
                raise

        try:
            result = await call_with_retries(
                attempt,
                max_retries=settings.embed_max_retries,
                base=settings.embed_backoff_base_seconds,
                cap=settings.embed_backoff_max_seconds,
                rng=random.Random(0),
            )
        except (SpendLimitExceededError, EmbeddingProviderError):
            status = EmbeddingRunStatus.PARTIAL
            break
        response = result.value
        tokens = response.total_tokens or sum(x.estimated_tokens for x in inputs)
        actual = cost_usd(tokens, space.price_per_mtok_usd)
        await store.settle_spend(
            holder["ledger"], LedgerStatus.COMMITTED, actual_usd=actual, tokens=tokens
        )
        total += actual
        counters.requests += 1
        counters.embedded += len(batch)
        counters.input_tokens += tokens
        counters.cost_usd += actual
        for (i, p), vec in zip(batch, response.vectors, strict=True):
            entries.append(
                CacheEntry(
                    input_sha256=p.input_sha256,
                    vector=EmbeddingVector(
                        values=vec.values,
                        input_tokens=None,
                        tokens_estimated=True,
                        provider_truncated=vec.provider_truncated,
                    ),
                    original_tokens=p.original_tokens,
                    truncated=p.truncated,
                    model_version=response.model_version,
                )
            )
            out[docs[i][0].github_id] = vec.values
    index = [
        (docs[i][1].id, p.input_sha256)
        for i, p in enumerate(prepared)
        if docs[i][0].github_id in out
    ]
    await store.store_vectors_and_index(run.id, space.space_key, cache_entries=entries, index=index)
    await store.update_embedding_run(run.id, status=status, counters=counters, completed=True)
    return out, total
