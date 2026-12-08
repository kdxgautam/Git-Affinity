"""`git-affinity relevance`: M4.1 relevance dataset, candidate pooling and annotation
preparation. Long runs are resumable by run name (same name = resume)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

relevance_app = typer.Typer(help="M4.1 relevance evaluation.", no_args_is_help=True)

DATASET = typer.Option("--dataset", help="Relevance dataset JSON")
DEFAULT_DATASET = Path("eval_data/relevance-v1.json")


@relevance_app.command("freeze")
def relevance_freeze(path: Annotated[Path, DATASET] = DEFAULT_DATASET) -> None:
    """Assign deterministic splits and write the checksum (refuses a frozen dataset)."""
    from git_affinity.eval.relevance import RelevanceDataset, freeze

    ds = RelevanceDataset.model_validate_json(path.read_text(encoding="utf-8"))
    if ds.frozen:
        typer.echo(f"{path} is already frozen ({ds.content_sha256}); create a new version")
        raise typer.Exit(1)
    frozen = freeze(ds)
    path.write_text(frozen.model_dump_json(indent=2, exclude_none=True) + "\n", encoding="utf-8")
    typer.echo(f"frozen {frozen.name} {frozen.version} sha256={frozen.content_sha256}")


@relevance_app.command("report")
def relevance_report(path: Annotated[Path, DATASET] = DEFAULT_DATASET) -> None:
    """Validate the frozen dataset and print its composition."""
    from git_affinity.eval.relevance import dataset_report, load_dataset

    ds = load_dataset(path)
    typer.echo(json.dumps({"sha256": ds.content_sha256, **dataset_report(ds)}, indent=2))


@relevance_app.command("pool")
def relevance_pool(
    run_name: Annotated[str, typer.Option(help="Same name resumes an interrupted run")],
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
    manifest: Annotated[str | None, typer.Option()] = None,
    depth: Annotated[int, typer.Option(min=1, max=100)] = 30,
    max_cost_usd: Annotated[float, typer.Option(min=0, max=0.1)] = 0.01,
) -> None:
    """Pool candidates from the four sources (production configuration) and snapshot
    judge evidence. Uncached query vectors are embedded within `--max-cost-usd`."""
    from git_affinity.cli.search import _engine, _newest_manifest, _run, _service, _settings
    from git_affinity.eval.pooling import run_pool
    from git_affinity.eval.relevance import load_dataset

    ds = load_dataset(path)
    settings = _settings()
    capped = settings.model_copy(update={"embed_max_cost_usd_per_run": max_cost_usd})

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            m = manifest or await _newest_manifest(engine)
            svc, provider = _service(capped, engine, with_provider=True)
            try:
                return await run_pool(
                    engine, svc, ds, run_name, manifest=m, depth=depth, log=typer.echo
                )
            finally:
                await provider.aclose()

    summary = _run(go)
    summary.pop("per_query", None)
    typer.echo(json.dumps(summary, indent=2))


@relevance_app.command("status")
def relevance_status(run_name: Annotated[str, typer.Option()]) -> None:
    """Progress of a pooling (or judging) run from its durable checkpoints."""
    from sqlalchemy import text

    from git_affinity.cli.search import _engine, _run, _settings

    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine, engine.connect() as conn:
            run = (
                await conn.execute(
                    text(
                        "SELECT config, created_at, updated_at, completed_at "
                        "FROM search_benchmark_runs WHERE name = :n"
                    ),
                    {"n": run_name},
                )
            ).first()
            if run is None:
                return {"run": run_name, "exists": False}
            kinds = (
                await conn.execute(
                    text(
                        "SELECT kind, count(*) FROM search_benchmark_measurements "
                        "WHERE run_name = :n GROUP BY kind ORDER BY kind"
                    ),
                    {"n": run_name},
                )
            ).all()
        return {
            "run": run_name,
            "kind": run.config.get("kind"),
            "dataset_sha256": run.config.get("dataset_sha256"),
            "measurements": {k: int(c) for k, c in kinds},
            "created_at": str(run.created_at),
            "updated_at": str(run.updated_at),
            "completed": run.completed_at is not None,
        }

    typer.echo(json.dumps(_run(go), indent=2))
