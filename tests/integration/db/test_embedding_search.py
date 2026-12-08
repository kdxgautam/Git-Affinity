"""Retrieval isolation, staleness and exact vs HNSW search."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import (
    PostgresEmbeddingStore,
    _search_sql,
    hnsw_index_name,
)
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.schemas.embeddings import Representation, SubjectKind
from tests.integration.db.builders import fetch_one
from tests.integration.db.embedding_builders import (
    GEMINI,
    HASH_B,
    OPENAI,
    embedding_store_for,
    index_document,
    make_doc,
    mix,
    register_one,
    seed_external,
    seed_repositories,
    set_content_hash,
    unit,
)

pytestmark = pytest.mark.integration

SPACE = GEMINI.space_key
OTHER_SPACE = OPENAI.space_key
REJECTED = 7


@pytest.fixture
async def store(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore
) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as s:
        await seed_repositories(pg_store, [1, 2, 3, 4, REJECTED], rejected=[REJECTED])
        await s.ensure_space(GEMINI)
        await s.ensure_space(OPENAI)
        yield s


@pytest.fixture
async def emb_run(store: PostgresEmbeddingStore) -> UUID:
    return (await store.create_embedding_run(SPACE, "v1", "subset", {})).id


async def _search(store: PostgresEmbeddingStore, **kwargs: object) -> list[tuple[int, int]]:
    args: dict[str, object] = {
        "space_key": SPACE,
        "builder_version": "v1",
        "representation": Representation.PROFILE,
        "query_vector": unit(0),
        "limit": 10,
    }
    args.update(kwargs)
    hits = await store.search(**args)  # type: ignore[arg-type]
    return [(h.repository_id, h.document_id) for h in hits]


@pytest.mark.parametrize("exact", [True, False])
async def test_retrieval_is_isolated(
    store: PostgresEmbeddingStore, emb_run: UUID, pg_engine: AsyncEngine, exact: bool
) -> None:
    target = await register_one(store, make_doc(1))
    await index_document(store, emb_run, SPACE, target, unit(0))

    # Same repository, other builder / representation / space: never returned.
    ki = await register_one(store, make_doc(1, builder="v1-ki", body="hold-out"))
    await index_document(store, emb_run, SPACE, ki, unit(0))
    await store.register_documents(
        SubjectKind.CATALOG,
        2,
        "v1",
        [make_doc(2, Representation.CHUNK, 0), make_doc(2, Representation.PROFILE, body="p2")],
    )
    chunk, profile2 = await store.current_documents("v1", repository_ids=[2])
    await index_document(store, emb_run, SPACE, chunk, unit(0))
    await index_document(store, emb_run, OTHER_SPACE, profile2, unit(0))
    # Rejected repository and an inactive entry.
    rejected = await register_one(store, make_doc(REJECTED))
    await index_document(store, emb_run, SPACE, rejected, unit(0))
    inactive = await register_one(store, make_doc(3))
    await index_document(store, emb_run, SPACE, inactive, unit(0))
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE embedding_index_entries SET is_active = false WHERE document_id = :d"),
            {"d": inactive.id},
        )
    # External subject indexed in the same space/builder/representation.
    await seed_external(pg_engine, 900)
    (ext,) = await store.register_documents(
        SubjectKind.EXTERNAL, 900, "v1", [make_doc(900, kind=SubjectKind.EXTERNAL)]
    )
    await index_document(store, emb_run, SPACE, ext, unit(0))

    assert await _search(store, exact=exact) == [(1, target.id)]
    assert await _search(store, exact=exact, builder_version="v1-ki") == [(1, ki.id)]
    assert await _search(store, exact=exact, representation=Representation.CHUNK) == [(2, chunk.id)]
    assert await _search(store, exact=exact, space_key=OTHER_SPACE) == [(2, profile2.id)]
    assert await _search(store, exact=exact, space_key="unknown:768:f1") == []


async def test_scores_order_and_repository_filter(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    weights = {1: 0.9, 2: 0.5, 3: 0.2, 4: 0.0}
    docs = {}
    for repo, w in weights.items():
        docs[repo] = await register_one(store, make_doc(repo))
        await index_document(store, emb_run, SPACE, docs[repo], mix({0: w, 1: 1 - w}))
    hits = await store.search(SPACE, "v1", Representation.PROFILE, unit(0), limit=3)
    assert [h.repository_id for h in hits] == [1, 2, 3]
    for hit in hits:
        w = weights[hit.repository_id]
        assert hit.score == pytest.approx(w / math.hypot(w, 1 - w), abs=1e-5)
        assert hit.document_id == docs[hit.repository_id].id
        assert hit.representation is Representation.PROFILE and hit.chunk_index == 0
    filtered = await store.search(
        SPACE, "v1", Representation.PROFILE, unit(0), limit=10, repository_ids=[4, 2]
    )
    assert [h.repository_id for h in filtered] == [2, 4]
    assert filtered[1].score == pytest.approx(0.0, abs=1e-6)
    assert (
        await store.search(SPACE, "v1", Representation.PROFILE, unit(0), limit=5, repository_ids=[])
        == []
    )
    hnsw = await store.search(
        SPACE, "v1", Representation.PROFILE, unit(0), limit=3, exact=False, ef_search=40
    )
    assert [h.repository_id for h in hnsw] == [1, 2, 3]


async def test_search_validates_arguments(store: PostgresEmbeddingStore) -> None:
    with pytest.raises(ValueError, match="768"):
        await store.search(SPACE, "v1", Representation.PROFILE, [1.0], limit=5)
    with pytest.raises(ValueError, match="limit"):
        await store.search(SPACE, "v1", Representation.PROFILE, unit(0), limit=0)
    with pytest.raises(ValueError, match="ef_search"):
        await store.search(
            SPACE, "v1", Representation.PROFILE, unit(0), limit=5, exact=False, ef_search=0
        )


async def test_reregistration_deactivates_stale_entries(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    old = await register_one(store, make_doc(1, body="old readme"))
    await index_document(store, emb_run, SPACE, old, unit(0))
    assert await _search(store) == [(1, old.id)]

    new = await register_one(store, make_doc(1, body="new readme"))
    assert await _search(store) == []
    entry = await fetch_one(
        store.engine,
        "SELECT is_active, deactivated_at FROM embedding_index_entries WHERE document_id = :d",
        d=old.id,
    )
    assert entry["is_active"] is False and entry["deactivated_at"] is not None
    assert [d.id for d in await store.unindexed_documents(SPACE, "v1", repository_ids=None)] == [
        new.id
    ]
    await index_document(store, emb_run, SPACE, new, unit(0))
    assert await _search(store) == [(1, new.id)]


async def test_changed_content_hash_hides_entries_before_reregistration(
    store: PostgresEmbeddingStore, emb_run: UUID, pg_engine: AsyncEngine
) -> None:
    doc = await register_one(store, make_doc(1))
    await index_document(store, emb_run, SPACE, doc, unit(0))
    await set_content_hash(pg_engine, 1, HASH_B)
    assert await _search(store) == []
    assert await _search(store, exact=False) == []
    fresh = await register_one(store, make_doc(1, source_hash=HASH_B))
    await index_document(store, emb_run, SPACE, fresh, unit(0))
    assert await _search(store) == [(1, fresh.id)]


async def test_partial_hnsw_index_is_usable_for_the_search_query(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    doc = await register_one(store, make_doc(1))
    await index_document(store, emb_run, SPACE, doc, unit(0))
    sql = _search_sql(filter_ids=False, exact=False)
    stmt = text(f"EXPLAIN {sql}").bindparams(bindparam("query"))
    params = {
        "query": "[" + ",".join(str(v) for v in unit(0)) + "]",
        "space_key": SPACE,
        "builder_version": "v1",
        "representation": "profile",
        "limit": 5,
    }
    async with store.engine.begin() as conn:
        # Statistics make the planner prefer an exact scan + sort unless both are off;
        # ANALYZE makes this deterministic (autovacuum otherwise decides).
        await conn.execute(text("ANALYZE embedding_index_entries"))
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        await conn.execute(text("SET LOCAL enable_sort = off"))
        await conn.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
        plan = "\n".join((await conn.execute(stmt, params)).scalars())
    assert hnsw_index_name(SPACE, Representation.PROFILE, "v1") in plan


async def test_query_cache_round_trip(store: PostgresEmbeddingStore) -> None:
    sha = "c" * 64
    assert await store.get_query_vector(SPACE, sha) is None
    vector = mix({0: 0.6, 1: 0.8})
    await store.put_query_vector(SPACE, sha, "rust web framework", vector, 4)
    await store.put_query_vector(SPACE, sha, "rust web framework", unit(9), 4)  # kept first
    stored = await store.get_query_vector(SPACE, sha)
    assert stored is not None and len(stored) == 768
    assert stored == pytest.approx(vector, abs=1e-6)
    assert await store.get_query_vector(OTHER_SPACE, sha) is None


async def test_python_and_sql_source_keys_match(
    store: PostgresEmbeddingStore, pg_engine: AsyncEngine
) -> None:
    from git_affinity.documents.source_key import source_key, source_key_sql

    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE repositories SET primary_language = NULL, license_spdx_id = NULL, "
                "content_hash = NULL WHERE github_id = 2"
            )
        )
        rows = (
            await conn.execute(
                text(
                    "SELECT github_id, content_hash, full_name, organization_login, "
                    "primary_language, "
                    f"license_spdx_id, {source_key_sql('r')} FROM repositories r ORDER BY 1"
                )
            )
        ).all()
    assert rows
    for _, ch, full, org, lang, lic, sql_key in rows:
        assert sql_key == source_key(ch, full, org, lang, lic)


@pytest.mark.parametrize(
    "column,value",
    [
        ("full_name", "acme/renamed"),
        ("organization_login", "acme-moved"),
        ("primary_language", "Rust"),
        ("license_spdx_id", "Apache-2.0"),
    ],
)
async def test_profile_metadata_change_hides_document(
    store: PostgresEmbeddingStore,
    emb_run: UUID,
    pg_engine: AsyncEngine,
    column: str,
    value: str,
) -> None:
    stored = await register_one(store, make_doc(1))
    await index_document(store, emb_run, SPACE, stored, unit(0))
    assert [r for r, _ in await _search(store)] == [1]
    assert await store.unindexed_documents(SPACE, "v1", repository_ids=[1]) == []
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(f"UPDATE repositories SET {column} = :v WHERE github_id = 1"),
            {"v": value},
        )
    # Content hash unchanged, but the profile renders this field: stale, hidden.
    assert await _search(store) == []
    assert await store.unindexed_documents(SPACE, "v1", repository_ids=[1]) == []
