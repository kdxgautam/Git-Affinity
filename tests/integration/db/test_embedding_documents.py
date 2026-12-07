"""Document registration (staleness), cache vs membership, and index activation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.schemas.embeddings import (
    Representation,
    SourceDocument,
    SubjectKind,
    sha256_text,
)
from tests.integration.db.builders import count_rows, fetch_all, fetch_one
from tests.integration.db.embedding_builders import (
    GEMINI,
    HASH_B,
    cache_entry,
    embedding_store_for,
    index_document,
    make_doc,
    register_one,
    seed_external,
    seed_repositories,
    set_content_hash,
    unit,
)

pytestmark = pytest.mark.integration

SPACE = GEMINI.space_key


@pytest.fixture
async def store(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore
) -> AsyncIterator[PostgresEmbeddingStore]:
    async with embedding_store_for(pg_engine) as s:
        await seed_repositories(pg_store, [1, 2, 3])
        await s.ensure_space(GEMINI)
        yield s


@pytest.fixture
async def emb_run(store: PostgresEmbeddingStore) -> UUID:
    return (await store.create_embedding_run(SPACE, "v1", "subset", {})).id


def _docs(repo: int, *, chunk1: str = "chunk one") -> list[SourceDocument]:
    return [
        make_doc(repo, Representation.PROFILE, 0, body="profile text"),
        make_doc(repo, Representation.CHUNK, 0, body="chunk zero"),
        make_doc(repo, Representation.CHUNK, 1, body=chunk1),
    ]


async def test_register_returns_current_set_and_keeps_unchanged_documents(
    store: PostgresEmbeddingStore,
) -> None:
    first = await store.register_documents(SubjectKind.CATALOG, 1, "v1", _docs(1))
    assert [(d.doc.representation, d.doc.chunk_index) for d in first] == [
        (Representation.CHUNK, 0),
        (Representation.CHUNK, 1),
        (Representation.PROFILE, 0),
    ]
    assert first[0].doc == _docs(1)[1]

    again = await store.register_documents(SubjectKind.CATALOG, 1, "v1", _docs(1))
    assert [d.id for d in again] == [d.id for d in first]

    changed = await store.register_documents(
        SubjectKind.CATALOG, 1, "v1", _docs(1, chunk1="chunk one, edited")
    )
    ids = {(d.doc.representation, d.doc.chunk_index): d.id for d in changed}
    old = {(d.doc.representation, d.doc.chunk_index): d.id for d in first}
    assert ids[(Representation.PROFILE, 0)] == old[(Representation.PROFILE, 0)]
    assert ids[(Representation.CHUNK, 0)] == old[(Representation.CHUNK, 0)]
    assert ids[(Representation.CHUNK, 1)] != old[(Representation.CHUNK, 1)]

    # A key that disappears is superseded too.
    shrunk = await store.register_documents(SubjectKind.CATALOG, 1, "v1", _docs(1)[:1])
    assert [d.doc.representation for d in shrunk] == [Representation.PROFILE]
    rows = await fetch_all(
        store.engine,
        "SELECT is_current, superseded_at IS NOT NULL AS superseded FROM embedding_documents",
    )
    assert sum(r["is_current"] for r in rows) == 1
    assert all(r["superseded"] for r in rows if not r["is_current"])
    assert len(rows) == 4


async def test_register_rejects_documents_for_another_subject(
    store: PostgresEmbeddingStore,
) -> None:
    with pytest.raises(ValueError, match="subject"):
        await store.register_documents(SubjectKind.CATALOG, 1, "v1", [make_doc(2)])
    with pytest.raises(ValueError, match="duplicate"):
        await store.register_documents(SubjectKind.CATALOG, 1, "v1", [make_doc(1), make_doc(1)])


async def test_builders_are_independent(store: PostgresEmbeddingStore) -> None:
    v1 = await register_one(store, make_doc(1, builder="v1"))
    ki = await register_one(store, make_doc(1, builder="v1-ki", body="hold-out text"))
    assert v1.id != ki.id
    assert [d.id for d in await store.current_documents("v1")] == [v1.id]
    assert [d.id for d in await store.current_documents("v1-ki")] == [ki.id]


async def test_changed_source_hash_supersedes_even_with_identical_text(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    old = await register_one(store, make_doc(1))
    assert await index_document(store, emb_run, SPACE, old, unit(0)) == 1
    new = await register_one(store, make_doc(1, source_hash=HASH_B))
    assert new.id != old.id
    entry = await fetch_one(
        store.engine,
        "SELECT is_active, deactivated_at FROM embedding_index_entries WHERE document_id = :d",
        d=old.id,
    )
    assert entry["is_active"] is False and entry["deactivated_at"] is not None


async def test_cache_is_shared_but_membership_is_per_document(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    d1 = await register_one(store, make_doc(1))
    d2 = await register_one(store, make_doc(2))
    shared = sha256_text("title: same | text: identical readme")
    activated = await store.store_vectors_and_index(
        emb_run,
        SPACE,
        cache_entries=[cache_entry(shared, unit(5))],
        index=[(d1.id, shared), (d2.id, shared)],
    )
    assert activated == 2
    assert await count_rows(store.engine, "embedding_cache") == 1
    entries = await fetch_all(
        store.engine,
        "SELECT document_id, input_sha256, is_active, run_id FROM embedding_index_entries "
        "ORDER BY document_id",
    )
    assert [(e["document_id"], e["input_sha256"], e["is_active"]) for e in entries] == [
        (d1.id, shared, True),
        (d2.id, shared, True),
    ]
    assert {e["run_id"] for e in entries} == {emb_run}


async def test_cache_key_is_the_exact_input_hash_within_a_space(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    doc = await register_one(store, make_doc(1))
    sha = sha256_text("title: acme/a | text: readme")
    other_input = sha256_text("title: acme/b | text: readme")
    await store.store_vectors_and_index(
        emb_run, SPACE, cache_entries=[cache_entry(sha, unit(3), tokens=7)], index=[(doc.id, sha)]
    )
    hit = await store.get_cached(SPACE, [sha, other_input])
    assert set(hit) == {sha}
    assert hit[sha].vector.values == unit(3)
    assert hit[sha].vector.input_tokens == 7
    assert hit[sha].original_tokens == 7
    assert hit[sha].model_version == "test-model-1"
    await store.ensure_space(GEMINI.model_copy(update={"format_version": "f2"}))
    assert await store.get_cached("gemini-embedding-2:768:f2", [sha]) == {}
    assert await store.get_cached(SPACE, []) == {}

    # An existing cache row is never overwritten.
    await store.store_vectors_and_index(
        emb_run, SPACE, cache_entries=[cache_entry(sha, unit(4))], index=[]
    )
    assert (await store.get_cached(SPACE, [sha]))[sha].vector.values == unit(3)


async def test_store_skips_documents_that_are_no_longer_current(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    old = await register_one(store, make_doc(1, body="old"))
    new = await register_one(store, make_doc(1, body="new"))
    sha_old, sha_new = sha256_text("old"), sha256_text("new")
    activated = await store.store_vectors_and_index(
        emb_run,
        SPACE,
        cache_entries=[cache_entry(sha_old, unit(1)), cache_entry(sha_new, unit(2))],
        index=[(old.id, sha_old), (new.id, sha_new)],
    )
    assert activated == 1
    entries = await fetch_all(store.engine, "SELECT document_id FROM embedding_index_entries")
    assert [e["document_id"] for e in entries] == [new.id]
    assert await count_rows(store.engine, "embedding_cache") == 2  # the vector is still cached


async def test_missing_cache_row_rolls_back_the_whole_call(
    store: PostgresEmbeddingStore, emb_run: UUID
) -> None:
    doc = await register_one(store, make_doc(1))
    with pytest.raises(ValueError, match="no cached vector"):
        await store.store_vectors_and_index(
            emb_run,
            SPACE,
            cache_entries=[cache_entry(sha256_text("x"), unit(1))],
            index=[(doc.id, sha256_text("not cached"))],
        )
    assert await count_rows(store.engine, "embedding_cache") == 0
    with pytest.raises(ValueError, match="768"):
        await store.store_vectors_and_index(
            emb_run, SPACE, cache_entries=[cache_entry("0" * 64, [1.0, 0.0])], index=[]
        )


async def test_unindexed_documents(
    store: PostgresEmbeddingStore, emb_run: UUID, pg_engine: AsyncEngine
) -> None:
    d1 = await register_one(store, make_doc(1))
    d2 = await register_one(store, make_doc(2))
    d3 = await register_one(store, make_doc(3))
    await index_document(store, emb_run, SPACE, d1, unit(0))
    pending = await store.unindexed_documents(SPACE, "v1", repository_ids=None)
    assert [d.id for d in pending] == [d2.id, d3.id]
    assert [d.id for d in await store.unindexed_documents(SPACE, "v1", repository_ids=[3])] == [
        d3.id
    ]
    assert await store.unindexed_documents(SPACE, "v1-ki", repository_ids=None) == []
    # Another space has its own membership.
    await store.ensure_space(GEMINI.model_copy(update={"format_version": "f2"}))
    other = await store.unindexed_documents("gemini-embedding-2:768:f2", "v1", repository_ids=None)
    assert [d.id for d in other] == [d1.id, d2.id, d3.id]
    # A document that is stale against the repository is not worth embedding.
    await set_content_hash(pg_engine, 2, HASH_B)
    pending = await store.unindexed_documents(SPACE, "v1", repository_ids=None)
    assert [d.id for d in pending] == [d3.id]


async def test_external_subjects_can_be_registered_and_indexed(
    store: PostgresEmbeddingStore, emb_run: UUID, pg_engine: AsyncEngine
) -> None:
    await seed_external(pg_engine, 900)
    (ext,) = await store.register_documents(
        SubjectKind.EXTERNAL, 900, "v1", [make_doc(900, kind=SubjectKind.EXTERNAL)]
    )
    assert ext.doc.subject_kind is SubjectKind.EXTERNAL and ext.doc.subject_id == 900
    assert await index_document(store, emb_run, SPACE, ext, unit(0)) == 1
    entry = await fetch_one(
        pg_engine,
        "SELECT subject_kind, repository_id, external_repository_id FROM embedding_index_entries",
    )
    assert entry == {
        "subject_kind": "external",
        "repository_id": None,
        "external_repository_id": 900,
    }
    assert await store.current_documents("v1") == []
    assert await store.unindexed_documents(SPACE, "v1", repository_ids=None) == []


async def test_current_documents_filters(store: PostgresEmbeddingStore) -> None:
    await store.register_documents(SubjectKind.CATALOG, 1, "v1", _docs(1))
    await store.register_documents(SubjectKind.CATALOG, 2, "v1", _docs(2))
    every = await store.current_documents("v1")
    assert len(every) == 6
    assert [d.doc.subject_id for d in every] == [1, 1, 1, 2, 2, 2]
    only = await store.current_documents(
        "v1", repository_ids=[2], representations=[Representation.PROFILE]
    )
    assert [(d.doc.subject_id, d.doc.representation) for d in only] == [(2, Representation.PROFILE)]
