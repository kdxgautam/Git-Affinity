"""`git-affinity` command-line interface (Typer).

Exit codes: 0 completed, 1 failed / error, 2 usage error, 3 partial (budget or
rate-limit cap; resumable), 130 cancelled (Ctrl-C; resumable).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import signal
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import typer

from git_affinity.config import Settings, get_settings
from git_affinity.discovery.domains import DOMAINS, LANGUAGES
from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.errors import GitAffinityError
from git_affinity.github.client import GitHubClient
from git_affinity.github.rate_limit import RequestBudget
from git_affinity.ingestion.memory_store import InMemoryIngestionStore
from git_affinity.ingestion.pipeline import IngestionPipeline
from git_affinity.logging_config import configure_logging, redact
from git_affinity.schemas.protocols import IngestionStoreProtocol, ReportInputs
from git_affinity.schemas.runs import PartitionStatus, RunRecord, RunStatus, RunType

app = typer.Typer(
    name="git-affinity",
    help="GitAffinity M1: organisation and repository ingestion.",
    no_args_is_help=True,
    add_completion=False,
)
db_app = typer.Typer(help="Database management.", no_args_is_help=True)
ingest_app = typer.Typer(help="Ingest repositories from the GitHub REST API.", no_args_is_help=True)
dataset_app = typer.Typer(help="Dataset quality reporting.", no_args_is_help=True)
app.add_typer(db_app, name="db")
app.add_typer(ingest_app, name="ingest")
app.add_typer(dataset_app, name="dataset")


def _register_m2() -> None:
    from git_affinity.cli.launch import launch_app

    app.add_typer(launch_app, name="launch")
    from git_affinity.cli.m2 import embed_app, eval_app, features_app

    app.add_typer(features_app, name="features")
    app.add_typer(embed_app, name="embed")
    app.add_typer(eval_app, name="eval")

    from git_affinity.cli.search import search_app

    app.add_typer(search_app, name="search")

    from git_affinity.cli.tracking import tracking_app

    app.add_typer(tracking_app, name="tracking")

    from git_affinity.cli.relevance import relevance_app

    app.add_typer(relevance_app, name="relevance")
    from git_affinity.cli.recommend import recommend_app

    app.add_typer(recommend_app, name="recommend")


log = logging.getLogger("git_affinity.cli")

_EXIT_CODES = {
    RunStatus.COMPLETED: 0,
    RunStatus.FAILED: 1,
    RunStatus.PARTIAL: 3,
    RunStatus.CANCELLED: 130,
}


def _settings() -> Settings:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    return settings


def _describe_db(url: str) -> str:
    """Host and database name only, for confirmation output (never credentials)."""
    parts = urlsplit(url)
    return f"{parts.hostname or '?'}{parts.path or ''}"


def _run_async[T](factory: Callable[[], Awaitable[T]]) -> T:
    async def main() -> T:
        # SIGINT and SIGTERM cancel the main task, so the pipeline records the run as
        # `cancelled` and releases its leases. This also works when SIGINT was
        # inherited as ignored (background jobs).
        task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        assert task is not None

        def stop(sig: signal.Signals) -> None:
            # Intentional stop: logged distinctly from lock/connection loss
            # ("advisory lock lost"). Runs are never resumed automatically.
            log.warning("intentional cancellation requested", extra={"ctx": {"signal": sig.name}})
            task.cancel(msg=f"intentional stop ({sig.name})")

        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, stop, sig)
        try:
            return await factory()
        except asyncio.CancelledError:
            raise KeyboardInterrupt from None

    try:
        return asyncio.run(main())
    except KeyboardInterrupt:
        typer.secho("Interrupted. The run is recorded as cancelled and can be resumed.", err=True)
        raise typer.Exit(130) from None
    except GitAffinityError as exc:
        typer.secho(f"Error: {redact(str(exc))}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1) from None


@asynccontextmanager
async def _open_store(
    settings: Settings, *, dry_run: bool
) -> AsyncIterator[IngestionStoreProtocol]:
    if dry_run:
        yield InMemoryIngestionStore()
        return
    from git_affinity.db.engine import create_engine
    from git_affinity.db.store import PostgresIngestionStore

    engine = create_engine(settings.ingestion_database_url())
    try:
        yield PostgresIngestionStore(
            engine,
            default_lease_seconds=settings.ingest_partition_lease_seconds,
            lock_heartbeat_seconds=settings.db_lock_heartbeat_seconds,
        )
    finally:
        await engine.dispose()


def _print_run(run: RunRecord, *, dry_run: bool = False) -> None:
    c = run.counters
    duration = ""
    if run.completed_at is not None:
        duration = f" in {(run.completed_at - run.started_at).total_seconds():.1f}s"
    typer.echo(f"run {run.id} [{run.run_type.value}] status={run.status.value}{duration}")
    typer.echo(
        f"  requests={c.requests} (search={c.search_requests}, core={c.core_requests}) "
        f"retries={c.retries} failed_requests={c.failed_requests} "
        f"rate_limit_waits={c.rate_limit_waits} readme_fetches={c.readme_fetches}"
    )
    typer.echo(
        f"  discovered={c.discovered} duplicates={c.duplicates} accepted={c.accepted} "
        f"rejected={c.rejected} inserted={c.inserted} updated={c.updated} "
        f"stale_skipped={c.stale_skipped} failed={c.failed} orgs={c.organizations_discovered}"
    )
    typer.echo(
        f"  partitions: completed={c.partitions_completed} split={c.partitions_split} "
        f"failed={c.partitions_failed} truncated={c.partitions_truncated}"
    )
    if c.rejection_counts:
        reasons = ", ".join(f"{k}={v}" for k, v in sorted(c.rejection_counts.items()))
        typer.echo(f"  rejections: {reasons}")
    for failure in run.failures[-5:]:
        typer.echo(f"  failure [{failure.partition_key}] {failure.error_type}: {failure.message}")
    if run.status.resumable and not dry_run:
        typer.echo(f"  resume with: git-affinity ingest resume --run-id {run.id}")


async def _execute_run(
    settings: Settings,
    *,
    dry_run: bool,
    max_requests: int,
    action: Callable[[IngestionPipeline], Awaitable[RunRecord]],
) -> RunRecord:
    policy = EligibilityPolicy(settings.license_allowlist, settings.eligibility_min_text_chars)
    async with (
        _open_store(settings, dry_run=dry_run) as store,
        GitHubClient(settings, budget=RequestBudget(max_requests)) as client,
    ):
        pipeline = IngestionPipeline(settings, client, store, policy)
        return await action(pipeline)


def _finish(run: RunRecord, *, dry_run: bool) -> None:
    _print_run(run, dry_run=dry_run)
    if dry_run:
        typer.echo("  dry run: nothing was written to the database")
    raise typer.Exit(_EXIT_CODES.get(run.status, 1))


# --- db ---------------------------------------------------------------------------------


@db_app.command("migrate")
def db_migrate() -> None:
    """Apply Alembic migrations (additive) using DATABASE_DIRECT_URL (or DATABASE_URL)."""
    settings = _settings()
    from git_affinity.db.migrate import upgrade_to_head

    url = settings.ingestion_database_url()
    typer.echo(f"Migrating {_describe_db(url)} to head...")
    try:
        upgrade_to_head(url)
    except Exception as exc:
        typer.secho(f"Migration failed: {redact(str(exc))[:500]}", err=True, fg=typer.colors.RED)
        raise typer.Exit(1) from None
    typer.echo("Migrations applied.")


@db_app.command("status")
def db_status() -> None:
    """Show the current migration revision and row counts."""
    settings = _settings()

    async def go() -> None:
        from sqlalchemy import text

        from git_affinity.db.engine import create_engine
        from git_affinity.db.migrate import current_revision, head_revision

        url = settings.ingestion_database_url()
        engine = create_engine(url)
        try:
            typer.echo(f"database: {_describe_db(url)}")
            typer.echo(f"revision: {await current_revision(engine)} (head {head_revision()})")
            async with engine.connect() as conn:
                for table in (
                    "organizations",
                    "repositories",
                    "repository_topics",
                    "ingestion_runs",
                    "sync_state",
                ):
                    count = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar()  # noqa: S608
                    typer.echo(f"  {table}: {count}")
        finally:
            await engine.dispose()

    _run_async(go)


# --- ingest -----------------------------------------------------------------------------

LimitOpt = Annotated[
    int, typer.Option("--limit", min=1, max=100_000, help="Max eligible repositories to accept.")
]
MaxRequestsOpt = Annotated[
    int | None,
    typer.Option(
        "--max-requests", min=1, help="GitHub request budget (default INGEST_MAX_REQUESTS)."
    ),
]
DryRunOpt = Annotated[
    bool, typer.Option("--dry-run", help="Call GitHub but write nothing to the database.")
]


@ingest_app.command("maintain")
def maintain_catalogue(
    refresh: Annotated[int, typer.Option(min=0, max=500)] = 200,
    expand: Annotated[int, typer.Option(min=0, max=500)] = 5,
    discover: Annotated[
        bool, typer.Option("--discover/--no-discover", help="Include live GitHub candidates.")
    ] = True,
    min_age_days: Annotated[int, typer.Option(min=0)] = 30,
    gemini_daily_usd: Annotated[
        float,
        typer.Option(
            min=0, max=1, help="UTC daily Gemini profile budget. Zero keeps cache-only indexing."
        ),
    ] = 0.0,
    max_requests: Annotated[int, typer.Option(min=1, max=1200)] = 450,
    apply: Annotated[
        bool, typer.Option("--apply", help="Fetch and write. Default is a read-only plan.")
    ] = False,
) -> None:
    """Reverify older repositories, add candidates and refresh indexes. Gemini is opt-in."""
    from git_affinity.cli.m2 import _engine
    from git_affinity.ingestion.maintenance import maintain

    settings = _settings()

    async def go() -> None:
        async with (
            _engine(settings) as engine,
            GitHubClient(settings, budget=RequestBudget(max_requests)) as client,
        ):
            if apply:
                from git_affinity.cli.launch import purge_expired

                await purge_expired(engine)
            result = await maintain(
                engine,
                settings,
                client,
                refresh=refresh,
                expand=expand,
                age_days=min_age_days,
                discover=discover,
                gemini_daily_usd=gemini_daily_usd,
                max_requests=max_requests,
                apply=apply,
            )
            typer.echo(json.dumps(result, sort_keys=True))
            if result.get("failed"):
                raise typer.Exit(1)

    _run_async(go)


@ingest_app.command("discover")
def ingest_discover(
    limit: LimitOpt = 100,
    max_requests: MaxRequestsOpt = None,
    max_partitions: Annotated[int | None, typer.Option(min=1)] = None,
    max_organizations: Annotated[int | None, typer.Option(min=1)] = None,
    max_org_expansions: Annotated[int | None, typer.Option(min=0)] = None,
    max_repos_per_org: Annotated[int | None, typer.Option(min=1)] = None,
    max_readme_fetches: Annotated[int | None, typer.Option(min=0)] = None,
    domain: Annotated[
        list[str] | None, typer.Option("--domain", help=f"Repeatable. One of: {', '.join(DOMAINS)}")
    ] = None,
    language: Annotated[
        list[str] | None,
        typer.Option("--language", help=f"Repeatable. One of: {', '.join(LANGUAGES)}"),
    ] = None,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Re-scan partitions completed by earlier runs.")
    ] = False,
    dry_run: DryRunOpt = False,
) -> None:
    """Discover organisation repositories through partitioned search."""
    for d in domain or []:
        if d not in DOMAINS:
            raise typer.BadParameter(f"unknown domain {d!r}", param_hint="--domain")
    for lang in language or []:
        if lang not in LANGUAGES:
            raise typer.BadParameter(f"unknown language {lang!r}", param_hint="--language")
    settings = _settings()
    budget = max_requests or settings.ingest_max_requests

    async def action(pipeline: IngestionPipeline) -> RunRecord:
        params = pipeline.build_params(
            RunType.DISCOVER,
            limit=limit,
            max_requests=budget,
            domains=domain,
            languages=language,
            refresh=refresh,
            dry_run=dry_run,
            max_partitions=max_partitions,
            max_organizations=max_organizations,
            max_org_expansions=max_org_expansions,
            max_repos_per_org=max_repos_per_org,
            max_readme_fetches=max_readme_fetches,
        )
        return await pipeline.start(params)

    run = _run_async(
        lambda: _execute_run(settings, dry_run=dry_run, max_requests=budget, action=action)
    )
    _finish(run, dry_run=dry_run)


@ingest_app.command("organization")
def ingest_organization(
    login: Annotated[str, typer.Argument(help="GitHub organisation login, e.g. livekit.")],
    limit: LimitOpt = 50,
    max_requests: MaxRequestsOpt = None,
    max_readme_fetches: Annotated[int | None, typer.Option(min=0)] = None,
    dry_run: DryRunOpt = False,
) -> None:
    """Ingest the public repositories of one organisation."""
    settings = _settings()
    budget = max_requests or settings.ingest_max_requests

    async def action(pipeline: IngestionPipeline) -> RunRecord:
        params = pipeline.build_params(
            RunType.ORGANIZATION,
            limit=limit,
            max_requests=budget,
            organization_login=login,
            dry_run=dry_run,
            max_readme_fetches=max_readme_fetches,
        )
        return await pipeline.start(params)

    run = _run_async(
        lambda: _execute_run(settings, dry_run=dry_run, max_requests=budget, action=action)
    )
    _finish(run, dry_run=dry_run)


@ingest_app.command("resume")
def ingest_resume(
    run_id: Annotated[str, typer.Option("--run-id", help="Run id to resume.")],
    max_requests: Annotated[
        int | None,
        typer.Option("--max-requests", min=1, help="Requests allowed for this resume session."),
    ] = None,
) -> None:
    """Resume an interrupted, partial or failed run from its checkpoints."""
    try:
        parsed = UUID(run_id)
    except ValueError:
        raise typer.BadParameter("must be a UUID", param_hint="--run-id") from None
    settings = _settings()

    async def go() -> RunRecord:
        async with _open_store(settings, dry_run=False) as store:
            run = await store.get_run(parsed)
        if run is None:
            raise GitAffinityError(f"run {parsed} not found")
        if run.params.dry_run:
            raise GitAffinityError("dry runs are not persisted and cannot be resumed")
        remaining = run.params.max_requests - run.counters.requests
        budget = max_requests or remaining
        if budget <= 0:
            raise GitAffinityError(
                "the run's request budget is spent; pass --max-requests to allow more"
            )

        async def action(pipeline: IngestionPipeline) -> RunRecord:
            return await pipeline.resume(parsed)

        return await _execute_run(settings, dry_run=False, max_requests=budget, action=action)

    _finish(_run_async(go), dry_run=False)


@ingest_app.command("runs")
def ingest_runs(limit: Annotated[int, typer.Option(min=1, max=500)] = 10) -> None:
    """List recent ingestion runs."""
    settings = _settings()

    async def go() -> list[RunRecord]:
        async with _open_store(settings, dry_run=False) as store:
            return await store.list_runs(limit)

    for run in _run_async(go):
        _print_run(run)


# --- dataset ----------------------------------------------------------------------------


@dataset_app.command("report")
def dataset_report(
    output_dir: Annotated[
        Path | None, typer.Option(help="Directory for the JSON and Markdown reports.")
    ] = None,
) -> None:
    """Build the dataset quality report from stored data and run records."""
    settings = _settings()
    from git_affinity.quality.report import build_quality_report, render_markdown

    async def go() -> ReportInputs:
        async with _open_store(settings, dry_run=False) as store:
            rows = [row async for row in store.iter_report_rows()]
            incomplete = [
                p
                for p in await store.list_partitions()
                if p.status in {PartitionStatus.FAILED, PartitionStatus.IN_PROGRESS}
                or p.checkpoint.truncated
                or p.checkpoint.incomplete_results_seen
            ]
            return ReportInputs(
                rows=rows,
                organizations_total=await store.count_organizations(),
                runs=await store.list_runs(500),
                incomplete_partitions=incomplete,
                generated_at=datetime.now(UTC),
            )

    inputs = _run_async(go)
    report = build_quality_report(inputs)
    target = output_dir or Path(settings.report_dir)
    target.mkdir(parents=True, exist_ok=True)
    stamp = inputs.generated_at.strftime("%Y%m%dT%H%M%SZ")
    json_path = target / f"dataset-report-{stamp}.json"
    md_path = target / f"dataset-report-{stamp}.md"
    json_path.write_text(json.dumps(report.model_dump(mode="json"), indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    typer.echo(f"Wrote {json_path}")
    typer.echo(f"Wrote {md_path}")


_register_m2()


@dataset_app.command("audit")
def dataset_audit(
    run_id: Annotated[
        list[str] | None, typer.Option("--run-id", help="Runs whose new repositories to audit")
    ] = None,
    output: Annotated[Path, typer.Option()] = Path("reports/dataset-audit.json"),
) -> None:
    """Bias audit: cumulative catalogue vs repositories first seen by the given runs."""
    settings = _settings()
    ids = [UUID(r) for r in run_id or []]

    async def go() -> dict[str, object]:
        from sqlalchemy import text

        from git_affinity.db.engine import create_engine

        engine = create_engine(settings.ingestion_database_url())
        try:
            async with engine.connect() as conn:
                since = None
                if ids:
                    since = (
                        await conn.execute(
                            text("SELECT min(started_at) FROM ingestion_runs WHERE id = ANY(:ids)"),
                            {"ids": ids},
                        )
                    ).scalar()
                out: dict[str, object] = {"since": str(since) if since else None}
                pops = {"cumulative": "TRUE"}
                if since is not None:
                    pops["new"] = "r.first_seen_at >= :since"
                for name, cond in pops.items():
                    p = {"since": since}
                    # `cond` is one of two internal constants, never user input.
                    base = "FROM repositories r WHERE r.eligibility_status = 'eligible' AND " + cond
                    stats = (
                        await conn.execute(
                            text(f"""SELECT count(*),
                        avg((r.stargazers_count = 0)::int),
                        avg((r.github_created_at > now() - interval '90 days')::int),
                        avg((r.github_created_at <= now() - interval '1 year')::int),
                        avg((r.ingestion_source = 'search')::int),
                        count(DISTINCT r.organization_id) {base}"""),
                            p,
                        )
                    ).one()
                    orgs = [
                        int(x[0])
                        for x in (
                            await conn.execute(
                                text(
                                    f"SELECT count(*) {base} "
                                    "GROUP BY r.organization_id ORDER BY 1 DESC"
                                ),
                                p,
                            )
                        ).all()
                    ]
                    langs = (
                        await conn.execute(
                            text(
                                f"SELECT coalesce(r.primary_language, 'unknown'), count(*) {base} "
                                "GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
                            ),
                            p,
                        )
                    ).all()
                    burst = (
                        await conn.execute(
                            text(
                                "SELECT coalesce(sum(n), 0) FROM (SELECT count(*) n "  # noqa: S608
                                + base
                                + " AND r.stargazers_count = 0 GROUP BY r.organization_id, "
                                "r.github_created_at::date HAVING count(*) >= 5) x"
                            ),
                            p,
                        )
                    ).scalar()
                    n = int(stats[0]) or 1
                    out[name] = {
                        "eligible": int(stats[0]),
                        "organizations": int(stats[5]),
                        "zero_star_share": round(float(stats[1] or 0), 4),
                        "created_le_90d_share": round(float(stats[2] or 0), 4),
                        "older_than_1y_share": round(float(stats[3] or 0), 4),
                        "search_source_share": round(float(stats[4] or 0), 4),
                        "top10_org_share": round(sum(orgs[:10]) / n, 4),
                        "top25_org_share": round(sum(orgs[:25]) / n, 4),
                        "max_per_org": orgs[0] if orgs else 0,
                        "same_day_burst_share": round(int(burst or 0) / n, 4),
                        "languages": {str(k): int(v) for k, v in langs},
                    }
                if ids:
                    prov = (
                        await conn.execute(
                            text("""SELECT d.window_tier, d.domain, d.source,
                        count(DISTINCT d.repository_id) FROM repository_discoveries d
                        JOIN repositories r ON r.github_id = d.repository_id
                        WHERE d.run_id = ANY(:ids) AND r.eligibility_status = 'eligible'
                        GROUP BY ROLLUP (1, 2, 3)"""),
                            {"ids": ids},
                        )
                    ).all()
                    tiers: dict[str, int] = {}
                    domains: dict[str, int] = {}
                    sources: dict[str, int] = {}
                    for tier, domain, source, c in prov:
                        if tier is not None and domain is None and source is None:
                            tiers[tier] = int(c)
                    for row in (
                        await conn.execute(
                            text("""SELECT coalesce(d.domain, '(org)'),
                        d.source, count(DISTINCT d.repository_id) FROM repository_discoveries d
                        JOIN repositories r ON r.github_id = d.repository_id
                        WHERE d.run_id = ANY(:ids) AND r.eligibility_status = 'eligible'
                        GROUP BY 1, 2"""),
                            {"ids": ids},
                        )
                    ).all():
                        domains[str(row[0])] = domains.get(str(row[0]), 0) + int(row[2])
                        sources[str(row[1])] = sources.get(str(row[1]), 0) + int(row[2])
                    out["provenance_eligible_by_window_tier"] = tiers
                    out["provenance_eligible_by_domain"] = domains
                    out["provenance_eligible_by_source"] = sources
                return out
        finally:
            await engine.dispose()

    result = _run_async(go)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    typer.echo(json.dumps(result, indent=2))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
