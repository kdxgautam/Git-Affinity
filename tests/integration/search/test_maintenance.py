from typing import Any

from sqlalchemy import text

from git_affinity.embeddings.formatting import gemini_document
from git_affinity.ingestion import maintenance as m
from git_affinity.recommend.profile import catalog_vectors
from git_affinity.schemas.embeddings import sha256_text
from git_affinity.search.service import PRODUCTION_BUILDER, PRODUCTION_SPACE_KEY
from tests.fixtures.factories import make_repo_payload
from tests.integration.db.embedding_builders import cache_entry
from tests.integration.search.builders import axis_vector
from tests.unit.ingestion.fakes import FakeGitHubClient, transient


async def test_maintenance(pg_engine, estore, make_settings, monkeypatch):
    settings = make_settings()
    client = FakeGitHubClient(
        details={1: make_repo_payload(1), 2: make_repo_payload(2, "archived", archived=True)}
    )
    monkeypatch.setattr(m, "CANDIDATES", (1, 2))

    async def run(apply: bool = True) -> dict[str, Any]:
        return await m.maintain(
            pg_engine,
            settings,
            client,
            refresh=2,
            expand=2,
            age_days=0,
            max_requests=8,
            apply=apply,
        )

    assert (await run(False))["expand"] == 2
    assert not client.calls
    first = await run()
    assert first["status"] == "completed"
    assert first["repositories"] == first["keyword_indexed"] == 1
    assert first["semantic_indexed"] == 0
    async with pg_engine.connect() as conn:
        title, body = (
            await conn.execute(
                text("SELECT title,text FROM embedding_documents WHERE representation='profile'")
            )
        ).one()
    key = sha256_text(gemini_document(title, body))
    record = await estore.create_embedding_run(PRODUCTION_SPACE_KEY, PRODUCTION_BUILDER, "test", {})
    await estore.store_vectors_and_index(
        record.id,
        PRODUCTION_SPACE_KEY,
        cache_entries=[cache_entry(key, axis_vector({0: 1}))],
        index=[],
    )
    again = await run()
    assert again["refresh"] == again["expand"] == again["keyword_built"] == 0
    assert again["cache_activated"] == again["semantic_indexed"] == 1
    assert 1 in await catalog_vectors(pg_engine, [1])

    async def tomorrow() -> dict[str, Any]:
        async with pg_engine.begin() as conn:
            await conn.execute(
                text("UPDATE ingestion_runs SET started_at=started_at-interval '1 day'")
            )
        return await run()

    client.fail = lambda kind, key: transient() if key == "1" else None
    partial = await tomorrow()
    assert partial["failed"] and partial["semantic_indexed"] == 1
    client.fail = None
    del client.details[1]
    hidden = await tomorrow()
    assert hidden["repositories"] == hidden["keyword_indexed"] == hidden["semantic_indexed"] == 0
    client.details[1] = make_repo_payload(1, "renamed")
    restored = await tomorrow()
    assert restored["repositories"] == restored["keyword_indexed"] == 1
    assert restored["semantic_indexed"] == 0
    assert not await catalog_vectors(pg_engine, [1])


async def test_maintenance_budget(pg_engine, estore, make_settings):
    client = FakeGitHubClient(budget=1)
    result = await m.maintain(
        pg_engine,
        make_settings(),
        client,
        refresh=0,
        expand=2,
        age_days=30,
        max_requests=1,
        apply=True,
    )
    assert result["failed"] and result["status"] == "partial"
    assert result["counters"]["requests"] == 1


async def test_daily_gemini_profiles(pg_engine, estore, make_settings, monkeypatch):
    from git_affinity.embeddings import gemini
    from tests.integration.db.embedding_builders import GEMINI
    from tests.integration.test_embedding_pipeline_postgres import FakeProvider

    fake = FakeProvider()
    fake._space = GEMINI
    monkeypatch.setattr(gemini, "GeminiProvider", lambda settings: fake)
    monkeypatch.setattr(m, "CANDIDATES", (1,))
    client = FakeGitHubClient(details={1: make_repo_payload(1)})
    settings = make_settings()

    async def run(limit: float, apply: bool = True) -> dict[str, Any]:
        return await m.maintain(
            pg_engine,
            settings,
            client,
            refresh=0,
            expand=1,
            age_days=30,
            max_requests=5,
            apply=apply,
            gemini_daily_usd=limit,
        )

    await run(0.1, False)
    first = await run(0)
    assert first["semantic_indexed"] == 0 and not fake.calls
    paid = await run(0.1)
    assert paid["semantic_indexed"] == 1 and fake.calls == [1]
    assert paid["gemini"]["cost_usd"] > 0
    assert "gemini" not in await run(0.1)
    monkeypatch.setattr(m, "CANDIDATES", (2,))
    client.details[2] = make_repo_payload(2, "widget-two")
    # The first run already spent this amount today. A second invocation
    # cannot reset the daily ledger by creating a new run.
    blocked = await run(paid["gemini"]["cost_usd"] * 1.8)
    assert blocked["gemini"]["status"] == "partial" and blocked["failed"]
    assert blocked["keyword_indexed"] == 2 and blocked["semantic_indexed"] == 1
    assert fake.calls == [1]
