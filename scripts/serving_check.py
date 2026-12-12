"""One bounded API burst using public metadata and keyword search only."""

import asyncio
import json
import sys
import time
from collections import Counter

import httpx


async def check(base: str) -> int:
    paths = [
        "/api/stats",
        "/api/popular?limit=2",
        "/api/search?q=voice%20agents&mode=keyword&limit=3",
    ]
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        # Establish a connection before timing the burst.
        (await client.get("/api/health")).raise_for_status()

        async def one(path: str) -> tuple[int, int]:
            start = time.perf_counter()
            resp = await client.get(path)
            elapsed = round((time.perf_counter() - start) * 1000)
            if resp.status_code == 200:
                body = resp.json()
                if not body.get("repositories" if path == "/api/stats" else "results"):
                    raise ValueError(f"Empty response from {path}")
            return resp.status_code, elapsed

        results = await asyncio.gather(*(one(path) for path in paths * 4))
    times = sorted(ms for _, ms in results)
    codes = Counter(code for code, _ in results)
    print(json.dumps(dict(status=codes, median_ms=(times[5] + times[6]) / 2, max_ms=max(times))))
    return int(codes[200] != len(results))


if __name__ == "__main__":
    sys.exit(asyncio.run(check(sys.argv[1])))
