"""M13. Collect public star histories once, then evaluate locally without model calls."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import text

from git_affinity.cli.search import _engine, _settings
from git_affinity.errors import GitAffinityError
from git_affinity.eval.recommend_eval import (
    CATALOG_FROM,
    CATALOG_PARAMS,
    K,
    metrics,
    sample_users,
    split,
)
from git_affinity.github.client import GitHubClient
from git_affinity.recommend import engine as E
from git_affinity.recommend import profile as P

ROOT = Path("reports/m13")
SEEDS = 100
PER_SEED = 16
MAX_REQUESTS = 3000


async def collect(root: Path) -> None:
    """Keep only repository ids and event times locally. Never save account names."""
    if (root / "sample.jsonl").exists():
        raise FileExistsError(f"A sample already exists in {root}")
    settings = _settings().model_copy(
        update={
            "ingest_max_requests": MAX_REQUESTS,
            "github_max_retries": 2,
            "github_max_rate_limit_wait_seconds": 60,
        }
    )
    async with GitHubClient(settings) as gh:
        async with _engine(settings) as engine:
            users = await sample_users(engine, gh, seeds=SEEDS, per_seed=PER_SEED, seed=13)
        print("sampled", len(users), flush=True)
        gate = asyncio.Semaphore(4)

        async def history(login: str, seed: int) -> dict[str, Any]:
            stars: dict[int, str] = {}
            async with gate:
                try:
                    for page in range(1, 4):
                        rows, more = await gh.list_user_starred(login, page=page)
                        for when, repo in rows:
                            if when and not repo.private and repo.id != seed:
                                stars[repo.id] = when.isoformat()
                        if not more:
                            break
                except GitAffinityError:
                    return {"failed": True}
            return {"seed": seed, "truncated": more, "stars": list(stars.items())}

        with (root / "sample.jsonl").open("x") as stream:
            for i in range(0, len(users), 40):
                batch = await asyncio.gather(*(history(*user) for user in users[i : i + 40]))
                for row in batch:
                    stream.write(json.dumps(row) + "\n")
                stream.flush()
                print(i + len(batch), gh.stats.requests, flush=True)
        (root / "collection.json").write_text(
            json.dumps({"requests": gh.stats.requests, "sampled": len(users)})
        )


async def snapshot(root: Path) -> None:
    """Freeze the searchable population and existing external cache in one read."""
    if (root / "vectors.npz").exists():
        raise FileExistsError(f"A snapshot already exists in {root}")
    # CATALOG_FROM uses only fixed production SQL fragments.
    sql = text(
        "SELECT r.github_id, coalesce(r.stargazers_count,0), vector_send(e.embedding) "  # noqa: S608
        f"{CATALOG_FROM}"
        "UNION ALL SELECT e.external_repository_id, NULL, vector_send(e.embedding) "
        "FROM embedding_index_entries e WHERE e.subject_kind='external' AND e.is_active "
        "AND e.space_key=:space_key AND e.builder_version=:builder_version "
        "AND e.representation=:representation ORDER BY 1"
    )
    async with _engine(_settings()) as engine, engine.connect() as conn:
        rows = (await conn.execute(sql, CATALOG_PARAMS)).all()
    ids = np.array([r[0] for r in rows], dtype=np.int64)
    stars = np.array([r[1] if r[1] is not None else -1 for r in rows], dtype=np.int64)
    # pgvector binary format starts with two 16-bit header fields, then big-endian floats.
    vectors = np.vstack([np.frombuffer(r[2], dtype=">f4", offset=4) for r in rows])
    print(
        "catalogue, external, unique, shape",
        sum(stars >= 0),
        sum(stars < 0),
        len(set(ids)),
        vectors.shape,
    )
    with (root / "vectors.npz").open("xb") as stream:
        np.savez(stream, ids=ids, stars=stars, vectors=vectors)


def fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paired(rows: list[dict[str, Any]], system: str, baseline: str) -> dict[str, Any]:
    """Paired bootstrap over fork seeds. Keep all users from each sampled seed together."""
    groups: dict[int, list[float]] = {}
    for row in rows:
        delta = row[system]["recall@20"] - row[baseline]["recall@20"]
        groups.setdefault(row["seed"], []).append(delta)
    counts = np.array([len(group) for group in groups.values()])
    totals = np.array([sum(group) for group in groups.values()])
    deltas = [v for group in groups.values() for v in group]
    interval = None
    if len(groups) > 1:
        rng = np.random.default_rng(13)
        draw = rng.integers(len(groups), size=(5000, len(groups)))
        means = totals[draw].sum(axis=1) / counts[draw].sum(axis=1)
        interval = np.quantile(means, [0.025, 0.975]).round(4).tolist()
    return {
        "mean_delta": round(statistics.mean(deltas), 4),
        "ci95": interval,
        "wins": sum(d > 0 for d in deltas),
        "ties": deltas.count(0),
        "losses": sum(d < 0 for d in deltas),
    }


SYSTEMS = ("popularity", "centroid", "recency", "recency_cached")


def summarize(rows: list[dict[str, Any]], size: int) -> dict[str, Any]:
    if not rows:
        return {"users": 0}
    result: dict[str, Any] = {
        "users": len(rows),
        "fork_seeds": len({row["seed"] for row in rows}),
        "targets": sum(row["targets"] for row in rows),
        "median_targets": statistics.median(row["targets"] for row in rows),
        "users_with_cached_external": sum(row["external"] > 0 for row in rows),
        "truncated_histories": sum(row["truncated"] for row in rows),
    }
    systems = {}
    for name in SYSTEMS:
        unique = set().union(*(row["rankings"][name] for row in rows))
        # Count target hits beyond the popularity list after the same exclusions.
        hits = [set(row["rankings"][name]) & row["held"] for row in rows]
        systems[name] = {
            "target_hits": sum(map(len, hits)),
            "hits_outside_popular_20": sum(
                len(hit.difference(row["rankings"]["popularity"]))
                for hit, row in zip(hits, rows, strict=True)
            ),
            **{
                key: round(statistics.mean(row[name][key] for row in rows), 4)
                for key in rows[0][name]
            },
            "users_served": sum(bool(row["rankings"][name]) for row in rows),
            "unique_repos": len(unique),
            "catalog_coverage": round(len(unique) / size, 4),
        }
    result["systems"] = systems
    result["paired_recall@20"] = {
        f"{a}_minus_{b}": paired(rows, a, b)
        for a, b in [
            ("recency", "popularity"),
            ("recency", "centroid"),
            ("recency_cached", "recency"),
            ("recency_cached", "popularity"),
        ]
    }
    return result


def score(root: Path, *, original: Path | None = None) -> dict[str, Any]:
    """Exact cosine replay. Inputs contain no saved preferences or account handles."""
    collection = json.loads((root / "collection.json").read_text())
    histories = [json.loads(line) for line in (root / "sample.jsonl").read_text().splitlines()]
    if len(histories) != collection["sampled"]:
        raise ValueError("Incomplete collection")
    with np.load(root / "vectors.npz") as data:
        ids, stars, vectors = data["ids"], data["stars"], data["vectors"]
    if not np.any(stars >= 0) or not np.all(np.isfinite(vectors)):
        raise ValueError("Invalid catalogue snapshot")
    mask = stars >= 0
    candidates = ids[mask]
    catalog = set(candidates.tolist())
    if len(catalog) != len(candidates):
        raise ValueError("Duplicate catalogue entries")
    # A separate target universe freezes both the original temporal cutoffs
    # and cohort membership. Ranking and available evidence use the new snapshot.
    target_catalog = catalog
    if original is not None:
        with np.load(original) as baseline:
            target_catalog = set(baseline["ids"][baseline["stars"] >= 0].tolist())
    lookup = {int(i): v.tolist() for i, v in zip(ids[~mask], vectors[~mask], strict=True)}
    # A repository previously cached as external may since have entered the catalogue.
    lookup.update({int(i): v.tolist() for i, v in zip(candidates, vectors[mask], strict=True)})
    matrix = vectors[mask].astype(np.float64)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError("Zero catalogue vector")
    matrix /= norms
    popular = np.lexsort((candidates, -stars[mask]))
    rows = []
    latest = []
    observed = covered = 0
    failures = 0
    for history in histories:
        if history.get("failed"):
            failures += 1
            continue
        seed = history["seed"]
        refs = [P.RepoRef(i, "", "starred", at) for i, at in history["stars"] if i != seed]
        observed += len(refs)
        covered += sum(r.github_id in catalog for r in refs)
        if refs:
            last = max(r.at for r in refs if r.at)
            latest.append(any(r.github_id in catalog and r.at == last for r in refs))
        case = split(P.Activity(None, refs), target_catalog, seed, 0.25, 1)
        if case is None:
            continue
        train, targets = case
        exclude = {seed, *(r.github_id for r in train.items)}
        prior = [(r, lookup[r.github_id]) for r in train.items if r.github_id in lookup]
        cat = [item for item in prior if item[0].github_id in catalog]
        cutoff = min(r.when for r in refs if r.github_id in targets and r.when)
        rankings: dict[str, list[int]] = {}
        row = {
            "seed": seed,
            "targets": len(targets),
            "held": targets,
            "catalog_stars": sum(r.github_id in target_catalog for r in train.items) + len(targets),
            "external": len(prior) - len(cat),
            "truncated": history["truncated"],
            "rankings": rankings,
        }
        for name in SYSTEMS:
            if name == "popularity":
                order = popular
            else:
                items = prior if name == "recency_cached" else cat
                strategy = "centroid" if name == "centroid" else E.DEFAULT_STRATEGY
                query = E.pool(items, strategy, now=cutoff)
                order = (
                    popular[:0] if query is None else np.lexsort((candidates, -(matrix @ query)))
                )
            ranked = []
            for j in order:
                rid = int(candidates[j])
                if rid not in exclude:
                    ranked.append(rid)
                    if len(ranked) == K:
                        break
            rankings[name] = ranked
            row[name] = metrics(ranked, targets)
        rows.append(row)
    cohorts = {
        "three_or_more": [r for r in rows if r["catalog_stars"] >= 3],
        "two": [r for r in rows if r["catalog_stars"] == 2],
        "one": [r for r in rows if r["catalog_stars"] == 1],
        "one_with_external": [r for r in rows if r["catalog_stars"] == 1 and r["external"]],
        "three_or_more_with_external": [
            r for r in rows if r["catalog_stars"] >= 3 and r["external"]
        ],
        "three_or_more_complete": [
            r for r in rows if r["catalog_stars"] >= 3 and not r["truncated"]
        ],
    }
    return {
        **({"original_vectors_sha256": fingerprint(original)} if original else {}),
        "protocol": "m13-stars-v1",
        "seed": 13,
        "seed_repos_requested": SEEDS,
        "per_seed": PER_SEED,
        "github_requests": collection["requests"],
        "sampled": len(histories),
        "failed": failures,
        "with_dated_stars": len(latest),
        "latest_star_in_catalog": sum(latest),
        "observed_stars": observed,
        "stars_in_catalog": covered,
        "with_catalog_stars": len(rows),
        "catalog_size": len(catalog),
        "external_vectors": len(lookup) - len(catalog),
        "input_sha256": {
            name: fingerprint(root / name) for name in ("sample.jsonl", "vectors.npz")
        },
        "cohorts": {name: summarize(group, len(catalog)) for name, group in cohorts.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["snapshot", "collect", "score"])
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="Local directory for private evaluation inputs"
    )
    parser.add_argument(
        "--original", type=Path, help="Freeze score targets and cohorts using this vectors.npz"
    )
    args = parser.parse_args()
    if args.step == "score":
        print(json.dumps(score(args.root, original=args.original), indent=2))
    else:
        args.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        asyncio.run(snapshot(args.root) if args.step == "snapshot" else collect(args.root))
