"""Private reports. Access requires operator database credentials."""

from __future__ import annotations

import json
from typing import Annotated, Any

import typer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.cli.m2 import _engine, _run, _settings

launch_app = typer.Typer(help="Private usage and feedback reports.", no_args_is_help=True)


async def purge_expired(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        for sql in (
            "DELETE FROM work_leases WHERE expires_at<=now()",
            "DELETE FROM rate_buckets WHERE expires_at<=now()",
            "DELETE FROM launch_sessions WHERE expires_at<=now()",
            "DELETE FROM launch_events WHERE created_at<now()-interval '90 days'",
            "DELETE FROM launch_feedback WHERE created_at<now()-interval '180 days'",
            "DELETE FROM github_user_profiles WHERE fetched_at<now()-interval '30 days'",
            "DELETE FROM recommend_jobs WHERE updated_at<now()-interval '30 days'",
        ):
            await conn.execute(text(sql))


async def usage(engine: AsyncEngine) -> dict[str, Any]:
    """Active = distinct pseudonyms with any event in the UTC window ending today."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("""
            WITH first_seen AS (
              SELECT actor,min(created_at) AS first_at FROM launch_events GROUP BY actor
            ), periods AS (
              SELECT n,date_trunc('day',now(),'UTC')-make_interval(days=>n-1) AS cutoff
              FROM (VALUES (1),(7)) v(n)
            )
            SELECT n,authenticated,coalesce(event,'all') AS event,count(*) AS occurrences,
                   count(DISTINCT actor) AS active,
                   count(DISTINCT actor) FILTER(WHERE first_at<cutoff) AS returning
            FROM launch_events JOIN first_seen USING(actor) JOIN periods ON created_at>=cutoff
            GROUP BY GROUPING SETS ((n,authenticated,event),(n,authenticated))
            ORDER BY n,authenticated,event
        """)
        )
        return {
            "utc_days_including_today": [1, 7],
            "counts": [dict(row) for row in rows.mappings()],
        }


@launch_app.command("report")
def report() -> None:
    """Active and returning users plus event totals and unique actors by UTC period."""

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            return await usage(engine)

    typer.echo(json.dumps(_run(go), indent=2))


@launch_app.command("feedback")
def feedback(
    limit: Annotated[int, typer.Option(min=1, max=10000)] = 100,
    before: Annotated[int | None, typer.Option(min=1)] = None,
) -> None:
    """Print newest submissions as JSON Lines. Redirect only to a private file."""

    async def go() -> None:
        async with _engine(_settings()) as engine, engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT id,category,message,created_at FROM launch_feedback "
                    "WHERE CAST(:before AS bigint) IS NULL OR id<:before "
                    "ORDER BY id DESC LIMIT :limit"
                ),
                {"before": before, "limit": limit},
            )
            for row in rows.mappings():
                typer.echo(json.dumps(dict(row), default=str))

    _run(go)
