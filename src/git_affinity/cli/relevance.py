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


async def _load_pool(
    engine: Any, run_name: str, query_ids: list[str] | None = None
) -> tuple[dict[str, Any], dict[int, Any]]:
    """Pool rows (all, or only `query_ids`) and the evidence their candidates need."""
    from sqlalchemy import bindparam, text

    from git_affinity.search.benchmark import Recorder

    if query_ids is None:
        rec = Recorder(engine, run_name)
        pools = {p["query"]: p for p in await rec.load("pool")}
        evidence = {e["repository_id"]: e for e in await rec.load("evidence")}
        return pools, evidence
    sql = text(
        "SELECT payload FROM search_benchmark_measurements WHERE run_name = :r AND key IN :k"
    ).bindparams(bindparam("k", expanding=True))
    async with engine.connect() as conn:
        rows = (
            (await conn.execute(sql, {"r": run_name, "k": [f"pool|{q}" for q in query_ids]}))
            .scalars()
            .all()
        )
        pools = {p["query"]: p for p in rows}
        ids = sorted({c["repository_id"] for p in pools.values() for c in p["candidates"]})
        ev_rows = (
            (await conn.execute(sql, {"r": run_name, "k": [f"evidence|{i}" for i in ids]}))
            .scalars()
            .all()
        )
    return pools, {e["repository_id"]: e for e in ev_rows}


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


# --- LLM judging ---------------------------------------------------------------------------

judge_app = typer.Typer(help="LLM relevance judging (paid; separate judging budget).")
relevance_app.add_typer(judge_app, name="judge")


def _pairs(ds: Any, pools: dict[str, Any], label: str) -> list[tuple[str, int]]:
    from git_affinity.eval import judging as J

    if label == "pilot":
        return J.presentation_order(J.select_pilot(ds, pools))
    if label == "all":
        return J.presentation_order(
            [(qid, c["repository_id"]) for qid, p in pools.items() for c in p["candidates"]]
        )
    if label.startswith("file:"):
        # A pair list written by `relevance annotate select` (stage 2/3 of the strategy).
        raw = json.loads(Path(label.removeprefix("file:")).read_text(encoding="utf-8"))
        wanted = {(str(q), int(r)) for q, r in raw["pairs"]}
        known = {(qid, c["repository_id"]) for qid, p in pools.items() for c in p["candidates"]}
        if not wanted <= known:
            raise typer.BadParameter(f"{len(wanted - known)} pairs in {label} are not in the pool")
        return J.presentation_order(sorted(wanted))
    raise typer.BadParameter("pairs must be 'pilot', 'all' or 'file:<path>'")


def _judge_model(name: str) -> Any:
    from git_affinity.eval import judging as J

    if name not in J.JUDGE_MODELS:
        raise typer.BadParameter(f"unknown judge model; choose from {sorted(J.JUDGE_MODELS)}")
    return J.JUDGE_MODELS[name]


async def _judge_inputs(engine: Any, path: Path, pool_run: str) -> dict[str, Any]:
    from git_affinity.eval import judging as J
    from git_affinity.eval.judge_runner import ensure_query_set
    from git_affinity.eval.relevance import load_dataset

    ds = load_dataset(path)
    pools, evidence = await _load_pool(engine, pool_run)
    return {
        "ds": ds,
        "rubric": J.load_rubric(),
        "pools": pools,
        "evidence": evidence,
        "query_ids": await ensure_query_set(engine, ds),
    }


async def _count_all(client: Any, prompts: list[tuple[str, str]]) -> list[int]:
    import asyncio

    sem = asyncio.Semaphore(8)

    async def count(p: tuple[str, str]) -> int:
        async with sem:
            return int(await client.count_tokens(*p))

    return list(await asyncio.gather(*(count(p) for p in prompts)))


