"""External repository embedding and the user profile cache on real PostgreSQL."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.recommend import profile as P
from git_affinity.schemas.domain import ReadmeFetchResult, ReadmeStatus
from git_affinity.schemas.embeddings import Provider, SpaceSpec
from tests.integration.db.embedding_builders import embedding_store_for
from tests.integration.test_embedding_pipeline_postgres import FakeProvider

pytestmark = pytest.mark.integration


class ProdSpaceProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__(price=0.20)
        self._space = SpaceSpec(
            provider=Provider.GEMINI,
            model_id="gemini-embedding-2",
            dimensions=768,
            format_version="f1",
            max_input_tokens=8192,
            price_per_mtok_usd=0.20,
        )


class GH:
    def __init__(self) -> None:
        self.readmes = 0

    async def get_readme(self, owner: str, name: str) -> ReadmeFetchResult:
        self.readmes += 1
        body = f"# {name}\n\nA tool for {name} things.".encode()
        return ReadmeFetchResult(
            status=ReadmeStatus.PRESENT, content=body, downloaded_bytes=len(body)
        )


def ref(i: int) -> P.RepoRef:
    return P.RepoRef(
        i,
        f"someone/repo{i}",
        "starred",
        None,
        f"repo {i} description",
        ("cli",),
        "Go",
        None,
        "someone",
        "User",
        3,
    )


async def test_external_embedding_is_cached_ledgered_and_not_searchable(
    pg_engine: AsyncEngine,
) -> None:
    settings = Settings(_env_file=None, embed_max_cost_usd_total=1.0)
    provider = ProdSpaceProvider()
    gh = GH()
    async with embedding_store_for(pg_engine) as store:
        assert isinstance(store, PostgresEmbeddingStore)
        refs = [ref(1), ref(2), ref(3)]
        vecs, st = await P.embed_external(
            settings, provider, store, gh, pg_engine, refs, max_new=2, run_limit_usd=0.01
        )
        assert set(vecs) == {1, 2} and st.embedded == 2 and st.skipped == 1
        assert gh.readmes == 2 and st.cost_usd > 0
        again, st2 = await P.embed_external(
            settings, provider, store, gh, pg_engine, refs, max_new=5, run_limit_usd=0.01
        )
        assert st2.reused == 2 and st2.embedded == 1 and set(again) == {1, 2, 3}
        assert again[1] == pytest.approx(vecs[1], abs=1e-6)  # stored as float32
        assert sum(provider.calls) == 3  # no repeat embedding
        denied, st3 = await P.embed_external(
            settings,
            provider,
            store,
            gh,
            pg_engine,
            [ref(4)],
            max_new=5,
            run_limit_usd=0.01,
            allow=lambda: False,
        )
        assert denied == {} and st3.skipped == 1
    async with pg_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT subject_kind, count(*), count(repository_id) "
                    "FROM embedding_index_entries "
                    "WHERE is_active GROUP BY 1"
                )
            )
        ).all()
        ledger = (
            await conn.execute(text("SELECT status, count(*) FROM spend_ledger GROUP BY 1"))
        ).all()
    assert rows == [("external", 3, 0)]  # no repository_id: the semantic source joins
    assert dict(ledger) == {"committed": 2}  # repositories, so these are never searched


async def test_profile_cache_roundtrip_and_incomplete_ttl(pg_engine: AsyncEngine) -> None:
    act = P.Activity("Some-User", [ref(1)], complete=True)
    await P.save_cached(pg_engine, act)
    got = await P.load_cached(pg_engine, "some-user")
    assert got is not None and got.items == act.items and got.cached
    await P.save_cached(pg_engine, P.Activity("partial", [ref(2)], complete=False))
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE github_user_profiles SET fetched_at = now() - interval '2 hours'")
        )
    assert await P.load_cached(pg_engine, "partial") is None  # incomplete: 1 h TTL
    assert await P.load_cached(pg_engine, "some-user") is not None  # complete: 24 h
