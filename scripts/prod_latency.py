"""Production latency of /api/search per mode, on dev+validation queries (their query
vectors are cached, so no embedding cost). Paced under the public rate limit.

    uv run python scripts/prod_latency.py https://<service> > out.json
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

MODES = ("semantic", "hybrid", "keyword")
PACE_S = 2.2  # 30 requests/minute per client limit


def main(base: str) -> None:
    ds = json.loads(Path("eval_data/relevance-v1.json").read_text())
    queries = [q["text"] for q in ds["queries"] if q["split"] in ("dev", "validation")]
    out: dict[str, dict[str, list[float]]] = {m: {"server": [], "client": []} for m in MODES}
    errors: dict[str, int] = dict.fromkeys(MODES, 0)
    with httpx.Client(base_url=base, timeout=30) as c:
        c.get("/api/search", params={"q": queries[0], "mode": "hybrid"})  # warm the instance
        for q in queries:
            for m in MODES:
                time.sleep(PACE_S)
                t0 = time.perf_counter()
                r = c.get("/api/search", params={"q": q, "mode": m, "limit": 12})
                client_ms = (time.perf_counter() - t0) * 1000
                if r.status_code != 200:
                    errors[m] += 1
                    continue
                out[m]["server"].append(float(r.json()["latency_ms"]))
                out[m]["client"].append(client_ms)

    def pct(xs: list[float], p: float) -> float:
        xs = sorted(xs)
        return round(xs[int(p * (len(xs) - 1))], 1) if xs else float("nan")

    print(
        json.dumps(
            {
                m: {
                    "requests": len(v["server"]),
                    "errors": errors[m],
                    "server_p50_ms": pct(v["server"], 0.5),
                    "server_p95_ms": pct(v["server"], 0.95),
                    "client_p50_ms": pct(v["client"], 0.5),
                    "client_p95_ms": pct(v["client"], 0.95),
                }
                for m, v in out.items()
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main(sys.argv[1])
