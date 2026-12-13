"""Single operator-gated beta burst. Read-only paths, no retries or generated queries."""

import argparse
import asyncio
import json
import math
import time
from collections import Counter
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

BASE = "https://git-affinity-765180907510.asia-southeast1.run.app"
STAGES = (1, 5, 10, 20, 50)
QUERY = "/api/search?q=voice%20agents&limit=3"


async def check(n: int) -> None:
    """Run a single stage. Inspect logs and spend before advancing."""
    async with httpx.AsyncClient(base_url=BASE, timeout=10, trust_env=False) as client:
        (await client.get("/api/ready")).raise_for_status()
        initial = (await client.get(QUERY)).raise_for_status().json()
        if initial["mode"] != "semantic" or initial["query_embedded"] or not initial["next_cursor"]:
            raise RuntimeError("Stop: cached semantic page unavailable")
        paths = [
            QUERY,
            QUERY + "&mode=keyword&stars_min=10",
            QUERY + "&cursor=" + quote(initial["next_cursor"], safe=""),
            "/api/similar?repo=expo%2Fexpo&limit=3",
            "/api/popular?language=Python&limit=3",
        ]
        # Keep the 50-way mixed burst below the 30/minute per-client allowance.
        work = [paths[i % len(paths)] for i in range(min(n, 24))]
        work.extend(["/api/stats" if i % 2 else "/api/health" for i in range(n - len(work))])

        async def fetch(path: str) -> tuple[int, float, bool]:
            start = time.perf_counter()
            try:
                response = await client.get(path)
                body = response.json()
                ok = response.status_code == 200 and not body.get("query_embedded")
                if path in paths:
                    ok = ok and bool(body.get("results"))
                if path in (paths[0], paths[2]):
                    ok = ok and body.get("mode") == "semantic"
                if path == paths[2]:
                    ok = ok and not {r["id"] for r in initial["results"]}.intersection(
                        r["id"] for r in body.get("results", [])
                    )
                if path == paths[1]:
                    ok = ok and all(r["stars"] >= 10 for r in body.get("results", []))
                code = response.status_code
            except (httpx.HTTPError, ValueError):
                code, ok = 0, False
            return code, 1000 * (time.perf_counter() - start), ok

        now = datetime.now(UTC)
        started = time.perf_counter()
        rows = await asyncio.gather(*(fetch(path) for path in work))
        duration = time.perf_counter() - started
        times = sorted(r[1] for r in rows)
        pct = {f"p{p}": round(times[math.ceil(n * p / 100) - 1], 1) for p in (50, 95, 99)}
        failed = sum(not r[2] for r in rows)
        print(
            json.dumps(
                dict(
                    utc=now.isoformat(),
                    n=n,
                    rps=round(n / duration, 2),
                    ms=pct,
                    statuses=Counter(r[0] for r in rows),
                    failed=failed,
                )
            ),
            flush=True,
        )
        if failed or pct["p95"] > 5000 or times[-1] > 8000:
            raise SystemExit("Abort: error, throttle, paid request, or latency threshold")
        (await client.get("/api/ready")).raise_for_status()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=int, choices=STAGES)
    parser.add_argument("--verified-cache-and-headroom", action="store_true", required=True)
    asyncio.run(check(parser.parse_args().stage))
