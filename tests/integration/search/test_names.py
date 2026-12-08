"""Exact-name and fuzzy-name sources (R5): normalisation, gating, typo table, renames."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.store import PostgresIngestionStore
from git_affinity.search.contract import SourceName, SourceStatus
from tests.integration.search.builders import Repo, execute, ids, seed, service

pytestmark = pytest.mark.integration

EXACT = [SourceName.EXACT_NAME]
FUZZY = [SourceName.FUZZY_NAME]

CATALOGUE = [
    Repo(1, "agents", org="livekit", org_id=2),
    Repo(2, "kafka-connect-ai", org="acme"),
    Repo(3, "secret-sweep", org="acme"),
    Repo(4, "tabularis", org="acme"),
    Repo(5, "python-sdks", org="livekit", org_id=2),
    Repo(6, "react", org="fb", org_id=3),
    Repo(7, "agents", org="other", org_id=4),
    Repo(8, "agents-rejected", org="acme", rejected=True),
]


@pytest.fixture
async def catalogue(pg_store: PostgresIngestionStore) -> None:
    await seed(pg_store, CATALOGUE)


@pytest.mark.usefixtures("catalogue")
async def test_exact_name_full_and_bare(pg_engine: AsyncEngine) -> None:
    svc = service(pg_engine)
    for q in (
        "livekit/agents",
        "LiveKit/Agents",
        "https://github.com/livekit/agents",
        "https://www.github.com/livekit/agents.git",
        "  livekit/agents/  ",
    ):
        resp = await svc.search(q, sources=EXACT)
        page = resp.sources[SourceName.EXACT_NAME]
        assert [(h.repository_id, h.score) for h in page.hits] == [(1, 1.0), (7, 0.5)], q
        assert page.hits[0].match_reasons[0].field == "full_name"
        assert page.hits[1].match_reasons[0].field == "name"
    bare = await svc.search("agents", sources=EXACT)
    assert [(h.repository_id, h.score) for h in bare.sources[SourceName.EXACT_NAME].hits] == [
        (1, 0.5),
        (7, 0.5),
    ]  # equal scores ordered by id; rejected repository never returned


@pytest.mark.usefixtures("catalogue")
async def test_exact_name_gating(pg_engine: AsyncEngine) -> None:
    svc = service(pg_engine)
    for q in ("c++", "voice agents framework", "a/b/c"):
        resp = await svc.search(q, sources=[*EXACT, *FUZZY])
        assert resp.sources[SourceName.EXACT_NAME].status is SourceStatus.NOT_NAME_LIKE, q
        assert resp.sources[SourceName.EXACT_NAME].statements == 0
    assert (await svc.search("c++", sources=FUZZY)).sources[
        SourceName.FUZZY_NAME
    ].status is SourceStatus.NOT_NAME_LIKE
    long_sentence = "find me a realtime voice agents framework please"
    assert (await svc.search(long_sentence, sources=FUZZY)).sources[
        SourceName.FUZZY_NAME
    ].status is SourceStatus.NOT_NAME_LIKE


@pytest.mark.usefixtures("catalogue")
async def test_exact_name_after_rename_and_duplicate_full_names(
    pg_engine: AsyncEngine,
) -> None:
    # A rename reuses a full name: both rows carry `acme/tabularis` (not unique).
    await execute(
        pg_engine,
        "UPDATE repositories SET name = 'tabularis', full_name = 'acme/tabularis' "
        "WHERE github_id = 3",
    )
    resp = await service(pg_engine).search("acme/tabularis", sources=EXACT)
    assert ids(resp, SourceName.EXACT_NAME) == [3, 4]
    assert await _no_hits(pg_engine, "acme/secret-sweep")


async def _no_hits(engine: AsyncEngine, q: str) -> bool:
    resp = await service(engine).search(q, sources=EXACT)
    return resp.sources[SourceName.EXACT_NAME].hits == []


# design §2.4: measured trigram similarity at the default 0.3 threshold
TYPOS_FOUND = [
    ("livekit/agnets", 1, 0.579),
    ("kafka-conect", 2, 0.667),
    ("kafka connect", 2, 0.824),
    ("secret-swep", 3, 0.769),
    ("tabularsi", 4, 0.538),
    ("pyhton-sdks", 5, 0.5),
]


@pytest.mark.usefixtures("catalogue")
@pytest.mark.parametrize(("q", "target", "similarity"), TYPOS_FOUND)
async def test_fuzzy_typos_found_at_default_threshold(
    pg_engine: AsyncEngine, q: str, target: int, similarity: float
) -> None:
    resp = await service(pg_engine).search(q, sources=FUZZY)
    page = resp.sources[SourceName.FUZZY_NAME]
    assert page.status is SourceStatus.OK
    hit = next(h for h in page.hits if h.repository_id == target)
    assert hit.score == pytest.approx(similarity, abs=1e-3)
    assert hit.rank == 1
    assert all(r.value is not None and r.value >= 0.3 for r in hit.match_reasons)


@pytest.mark.usefixtures("catalogue")
@pytest.mark.parametrize(("q", "target", "found_at"), [("agnets", 1, 0.25), ("raect", 6, 0.2)])
async def test_short_transpositions_need_a_lower_threshold(
    pg_engine: AsyncEngine, q: str, target: int, found_at: float
) -> None:
    svc = service(pg_engine)
    default = await svc.search(q, sources=FUZZY)
    assert target not in ids(default, SourceName.FUZZY_NAME)
    lower = await svc.search(q, sources=FUZZY, fuzzy_threshold=found_at)
    assert target in ids(lower, SourceName.FUZZY_NAME)


@pytest.mark.usefixtures("catalogue")
async def test_fuzzy_never_returns_ineligible(pg_engine: AsyncEngine) -> None:
    resp = await service(pg_engine).search("agents-rejected", sources=[*EXACT, *FUZZY])
    assert 8 not in ids(resp, SourceName.FUZZY_NAME)
    assert 8 not in ids(resp, SourceName.EXACT_NAME)
