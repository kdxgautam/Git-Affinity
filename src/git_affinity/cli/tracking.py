"""`git-affinity tracking`: export stored results to MLflow and verify the export.

Needs the optional `eval` extra (`uv sync --extra eval`) and a tracking server
(`scripts/mlflow_server.sh`). Reads PostgreSQL only; never re-runs queries.
"""

from __future__ import annotations

import json
from typing import Annotated, Any

import typer

tracking_app = typer.Typer(
    help="MLflow experiment tracking (optional eval extra).", no_args_is_help=True
)

_URI = typer.Option(
    envvar="MLFLOW_TRACKING_URI", help="Tracking server (default http://127.0.0.1:5000)"
)


def _client(uri: str) -> Any:
    try:
        from mlflow import MlflowClient
    except ImportError:  # pragma: no cover - depends on the installed extras
        typer.echo("MLflow is not installed: uv sync --extra eval", err=True)
        raise typer.Exit(2) from None
    return MlflowClient(tracking_uri=uri)


@tracking_app.command("export")
def tracking_export(
    tracking_uri: Annotated[str, _URI] = "http://127.0.0.1:5000",
    include: Annotated[list[str] | None, typer.Option(help="m2 and/or m3")] = None,
) -> None:
    """Export M2 evaluation runs and M3 benchmark runs from Neon (idempotent, retryable)."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.tracking.mlflow_export import export_all, load_items

    settings = _settings()

    async def go() -> Any:
        async with _engine(settings) as engine:
            return await load_items(engine, include=include or ("m2", "m3"))

    items = _run(go)
    report = export_all(_client(tracking_uri), items)
    typer.echo(
        f"exported={len(report.exported)} replaced={len(report.replaced)} "
        f"skipped={len(report.skipped)} failed={len(report.failed)}"
    )
    for key, err in report.failed.items():
        typer.echo(f"  FAILED {key}: {err}", err=True)
    if report.failed:
        raise typer.Exit(1)


@tracking_app.command("verify")
def tracking_verify(tracking_uri: Annotated[str, _URI] = "http://127.0.0.1:5000") -> None:
    """Check experiment visibility and every exported artifact against its manifest."""
    from git_affinity.tracking.mlflow_export import verify

    result = verify(_client(tracking_uri))
    typer.echo(json.dumps(result, indent=2))
    if not result["ok"]:
        raise typer.Exit(1)
