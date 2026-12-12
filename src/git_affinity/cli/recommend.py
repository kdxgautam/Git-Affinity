"""M6 recommendation commands."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import typer

recommend_app = typer.Typer(help="M6 personalized recommendations.", no_args_is_help=True)


@asynccontextmanager
async def _rs(max_requests: int = 60) -> AsyncIterator[Any]:
    from git_affinity.cli.search import _engine, _service, _settings
    from git_affinity.db.embedding_store import PostgresEmbeddingStore
    from git_affinity.github.client import GitHubClient
    from git_affinity.recommend.service import RecommendationService
    from git_affinity.search.service import ProviderQueryVectors

    s = _settings()
    gs = s.model_copy(update={"ingest_max_requests": max_requests, "github_max_retries": 2})
    async with _engine(s) as engine:
        svc, provider = _service(s, engine, with_provider=True)
        store = PostgresEmbeddingStore(engine)
        try:
            yield RecommendationService(
                s,
                engine,
                svc,
                provider,
                store,
                lambda: GitHubClient(gs),
                ProviderQueryVectors(s, provider, store),
            )
        finally:
            await provider.aclose()


def _show(out: dict[str, Any]) -> None:
    rows = [
        {"repo": r.card.full_name, "score": round(r.score, 4), "why": r.explanation["text"]}
        for r in out["results"]
    ]
    typer.echo(json.dumps(out | {"results": rows}, indent=2, default=str))


@recommend_app.command("user")
def recommend_user(
    login: Annotated[str | None, typer.Argument()] = None,
    interests: Annotated[str | None, typer.Option()] = None,
    limit: Annotated[int, typer.Option(min=1, max=50)] = 10,
) -> None:
    """Recommendations for a public GitHub user (and/or described interests)."""
    from git_affinity.cli.search import _run
    from git_affinity.recommend.service import Limits

    async def go() -> dict[str, Any]:
        async with _rs() as rs:
            lim = Limits(allow_query_embed=lambda: True)
            return dict(await rs.for_user(login, interests=interests, limit=limit, limits=lim))

    _show(_run(go))


@recommend_app.command("similar")
def recommend_similar(repo: str, limit: Annotated[int, typer.Option(min=1, max=50)] = 10) -> None:
    """Repositories similar to owner/name (catalogue or external)."""
    from git_affinity.cli.search import _run

    async def go() -> dict[str, Any]:
        async with _rs() as rs:
            return dict(await rs.similar_to(repo, limit=limit))

    _show(_run(go))


@recommend_app.command("evaluate")
def recommend_evaluate(
    run_name: Annotated[str, typer.Option()] = "m13-recommend-eval-v2",
    seeds: Annotated[int, typer.Option(min=5, max=200)] = 60,
    per_seed: Annotated[int, typer.Option(min=1, max=30)] = 6,
    external_sample: Annotated[int, typer.Option(min=0, max=50)] = 0,
    external_max_new: Annotated[int, typer.Option(min=1, max=50)] = 25,
    max_requests: Annotated[int, typer.Option(min=100, max=4500)] = 2500,
    out: Annotated[str | None, typer.Option()] = None,
) -> None:
    """Temporal star hold-out evaluation (GitHub API reads; embedding cost only with
    --external-sample, bounded at ~$0.02 per user)."""
    from git_affinity.cli.search import _run
    from git_affinity.eval.recommend_eval import evaluate
    from git_affinity.recommend import profile as P
    from git_affinity.search.benchmark import Recorder, environment

    async def go() -> dict[str, Any]:
        async with _rs(max_requests) as rs:
            async with rs.github() as gh:

                async def external(refs: list[Any]) -> Any:
                    return await P.embed_external(
                        rs.settings,
                        rs.provider,
                        rs.store,
                        gh,
                        rs.engine,
                        refs,
                        max_new=external_max_new,
                        run_limit_usd=0.02,
                    )

                result = await evaluate(
                    rs.search,
                    rs.engine,
                    gh,
                    seeds=seeds,
                    per_seed=per_seed,
                    external=external,
                    external_sample=external_sample,
                    log=typer.echo,
                )
                result["github_requests"] = gh.stats.requests
            rec = Recorder(rs.engine, run_name)
            await rec.start(
                {
                    "kind": "recommend_eval",
                    "protocol": "users = owners of newest forks of catalogue repositories; "
                    "temporal hold-out of the most recent 25% of catalogue stars; profile "
                    "from earlier stars and earlier pushes to owned repositories, seed excluded",
                    "seeds": seeds,
                    "per_seed": per_seed,
                    "external_sample": external_sample,
                },
                environment(),
            )
            await rec.finish(result)
            return result

    result = _run(go)
    text_out = json.dumps(result, indent=2, default=str)
    if out:
        from pathlib import Path

        Path(out).write_text(text_out + "\n", encoding="utf-8")
    typer.echo(text_out)


@recommend_app.command("drain")
def recommend_drain(
    max_batches: Annotated[int, typer.Option(min=1, max=1000)] = 50,
    daily_usd: Annotated[float, typer.Option(min=0)] = 0.50,
) -> None:
    """Process queued profile-enrichment jobs in bounded batches (e.g. from a scheduled
    Cloud Run job), respecting the ledger-based daily cap."""
    from git_affinity.cli.search import _run
    from git_affinity.recommend import jobs
    from git_affinity.recommend.service import Limits

    async def go() -> dict[str, Any]:
        done: dict[str, Any] = {}
        async with _rs() as rs:
            for _ in range(max_batches):
                logins = await jobs.queued_logins(rs.engine)
                if not logins:
                    break
                for login in logins:
                    done[login] = await rs.advance(login, Limits(daily_external_usd=daily_usd))
        return {"jobs": done}

    typer.echo(json.dumps(_run(go), indent=2, default=str))
