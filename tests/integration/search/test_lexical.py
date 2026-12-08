"""Lexical source on local PostgreSQL: technical tokens, modes, ranking, gating."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from git_affinity.search.contract import SourceName, SourceStatus
from git_affinity.search.sources import Statement
from tests.integration.search.builders import Repo, execute, ids, service
from tests.integration.search.conftest import Seeder

pytestmark = pytest.mark.integration

LEX = [SourceName.LEXICAL]


async def _lex(engine: AsyncEngine, q: str, **kw: object) -> list[int]:
    resp = await service(engine).search(q, sources=LEX, **kw)  # type: ignore[arg-type]
    return ids(resp, SourceName.LEXICAL)


# Each concept: documents written with every listed alias; every query alias must find
# every document (R4.5).
ALIASES = {
    "cplusplus": (["C++", "cpp", "cxx", "C++17", "c++20"], ["C++", "cpp", "CXX", "c++"]),
    "csharp": (["C#", "c-sharp", "csharp"], ["C#", "c#", "csharp", "C-Sharp"]),
    "dotnet": ([".NET", "dotnet", ".NET 8", "ASP.NET"], [".NET", "dotnet", "DotNet"]),
    "nodejs": (["Node.js", "nodejs", "node-js"], ["Node.js", "nodejs", "node-js", "NodeJS"]),
    "nextjs": (["Next.js", "nextjs"], ["Next.js", "nextjs", "NEXTJS"]),
    "cicd": (["CI/CD", "ci-cd", "cicd"], ["CI/CD", "ci-cd", "cicd"]),
    "kubernetes": (["K8s", "kubernetes"], ["k8s", "Kubernetes", "K8S"]),
}


@pytest.mark.parametrize("concept", sorted(ALIASES))
async def test_every_alias_matches_every_alias(
    concept: str, pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    doc_aliases, query_aliases = ALIASES[concept]
    repos = [
        Repo(i + 1, f"repo-{i + 1}", description=f"A tool built on {alias} for teams", readme=None)
        for i, alias in enumerate(doc_aliases)
    ]
    repos.append(Repo(99, "unrelated", description="A tool for gardening teams", readme=None))
    await seed_and_refresh(repos)
    expected = {r.id for r in repos if r.id != 99}
    for q in query_aliases:
        for mode in ("any", "all"):
            found = set(await _lex(pg_engine, q, lexical_mode=mode))
            assert found == expected, (concept, q, mode, found)


async def test_alias_in_topics_and_name_matches(
    pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    await seed_and_refresh(
        [
            Repo(1, "json-cpp", description="parser", readme=None),
            Repo(2, "x", description="y", topics=("cpp", "kubernetes"), readme=None),
            Repo(3, "aspnetcore-starter", description="z", readme=None),
        ]
    )
    assert set(await _lex(pg_engine, "C++")) == {1, 2}
    assert set(await _lex(pg_engine, "k8s")) == {2}
    assert set(await _lex(pg_engine, ".NET")) == {3}
    assert set(await _lex(pg_engine, "ASP.NET Core", lexical_mode="all")) == {3}


async def test_c_and_net_do_not_match_cplusplus_csharp_dotnet(
    pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    await seed_and_refresh(
        [
            Repo(1, "r1", description="Fast C++ library", readme=None),
            Repo(2, "r2", description="Fast C# library", readme=None),
            Repo(3, "r3", description="Fast .NET library", readme=None),
            Repo(4, "r4", description="Fast C library", readme=None),
            Repo(5, "r5", description="Fishing net library", readme=None),
        ]
    )
    assert await _lex(pg_engine, "C") == [4]
    assert await _lex(pg_engine, "net") == [5]
    assert await _lex(pg_engine, "C++") == [1]
    assert await _lex(pg_engine, "C#") == [2]
    assert await _lex(pg_engine, ".NET") == [3]


async def test_versions_keep_identity_and_variant(
    pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    await seed_and_refresh(
        [
            Repo(1, "a", description="Modern C++17 utilities", readme=None),
            Repo(2, "b", description="Classic C++ utilities", readme=None),
            Repo(3, "c", description="Targets .NET 8 runtime", readme=None),
            Repo(4, "d", description="Targets .NET 6 runtime", readme=None),
            Repo(5, "e", description="ASP.NET web API", readme=None),
        ]
    )
    # identity: generic queries match every version
    assert set(await _lex(pg_engine, "C++")) == {1, 2}
    assert set(await _lex(pg_engine, ".NET")) == {3, 4, 5}
    # variant: `all` mode requires the version; `any` ranks it first
    assert await _lex(pg_engine, "C++17", lexical_mode="all") == [1]
    assert (await _lex(pg_engine, "C++17"))[0] == 1
    assert set(await _lex(pg_engine, "C++17")) == {1, 2}
    assert await _lex(pg_engine, ".NET 8", lexical_mode="all") == [3]
    assert await _lex(pg_engine, "dotnet8", lexical_mode="all") == [3]
    # ASP.NET is .NET, .NET is not ASP.NET
    assert await _lex(pg_engine, "ASP.NET", lexical_mode="all") == [5]
    # negating a variant does not negate the identity
    assert await _lex(pg_engine, "C++ -C++17") == [2]


async def test_owner_repository_queries(pg_engine: AsyncEngine, seed_and_refresh: Seeder) -> None:
    await seed_and_refresh(
        [
            Repo(1, "agents", org="livekit", org_id=2, description="Voice agents", readme=None),
            Repo(2, "docs", description="See https://github.com/livekit/agents.git", readme=None),
            Repo(3, "other", description="agents of chaos", readme=None),
        ]
    )
    for q in ("livekit/agents", "https://github.com/livekit/agents", "livekit agents"):
        found = await _lex(pg_engine, q, lexical_mode="all")
        assert set(found) == {1, 2}, q
        assert found[0] == 1  # name (A) outranks description (C)
    assert set(await _lex(pg_engine, "livekit")) == {1, 2}


async def test_modes_phrases_and_negation(pg_engine: AsyncEngine, seed_and_refresh: Seeder) -> None:
    await seed_and_refresh(
        [
            Repo(1, "a", description="kafka connector for postgres", readme=None),
            Repo(2, "b", description="kafka streams library", readme=None),
            Repo(3, "c", description="postgres connector pool", readme=None),
        ]
    )
    assert set(await _lex(pg_engine, "kafka connector")) == {1, 2, 3}
    assert await _lex(pg_engine, "kafka connector", lexical_mode="all") == [1]
    assert set(await _lex(pg_engine, '"connector pool"')) == {3}
    assert set(await _lex(pg_engine, "kafka -streams")) == {1}
    resp = await service(pg_engine).search("kafka connector", sources=LEX)
    page = resp.sources[SourceName.LEXICAL]
    assert page.hits[0].repository_id == 1
    assert {r.field for r in page.hits[0].match_reasons} >= {"description", "all_terms"}
    assert "all_terms" not in {r.field for r in page.hits[-1].match_reasons}


async def test_name_hit_outranks_readme_hit(
    pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    await seed_and_refresh(
        [
            Repo(
                1, "zz", description="x", readme="# Intro\n\n" + "tabularis " * 3 + "words " * 900
            ),
            Repo(2, "tabularis", description="x", readme=None),
        ]
    )
    resp = await service(pg_engine).search("tabularis", sources=LEX)
    page = resp.sources[SourceName.LEXICAL]
    assert [h.repository_id for h in page.hits] == [2, 1]
    assert [r.field for r in page.hits[0].match_reasons] == ["name", "all_terms"]
    assert [r.field for r in page.hits[1].match_reasons] == ["readme", "all_terms"]


async def test_stop_words_only_is_no_lexemes(
    pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    await seed_and_refresh([Repo(1, "a", description="the thing")])
    svc = service(pg_engine)
    for q in ("the", "the and of", "-thing", "or"):
        resp = await svc.search(q, sources=LEX)
        assert resp.sources[SourceName.LEXICAL].status is SourceStatus.NO_LEXEMES, q
        assert resp.sources[SourceName.LEXICAL].hits == []


async def test_lexical_uses_the_gin_index_and_runs_after_other_sources(
    pg_engine: AsyncEngine, seed_and_refresh: Seeder
) -> None:
    from git_affinity.search import service as service_mod
    from git_affinity.search.benchmark import capture_plans

    await seed_and_refresh(
        [Repo(i, f"repo-{i}", description=f"tool number {i}", readme=None) for i in range(1, 30)]
        + [Repo(99, "turso-orm", description="An ORM for Turso", readme=None)]
    )
    await execute(pg_engine, "ANALYZE")
    executed: list[str] = []

    with capture_plans() as cap:
        original = service_mod._execute

        async def spy(conn: AsyncConnection, stmt: Statement) -> list[Any]:
            executed.append(stmt.sql)
            return await original(conn, stmt)

        service_mod._execute = spy
        try:
            resp = await service(pg_engine).search(
                "turso orm", sources=[SourceName.LEXICAL, SourceName.FUZZY_NAME]
            )
        finally:
            service_mod._execute = original
    assert ids(resp, SourceName.LEXICAL) == [99]
    assert resp.sources[SourceName.LEXICAL].statements == 2
    # The planner settings are the statement immediately before the lexical statement,
    # and nothing runs after it.
    assert "set_config" in executed[-2]
    assert "repository_search_documents" in executed[-1]
    lexical_plan = cap.plans[-1]
    assert "ix_repository_search_documents_document" in lexical_plan["indexes"]
    assert "repository_search_documents" not in lexical_plan["seq_scans"]
