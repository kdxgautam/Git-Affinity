from datetime import date, timedelta
from typing import Any

from sqlalchemy import text

from git_affinity.discovery.daily import daily_queries
from git_affinity.ingestion import maintenance as m
from tests.fixtures.factories import make_owner, make_repo_payload
from tests.unit.ingestion.fakes import FakeGitHubClient, transient


def test_rotation_and_active_window() -> None:
    day = date(2026, 12, 12)
    plans = [daily_queries(day + timedelta(days=i)) for i in range(48)]
    assert plans[0] == daily_queries(day)
    assert all("is:public fork:false archived:false pushed:>=2026-06-15" in q for q in plans[0])
    assert len({q.split()[4].split(":")[0] for q in [p[0] for p in plans[:3]]}) == 3
    assert len({q.split()[4] for p in plans for q in p if "language:" in q}) == 8


def repo(i: int, owner: int | None = None, **kw: Any) -> dict[str, Any]:
    org = owner or i
    return make_repo_payload(i, f"repo-{i}", owner=make_owner(f"org-{org}", org), **kw)


async def test_autonomous_expansion(pg_engine, estore, make_settings, monkeypatch):
    client = FakeGitHubClient(budget=450)
    settings = make_settings()

    async def run(expand: int = 5, apply: bool = True, discover: bool = True) -> dict[str, Any]:
        return await m.maintain(
            pg_engine,
            settings,
            client,
            refresh=0,
            expand=expand,
            age_days=30,
            max_requests=450,
            apply=apply,
            discover=discover,
        )

    monkeypatch.setattr(m, "CANDIDATES", (1, 2, 3))
    client.details = {i: repo(i) for i in range(1, 13)}
    client.details[6] = repo(6, owner=5)
    # Each of the three searches returns the same page. Screen before detail requests.
    page = [
        repo(1),
        repo(4, archived=True),
        repo(13, private=True),
        repo(14, fork=True),
        repo(15, license=None),
        repo(5),
        repo(6, owner=5),
        *(repo(i) for i in range(7, 13)),
    ]
    client.search = {"is:public": {1: (page, len(page), False)}}
    assert len((await run(apply=False))["planned_queries"]) == 3
    assert not client.calls
    first = await run()
    assert first["discovery"]["selected"] == [5, 7]
    assert first["seed_count"] == 3
    assert first["keyword_indexed"] == 5
    assert first["counters"]["search_requests"] == 3
    assert first["counters"]["requests"] == 13
    async with pg_engine.connect() as conn:
        ids = await conn.scalar(
            text("SELECT params->'live_candidate_ids' FROM ingestion_runs WHERE id=:id"),
            {"id": first["run_id"]},
        )
        assert ids == [5, 7]

    # Exhausted seeds, no network on opt-out or repair.
    calls = len(client.calls)
    assert (await run(discover=False))["expand"] == 0
    assert (await run(expand=0))["expand"] == 0
    assert len(client.calls) == calls
    client.details[8] = repo(8, archived=True)
    del client.details[9]
    second = await run()
    assert second["discovery"]["selected"] == [6, 8, 9, 10, 11]
    assert second["counters"]["rejected"] == 2
    assert second["keyword_indexed"] == 8
    # The missing project is deferred even though it is still in GitHub search.
    assert (await run())["discovery"]["selected"] == [12]


async def test_search_failure_keeps_seed_work_and_reports_failure(
    pg_engine, estore, make_settings, monkeypatch
):
    monkeypatch.setattr(m, "CANDIDATES", (1,))
    client = FakeGitHubClient(
        details={1: repo(1)}, fail=lambda kind, key: transient() if kind == "search" else None
    )
    result = await m.maintain(
        pg_engine,
        make_settings(),
        client,
        refresh=0,
        expand=1,
        age_days=30,
        max_requests=10,
        apply=True,
    )
    assert result["failed"] and result["discovery"]["errors"]
    assert result["keyword_indexed"] == 1 and client.count("search") == 1


async def test_discovery_preserves_detail_budget(pg_engine, estore, make_settings, monkeypatch):
    monkeypatch.setattr(m, "CANDIDATES", ())
    client = FakeGitHubClient(
        budget=3, details={1: repo(1)}, search={"is:public": {1: ([repo(1)], 1, False)}}
    )
    result = await m.maintain(
        pg_engine,
        make_settings(),
        client,
        refresh=0,
        expand=1,
        age_days=30,
        max_requests=3,
        apply=True,
    )
    assert result["keyword_indexed"] == 1 and not result["failed"]
    assert client.count("search") == 1
    assert client.stats.requests == 3
