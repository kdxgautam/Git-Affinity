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


async def _load_pool(engine: Any, run_name: str) -> tuple[dict[str, Any], dict[int, Any]]:
    from git_affinity.search.benchmark import Recorder

    rec = Recorder(engine, run_name)
    pools = {p["query"]: p for p in await rec.load("pool")}
    evidence = {e["repository_id"]: e for e in await rec.load("evidence")}
    return pools, evidence


PRICES_2026_12 = [
    # Vertex AI global endpoint, <=200K-token prompts, USD per 1M tokens, read
    # 2026-12-08 from https://cloud.google.com/vertex-ai/generative-ai/pricing
    ("gemini-3.1-flash-lite", 0.25, 1.50),
    ("gemini-3.5-flash-lite", 0.30, 2.50),
    ("gemini-3.8-flash (intro price to 2026-12-31)", 0.75, 3.75),
    ("gemini-3.8-flash (from 2027-01-01)", 1.50, 7.50),
]


@relevance_app.command("pilot")
def relevance_pilot(
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
    output: Annotated[Path, typer.Option()] = Path("reports/m41-pilot"),
    per_category: Annotated[int, typer.Option(min=1, max=5)] = 2,
    per_query: Annotated[int, typer.Option(min=1, max=30)] = 10,
) -> None:
    """Write the annotation pilot (dev split only) and the workload/cost estimate.
    Builds the exact judge prompts; calls no model."""
    from sqlalchemy import text

    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval import judging as J
    from git_affinity.eval.relevance import load_dataset

    ds = load_dataset(path)
    rubric = J.load_rubric()
    queries = ds.by_id()
    settings = _settings()

    async def go() -> tuple[dict[str, Any], dict[int, Any], set[tuple[str, int]]]:
        async with _engine(settings) as engine:
            pools, evidence = await _load_pool(engine, pool_run)
            async with engine.connect() as conn:
                prior = (
                    await conn.execute(
                        text(
                            "SELECT q.query_key, j.repository_id FROM eval_judgments j "
                            "JOIN eval_queries q ON q.id = j.query_id "
                            "WHERE q.query_set = 'disc-m2-v1'"
                        )
                    )
                ).all()
        return pools, evidence, {(str(k), int(r)) for k, r in prior}

    pools, evidence, m2_pairs = _run(go)
    all_pairs = [(qid, c["repository_id"]) for qid, p in pools.items() for c in p["candidates"]]
    pilot = J.select_pilot(ds, pools, per_category=per_category, per_query=per_query)
    order = J.presentation_order(pilot)
    output.mkdir(parents=True, exist_ok=True)

    def prompt_tokens(pairs: list[tuple[str, int]]) -> list[int]:
        texts = []
        for qid, rid in pairs:
            system, user = J.build_prompt(rubric, queries[qid], evidence[rid]["judge_visible"])
            texts.append(system + "\n" + user)
        return J.estimate_tokens(texts)

    pilot_tokens = prompt_tokens(order)
    all_tokens = prompt_tokens(all_pairs)
    rows = []
    md = [
        "# M4.1 annotation pilot (for review; no model has been called)",
        "",
        f"Dataset `{ds.name}` {ds.version} (`{ds.content_sha256}`), pool run `{pool_run}`, "
        f"rubric `{rubric.version}` (`{rubric.sha256[:12]}`), prompt `{J.PROMPT_VERSION}`, "
        f"order seed {J.ORDER_SEED}. Pairs are shown in the judge's request order. "
        "Retrieval source, rank and score are hidden from the judge; they are listed here "
        "only under 'audit' for your review.",
        "",
    ]
    for i, (qid, rid) in enumerate(order, start=1):
        q = queries[qid]
        ev = evidence[rid]
        cand = next(c for c in pools[qid]["candidates"] if c["repository_id"] == rid)
        system, user = J.build_prompt(rubric, q, ev["judge_visible"])
        rows.append(
            {
                "n": i,
                "query_id": qid,
                "repository_id": rid,
                "category": q.category.value,
                "evidence_sha256": ev["evidence_sha256"],
                "prompt": {"system": system, "user": user},
                "audit": {
                    "sources": cand["sources"],
                    "constraint_violations": cand["constraint_violations"],
                    "has_m2_judgment": (q.provenance.source.split(":")[-1], rid) in m2_pairs,
                },
            }
        )
        vis = ev["judge_visible"]
        md += [
            f"## {i}. [{qid} · {q.category.value}] {q.text}",
            "",
            f"*Intent:* {q.intent}  ",
            f"*Criteria:* {q.relevance_criteria}",
            "",
            f"**{vis['full_name']}** — {vis['description'] or '(no description)'}  ",
            f"Language: {vis['primary_language']} · licence: {vis['license']} · topics: "
            f"{', '.join(vis['topics']) or '—'} · archived: {vis['archived']} · "
            f"fork: {vis['fork']}",
            "",
            "<details><summary>README excerpt</summary>",
            "",
            "```text",
            (vis["readme_excerpt"] or "(none)")[:1500],
            "```",
            "",
            "</details>",
            "",
            f"audit: sources {json.dumps(cand['sources'])}; constraint violations "
            f"{cand['constraint_violations']}",
            "",
            "Your grade (0-3): ____   notes: ____",
            "",
        ]
    (output / "pilot.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    (output / "pilot.md").write_text("\n".join(md), encoding="utf-8")

    prices = [
        J.Price(m, i, o, "Vertex AI pricing page, read 2026-12-08") for m, i, o in PRICES_2026_12
    ]
    estimate = {
        "pool_run": pool_run,
        "pairs_total": len(all_pairs),
        "pairs_by_split": {
            s: sum(1 for qid, _ in all_pairs if queries[qid].split == s)
            for s in ("dev", "validation", "test")
        },
        "pairs_with_m2_provisional_judgment": sum(
            1
            for qid, rid in all_pairs
            if (queries[qid].provenance.source.split(":")[-1], rid) in m2_pairs
            and queries[qid].provenance.source.startswith("disc-m2-v1")
        ),
        "pilot_pairs": len(order),
        "pilot_queries": len({q for q, _ in order}),
        "prompt_tokens_cl100k": {
            "per_pair_mean": round(sum(all_tokens) / len(all_tokens)),
            "per_pair_max": max(all_tokens),
            "total": sum(all_tokens),
            "pilot_total": sum(pilot_tokens),
        },
        "assumptions": {
            "token_margin": 1.3,
            "output_tokens_per_pair_no_thinking": 120,
            "output_tokens_per_pair_with_512_thinking": 632,
            "one_call_per_pair": True,
        },
        "cost_full_no_thinking": J.cost_table(
            sum(all_tokens), len(all_pairs), prices, output_tokens_per_pair=120
        ),
        "cost_full_thinking_512": J.cost_table(
            sum(all_tokens), len(all_pairs), prices, output_tokens_per_pair=632
        ),
        "cost_pilot_no_thinking": J.cost_table(
            sum(pilot_tokens), len(order), prices, output_tokens_per_pair=120
        ),
        "human_review_estimate": {
            "seconds_per_pair": 30,
            "pilot_hours": round(len(order) * 30 / 3600, 1),
            "full_hours_if_all_reviewed": round(len(all_pairs) * 30 / 3600, 1),
        },
    }
    (output / "estimate.json").write_text(json.dumps(estimate, indent=2), encoding="utf-8")
    typer.echo(json.dumps(estimate, indent=2))