@judge_app.command("estimate")
def judge_estimate(
    models: Annotated[list[str] | None, typer.Option("--model")] = None,
    pairs: Annotated[str, typer.Option()] = "pilot",
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Exact prompt tokens from Vertex CountTokens (no charge) and the cost range."""

    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval import judging as J
    from git_affinity.eval.judge_provider import GeminiJudge, OpenAIJudge

    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            inp = await _judge_inputs(engine, path, pool_run)
        plan = _pairs(inp["ds"], inp["pools"], pairs)
        queries = inp["ds"].by_id()
        prompts = [
            J.build_prompt(inp["rubric"], queries[q], inp["evidence"][r]["judge_visible"])
            for q, r in plan
        ]
        out: dict[str, Any] = {"pairs": pairs, "pair_count": len(plan), "models": {}}
        for name in models or sorted(J.JUDGE_MODELS):
            m = _judge_model(name)
            client: GeminiJudge | OpenAIJudge
            if name.startswith("gpt-"):
                client = OpenAIJudge(m, api_key=settings.require_openai_key())
            else:
                client = GeminiJudge(
                    m, project=settings.require_google_project(), location=settings.judge_location
                )
            tokens = await _count_all(client, prompts)
            total_in = sum(tokens)
            scenarios = {
                f"output_{n}_tokens_per_pair": round(m.cost(total_in, n * len(plan)), 4)
                for n in (100, 300, 800, 1500)
            }
            out["models"][name] = {
                "thinking_level": m.thinking_level,
                "price_per_mtok": [m.input_per_mtok, m.output_per_mtok],
                "price_source": m.price_source,
                "price_valid_until": str(m.price_valid_until) if m.price_valid_until else None,
                "input_tokens_total": total_in,
                "input_tokens_per_pair_mean": round(total_in / len(tokens), 1),
                "input_tokens_per_pair_max": max(tokens),
                "input_cost_usd": round(m.cost(total_in, 0), 4),
                "total_cost_usd_by_output_assumption": scenarios,
                "reservation_estimate_per_pair_usd": round(
                    m.cost(round(total_in / len(tokens)), m.expected_output_tokens) * 1.3, 6
                ),
            }
        return out

    typer.echo(json.dumps(_run(go), indent=2))


def _run_judge(
    run_name: str,
    model: str,
    pairs: str,
    pool_run: str,
    max_cost: float,
    concurrency: int,
    path: Path,
) -> None:
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.judge_provider import GeminiJudge, OpenAIJudge
    from git_affinity.eval.judge_runner import JudgePlan, JudgeRunner, clear_cancel

    settings = _settings()
    m = _judge_model(model)

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            inp = await _judge_inputs(engine, path, pool_run)
            await clear_cancel(engine, run_name)
            plan = JudgePlan(
                run_name=run_name,
                model=m,
                pairs=_pairs(inp["ds"], inp["pools"], pairs),
                pairs_label=pairs,
                pool_run=pool_run,
                max_cost_usd=max_cost,
                concurrency=concurrency,
            )
            client: GeminiJudge | OpenAIJudge
            if model.startswith("gpt-"):
                client = OpenAIJudge(m, api_key=settings.require_openai_key())
            else:
                client = GeminiJudge(
                    m, project=settings.require_google_project(), location=settings.judge_location
                )
            runner = JudgeRunner(
                engine,
                client,
                plan,
                inp["ds"],
                inp["rubric"],
                inp["evidence"],
                inp["query_ids"],
                total_limit_usd=settings.judge_max_cost_usd_total,
            )
            return await runner.run(log_fn=typer.echo)

    typer.echo(json.dumps(_run(go), indent=2, default=str))


async def _run_config(engine: Any, run_name: str) -> dict[str, Any] | None:
    from sqlalchemy import text

    async with engine.connect() as conn:
        row = await conn.scalar(
            text("SELECT config FROM search_benchmark_runs WHERE name = :n"), {"n": run_name}
        )
    return None if row is None else dict(row)


@judge_app.command("start")
def judge_start(
    run_name: Annotated[str, typer.Option()],
    model: Annotated[str, typer.Option()],
    max_cost_usd: Annotated[float, typer.Option(min=0.0, max=50.0, help="Per-run budget")],
    pairs: Annotated[str, typer.Option(help="pilot | all")] = "pilot",
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    concurrency: Annotated[int, typer.Option(min=1, max=8)] = 2,
    confirm_full_run: Annotated[bool, typer.Option("--confirm-full-run")] = False,
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Start a new judging run (paid). Needs JUDGE_MAX_COST_USD_TOTAL > 0; `--pairs all`
    also needs --confirm-full-run."""
    from git_affinity.cli.search import _engine, _run, _settings

    if pairs == "all" and not confirm_full_run:
        raise typer.BadParameter("the full annotation run needs --confirm-full-run")

    async def exists() -> bool:
        async with _engine(_settings()) as engine:
            return await _run_config(engine, run_name) is not None

    if _run(exists):
        typer.echo(f"run {run_name!r} exists; use `relevance judge resume`")
        raise typer.Exit(1)
    _run_judge(run_name, model, pairs, pool_run, max_cost_usd, concurrency, path)


@judge_app.command("resume")
def judge_resume(
    run_name: Annotated[str, typer.Option()],
    concurrency: Annotated[int, typer.Option(min=1, max=8)] = 2,
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Resume an interrupted or cancelled run with its recorded configuration."""
    from git_affinity.cli.search import _engine, _run, _settings

    async def cfg() -> dict[str, Any] | None:
        async with _engine(_settings()) as engine:
            return await _run_config(engine, run_name)

    config = _run(cfg)
    if config is None or config.get("kind") != "relevance_judge":
        typer.echo(f"no judging run {run_name!r}")
        raise typer.Exit(1)
    model = config["judge_config"]["model"]
    _run_judge(
        run_name,
        model,
        config["pairs"],
        config["pool_run"],
        config["max_cost_usd"],
        concurrency,
        path,
    )


@judge_app.command("cancel")
def judge_cancel(run_name: Annotated[str, typer.Option()]) -> None:
    """Ask a running judge to stop after the pairs in flight (resumable)."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.judge_runner import request_cancel

    async def go() -> None:
        async with _engine(_settings()) as engine:
            await request_cancel(engine, run_name)

    _run(go)
    typer.echo(f"cancel requested for {run_name}")


@judge_app.command("status")
def judge_status(run_name: Annotated[str, typer.Option()]) -> None:
    """Progress, spend and request outcomes of a judging run."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.db.judge_store import judge_spend
    from git_affinity.eval.judge_runner import cancel_requested, summarise_run

    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            config = await _run_config(engine, run_name)
            if config is None:
                return {"run": run_name, "exists": False}
            s = await summarise_run(engine, run_name, config["judge"])
            return s | {
                "pairs_count": config["pairs_count"],
                "cancel_requested": await cancel_requested(engine, run_name),
                "judging_budget_total_usd": settings.judge_max_cost_usd_total,
                "judging_spend_all_runs": await judge_spend(engine),
            }

    typer.echo(json.dumps(_run(go), indent=2, default=str))


@relevance_app.command("review")
def relevance_review(
    reviewer: Annotated[str, typer.Option(help="Your name; labels are stored as human:<name>")],
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 8501,
    tasks: Annotated[
        str, typer.Option(help="adjudicate (consensus queue) | pilot70 | pilot (all 140)")
    ] = "adjudicate",
    consensus_run: Annotated[str, typer.Option()] = "m41-consensus-v1",
) -> None:
    """Open the local review app (binds to 127.0.0.1 only; never deployed)."""
    import subprocess
    import sys

    from git_affinity.review import app as review_app
    from git_affinity.review.store import human_judge

    human_judge(reviewer)  # validate before starting the server
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        review_app.__file__,
        "--server.address",
        "127.0.0.1",
        "--server.port",
        str(port),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
        "--",
        "--reviewer",
        reviewer,
        "--pool-run",
        pool_run,
        "--tasks",
        tasks,
        "--consensus-run",
        consensus_run,
    ]
    typer.echo(f"review app: http://127.0.0.1:{port}  (Ctrl-C to stop; progress is saved)")
    raise typer.Exit(subprocess.call(cmd))  # noqa: S603 - fixed argv, no shell


@relevance_app.command("calibrate")
def relevance_calibrate(
    run_name: Annotated[str, typer.Option(help="Name for this calibration result")],
    human: Annotated[str, typer.Option(help="Reviewer name used in the review app")],
    judge_run: Annotated[list[str], typer.Option("--judge-run")],
) -> None:
    """Agreement of each judging run with the human's independent first grades."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.calibration import run_calibration
    from git_affinity.review.store import human_judge

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            return await run_calibration(
                engine, run_name, human_judge=human_judge(human), judge_runs=judge_run
            )

    typer.echo(json.dumps(_run(go), indent=2, default=str))


PILOT_JUDGE_RUNS = [
    "m41-judge-pilot-flashlite",
    "m41-judge-pilot-flash38",
    "m41-judge-pilot-gpt6luna",
]


@relevance_app.command("consensus")
def relevance_consensus(
    run_name: Annotated[
        str | None, typer.Option(help="Default m41-consensus-v1, or ...-<reviewer> with --human")
    ] = None,
    judge_run: Annotated[list[str] | None, typer.Option("--judge-run")] = None,
    human: Annotated[str | None, typer.Option(help="Reviewer name, once grades exist")] = None,
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Cross-model AI reference labels on the pilot pairs, the human adjudication queue
    (disagreements + a blinded audit sample) and, with --human, audit accuracy."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval import judging as J
    from git_affinity.eval.consensus import run_consensus
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import human_judge

    ds = load_dataset(path)

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            pools, _ = await _load_pool(engine, pool_run, [q.id for q in J.pilot_queries(ds)])
            name = run_name or (
                f"m41-consensus-v1-{human_judge(human).split(':')[1]}"
                if human
                else "m41-consensus-v1"
            )
            return await run_consensus(
                engine,
                name,
                query_set=ds.name,
                judge_runs=judge_run or PILOT_JUDGE_RUNS,
                categories={q.id: q.category.value for q in ds.queries},
                pairs=J.select_pilot(ds, pools),
                human_judge=human_judge(human) if human else None,
            )

    typer.echo(json.dumps(_run(go), indent=2, default=str))


@judge_app.command("adjust")
def judge_adjust(
    run_name: Annotated[str, typer.Option()],
    batch: Annotated[str, typer.Option(help="Adjustment batch id")],
    reason: Annotated[str, typer.Option()],
    evidence_file: Annotated[Path, typer.Option(exists=True, dir_okay=False)],
    approved_by: Annotated[str, typer.Option()],
    apply: Annotated[bool, typer.Option("--apply", help="Write it (default: dry run)")] = False,
) -> None:
    """Reconcile `unknown` judging spend of a run whose requests never reached the
    provider: records an append-only adjustment per ledger entry (ledger untouched).
    Only entries without tokens or a response body are eligible."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.db import judge_store as S

    evidence = json.loads(evidence_file.read_text(encoding="utf-8"))

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            before = await S.judge_spend(engine, run_name)
            if not apply:
                cands = await S.adjustment_candidates(engine, run_name)
                eligible = [c for c in cands if not c["has_response"] and c["input_tokens"] is None]
                return {
                    "dry_run": True,
                    "candidates": len(cands),
                    "eligible": len(eligible),
                    "would_release_usd": float(sum(c["counted"] for c in eligible)),
                    "spend_now": before,
                }
            out = await S.apply_adjustment(
                engine,
                run_name=run_name,
                batch=batch,
                reason=reason,
                evidence=evidence,
                approved_by=approved_by,
            )
            return out | {
                "spend_before": before,
                "spend_after": await S.judge_spend(engine, run_name),
            }

    typer.echo(json.dumps(_run(go), indent=2, default=str))


@relevance_app.command("plan")
def relevance_plan(
    human: Annotated[str | None, typer.Option(help="Reviewer name, once grades exist")] = None,
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
    out: Annotated[Path | None, typer.Option(help="Also write the JSON here")] = None,
    run_name: Annotated[
        str | None, typer.Option(help="Persist as a durable run (exported to MLflow)")
    ] = None,
) -> None:
    """Full-annotation cost projection from actual pilot usage, and an offline
    comparison of annotation strategies (with --human: against independent human
    grades). No model is called."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.annotation_plan import build_plan
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import human_judge

    ds = load_dataset(path)

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            pools, evidence = await _load_pool(engine, pool_run)
            from git_affinity.eval.relevance import load_review_flags

            plan = await build_plan(
                engine,
                ds,
                pools,
                evidence,
                human_judge=human_judge(human) if human else None,
                exclude_queries=sorted(load_review_flags()),
            )
            if run_name:
                from git_affinity.eval.annotation_plan import persist_plan

                await persist_plan(engine, run_name, plan, ds.content_sha256)
            return plan

    result = json.dumps(_run(go), indent=2, default=str)
    if out:
        out.write_text(result + "\n", encoding="utf-8")
    typer.echo(result)


@relevance_app.command("declare-assistance")
def relevance_declare_assistance(
    reviewer: Annotated[str, typer.Option()],
    tool: Annotated[str, typer.Option(help="e.g. ChatGPT")],
    use: Annotated[str, typer.Option(help="What the assistant was used for")],
    model: Annotated[str, typer.Option(help="Assistant model, if known")] = "not recorded",
) -> None:
    """Mark all of a reviewer's labels as AI-assisted human annotations. Grades, first
    grades and history are untouched; the before/after is kept in an audit run."""
    from datetime import UTC, datetime

    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.review.store import declare_assistance, human_judge

    judge = human_judge(reviewer)
    assistance = {
        "tool": tool,
        "model": model,
        "use": use,
        "declared_by": reviewer,
        "declared_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "independent_of_ai": False,
    }

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            return await declare_assistance(
                engine, judge, assistance, audit_run=f"m41-provenance-{judge.split(':')[1]}"
            )

    typer.echo(json.dumps(_run(go), indent=2))


annotate_app = typer.Typer(help="Full annotation with the approved luna_selective strategy.")
relevance_app.add_typer(annotate_app, name="annotate")
STAGE_RUNS = [
    "m41-judge-full-gpt6luna",
    "m41-judge-full-flashlite-verify",
    "m41-judge-full-flash38-third",
]


@annotate_app.command("select")
def annotate_select(
    stage: Annotated[str, typer.Option(help="flashlite | flash38")],
    out: Annotated[Path, typer.Option()],
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Pairs the next stage must judge, from the judgments that exist now (no model
    calls), with a recalculated cost and workload projection."""
    from collections import Counter

    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval import annotation as A
    from git_affinity.eval import judging as J
    from git_affinity.eval.consensus import load_votes
    from git_affinity.eval.relevance import load_dataset

    ds = load_dataset(path)
    cats = {q.id: q.category.value for q in ds.queries}

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            pools, _ = await _load_pool(engine, pool_run)
            votes = await load_votes(engine, ds.name, list(A.JUDGES))
        resolved = A.resolve_all(A.all_pairs(pools), votes, cats)
        pairs = A.select_stage(resolved, stage)
        out.write_text(json.dumps({"stage": stage, "pairs": pairs}) + "\n", encoding="utf-8")
        paths = Counter(p for _, p, _ in resolved.values())
        model = {"flashlite": "gemini-3.1-flash-lite", "flash38": "gemini-3.8-flash"}[stage]
        m = J.JUDGE_MODELS[model]
        mean_in = 1688 * len(pairs)  # pilot mean prompt tokens for both Gemini models
        out_tok = {"flashlite": 62.6, "flash38": 66.8}[stage] * len(pairs)
        return {
            "stage": stage,
            "pairs": len(pairs),
            "paths_now": dict(paths),
            "projected_stage_cost_usd": round(m.cost(mean_in, round(out_tok)), 4),
            "human_routed_so_far": sum(
                1 for g, p, _ in resolved.values() if g is None and not p.startswith("missing")
            ),
            "file": str(out),
        }

    typer.echo(json.dumps(_run(go), indent=2))


@annotate_app.command("labels")
def annotate_labels(
    run_name: Annotated[str, typer.Option()] = "m41-labels-luna-selective-v1",
    human: Annotated[str, typer.Option()] = "gautam",
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Resolve all pairs, draw the audit sample and the human queue (no model calls)."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.annotation import build_labels
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import human_judge

    ds = load_dataset(path)

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            pools, _ = await _load_pool(engine, pool_run)
            return await build_labels(
                engine, run_name, ds, pools, human_judge=human_judge(human), stage_runs=STAGE_RUNS
            )

    typer.echo(json.dumps(_run(go), indent=2, default=str))


@relevance_app.command("baselines")
def relevance_baselines(
    run_name: Annotated[str, typer.Option()],
    labels_run: Annotated[str, typer.Option()] = "m41-labels-luna-selective-v1",
    human: Annotated[str, typer.Option()] = "gautam",
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Per-source retrieval baselines on the effective labels (no search or model calls)."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.annotation import run_baselines
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import human_judge

    ds = load_dataset(path)

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            pools, _ = await _load_pool(engine, pool_run)
            return await run_baselines(
                engine, run_name, ds, pools, labels_run=labels_run, human_judge=human_judge(human)
            )

    typer.echo(json.dumps(_run(go), indent=2, default=str))


@relevance_app.command("hybrid-eval")
def relevance_hybrid_eval(
    run_name: Annotated[str, typer.Option()] = "m42-hybrid-v1",
    labels_run: Annotated[str, typer.Option()] = "m41-labels-luna-selective-v1",
    human: Annotated[str, typer.Option()] = "gautam",
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    latency_repeats: Annotated[int, typer.Option(min=1, max=5)] = 2,
    out: Annotated[Path | None, typer.Option()] = None,
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Hybrid fusion evaluation: dev grid, validation selection, test report-only, label
    sensitivity, and live latency with cached query vectors only (no paid calls)."""
    from git_affinity.cli.search import _engine, _run, _service, _settings
    from git_affinity.eval import hybrid_eval as H
    from git_affinity.eval.annotation import effective_labels
    from git_affinity.eval.consensus import load_votes
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import human_judge
    from git_affinity.search.benchmark import Recorder, environment
    from git_affinity.search.contract import SourceName
    from git_affinity.search.hybrid import FusionConfig, HybridSearch

    ds = load_dataset(path)
    settings = _settings().model_copy(update={"embed_max_cost_usd_per_run": 0.0})

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            pools, _ = await _load_pool(engine, pool_run)
            labels = await effective_labels(engine, labels_run, ds.name, human_judge(human))
            votes = await load_votes(engine, ds.name, ["llm:gpt-6-luna:medium:judge-prompt-v2"])
            luna = {k: v[0].grade for k, v in votes.items() if v}
            result = H.evaluate(ds, pools, labels, luna)
            sel = result["selected"]
            selected = FusionConfig(
                {SourceName(s): w for s, w in sel["weights"].items()},
                depths={SourceName(s): d for s, d in sel["depths"].items()},
                k=sel["k"],
                name=sel["name"],
            )
            svc, provider = _service(settings, engine, with_provider=True)
            try:
                hybrid = HybridSearch(svc)
                qs = [q for q in ds.queries if q.split in ("dev", "validation")]
                manifest = (await _run_config(engine, pool_run) or {})["manifest"]
                result["latency"] = await H.live_latency(
                    hybrid,
                    qs,
                    [*H.named_systems(), selected],
                    manifest,
                    pools,
                    repeats=latency_repeats,
                )
            finally:
                await provider.aclose()
            rec = Recorder(engine, run_name)
            await rec.start(
                {
                    "kind": "hybrid_ranking",
                    "labels_run": labels_run,
                    "pool_run": pool_run,
                    "label_status": "provisional (M4.1 effective labels; 141 pending)",
                    "protocol": "grid on dev, selection on validation among top "
                    f"{H.TOP_DEV} dev configs, test report-only",
                    "objective": H.OBJECTIVE,
                    "selected": sel,
                },
                environment(),
            )
            await rec.finish(result)
            return result

    result = _run(go)
    text_out = json.dumps(result, indent=2, default=str)
    if out:
        out.write_text(text_out + "\n", encoding="utf-8")
    typer.echo(text_out)


@relevance_app.command("routing-eval")
def relevance_routing_eval(
    run_name: Annotated[str, typer.Option()] = "m43-routing-v1",
    labels_run: Annotated[str, typer.Option()] = "m41-labels-luna-selective-v1",
    human: Annotated[str, typer.Option()] = "gautam",
    pool_run: Annotated[str, typer.Option()] = "m41-pool-v1",
    out: Annotated[Path | None, typer.Option()] = None,
    path: Annotated[Path, DATASET] = DEFAULT_DATASET,
) -> None:
    """Query-aware routing and star-prior reranking on dev/validation (test untouched)."""
    from git_affinity.cli.search import _engine, _run, _settings
    from git_affinity.eval.annotation import effective_labels
    from git_affinity.eval.hybrid_eval import evaluate_routing
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import human_judge
    from git_affinity.search.benchmark import Recorder, environment

    ds = load_dataset(path)

    async def go() -> dict[str, Any]:
        async with _engine(_settings()) as engine:
            pools, evidence = await _load_pool(engine, pool_run)
            labels = await effective_labels(engine, labels_run, ds.name, human_judge(human))
            result = evaluate_routing(ds, pools, labels, evidence)
            rec = Recorder(engine, run_name)
            await rec.start(
                {
                    "kind": "hybrid_routing",
                    "labels_run": labels_run,
                    "pool_run": pool_run,
                    "label_status": "provisional (M4.1 effective labels; 141 pending)",
                    "protocol": "dev ranks, validation decides (adopt only if the paired "
                    "95% CI for nDCG@10 vs semantic is above 0); test not used",
                },
                environment(),
            )
            await rec.finish(result)
            return result

    text_out = json.dumps(_run(go), indent=2, default=str)
    if out:
        out.write_text(text_out + "\n", encoding="utf-8")
    typer.echo(text_out)
