"""M3 production validation of the four search sources against the full catalogue.

Runs each case through the real `SearchService` against the configured database and
checks the result against the catalogue itself (filters are re-checked on the returned
repository cards). Writes a JSON report; exits non-zero if any check fails.

    uv run python scripts/m3_validate.py --output reports/m3-validation.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import text

from git_affinity.cli.search import _engine, _newest_manifest, _service, _settings
from git_affinity.search.contract import SourceName, SourceStatus
from git_affinity.search.filters import SearchFilters

ALL = [SourceName.SEMANTIC, SourceName.LEXICAL, SourceName.EXACT_NAME, SourceName.FUZZY_NAME]
NO_SEM = [SourceName.LEXICAL, SourceName.EXACT_NAME, SourceName.FUZZY_NAME]


class Report:
    def __init__(self) -> None:
        self.cases: list[dict[str, Any]] = []

    def check(self, case: str, ok: bool, **detail: Any) -> None:
        self.cases.append({"case": case, "ok": bool(ok), **detail})
        print(f"{'PASS' if ok else 'FAIL'} {case} {json.dumps(detail, default=str)[:300]}")


def summary(resp: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, page in resp.sources.items():
        out[name.value] = {
            "status": page.status.value,
            "served_by": page.served_by.value if page.served_by else None,
            "hits": len(page.hits),
            "top": [resp.repositories[h.repository_id].full_name for h in page.hits[:3]],
        }
    return out


def cards(resp: Any, source: SourceName) -> list[Any]:
    return [resp.repositories[h.repository_id] for h in resp.sources[source].hits]


async def main() -> dict[str, Any]:
    settings = _settings()
    rep = Report()
    async with _engine(settings) as engine:
        svc, provider = _service(settings, engine, with_provider=True)
        manifest = await _newest_manifest(engine)
        async with engine.connect() as conn:
            real = (
                await conn.execute(
                    text(
                        "SELECT full_name, name FROM repositories "
                        "WHERE eligibility_status = 'eligible' AND full_name = 'livekit/agents'"
                    )
                )
            ).one()
            languages = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT primary_language, count(*) FROM repositories "
                            "WHERE eligibility_status = 'eligible' AND primary_language IN "
                            "('C++','C#','Go','Rust','JavaScript','TypeScript') "
                            "GROUP BY primary_language"
                        )
                    )
                ).all()
            )

        async def search(q: str, **kw: Any) -> Any:
            kw.setdefault("sources", ALL)
            kw.setdefault("cache_only", False)
            filters = kw.pop("filters", SearchFilters())
            filters = filters.model_copy(update={"in_manifest": manifest})
            return await svc.search(q, filters=filters, **kw)

        try:
            # 1. All four sources on the full catalogue.
            r = await search("real-time voice agent framework")
            s = summary(r)
            rep.check(
                "four_sources_ok",
                all(s[x.value]["status"] in ("ok", "not_name_like") for x in ALL)
                and s["semantic"]["hits"] == 20  # default limit
                and s["lexical"]["hits"] > 0,
                sources=s,
            )
            r = await search(real.full_name)
            top = cards(r, SourceName.EXACT_NAME)
            rep.check(
                "exact_full_name",
                bool(top) and top[0].full_name == real.full_name,
                sources=summary(r),
            )
            r = await search(real.name)
            names = [c.full_name for c in cards(r, SourceName.EXACT_NAME)]
            rep.check("exact_bare_name", real.full_name in names, hits=len(names), names=names[:5])
            r = await search("livekit agnets", sources=[SourceName.FUZZY_NAME])
            names = [c.full_name for c in cards(r, SourceName.FUZZY_NAME)]
            rep.check("fuzzy_typo", real.full_name in names[:10], top=names[:5])

            # 2. Metadata filters, re-checked on the returned cards.
            for label, f, pred in (
                (
                    "language_go",
                    SearchFilters(languages=["Go"]),
                    lambda c: c.primary_language == "Go",
                ),
                (
                    "stars_ge_1000",
                    SearchFilters(stars_min=1000),
                    lambda c: c.stargazers_count >= 1000,
                ),
                (
                    "rust_and_stars_ge_100",
                    SearchFilters(languages=["Rust"], stars_min=100),
                    lambda c: c.primary_language == "Rust" and c.stargazers_count >= 100,
                ),
            ):
                r = await search("command line tool", filters=f, limit=50)
                bad = {x.value: [c.full_name for c in cards(r, x) if not pred(c)] for x in ALL}
                rep.check(
                    f"filter_{label}",
                    not any(bad.values()) and len(r.sources[SourceName.SEMANTIC].hits) > 0,
                    violations=bad,
                    sources=summary(r),
                )

            # 3. Result limits.
            for n in (1, 100):
                r = await search(
                    "database", limit=n, sources=[SourceName.SEMANTIC, SourceName.LEXICAL]
                )
                counts = {x.value: len(p.hits) for x, p in r.sources.items()}
                rep.check(
                    f"limit_{n}",
                    all(c <= n for c in counts.values()) and counts["semantic"] == n,
                    counts=counts,
                )
            for n in (0, 101):
                try:
                    await search("database", limit=n)
                    rep.check(f"limit_{n}_rejected", False)
                except ValueError as exc:
                    rep.check(f"limit_{n}_rejected", True, error=str(exc))

            # 4. Empty and whitespace-only queries.
            for q in ("", "   ", "\t\n"):
                try:
                    r = await search(q)
                    rep.check(f"empty_query_{q!r}_rejected", False, sources=summary(r))
                except ValueError as exc:
                    rep.check(
                        f"empty_query_{q!r}_rejected", "non-whitespace" in str(exc), error=str(exc)
                    )

            # 5. Nonexistent repositories.
            for q in ("zzqx-no-such-org/qqvv-no-such-repo", "qqvvzzxx"):
                r = await search(q, sources=[SourceName.EXACT_NAME, SourceName.FUZZY_NAME])
                rep.check(
                    f"nonexistent_{q}",
                    not r.sources[SourceName.EXACT_NAME].hits,
                    sources=summary(r),
                )

            # 6. Programming-language names as queries (all sources) and as filters.
            for q in ("C++", "C#", ".NET", "Go", "Rust", "Node.js", "K8s"):
                r = await search(q, limit=10)
                s = summary(r)
                rep.check(
                    f"language_query_{q}",
                    all(v["status"] not in ("error",) for v in s.values())
                    and s["semantic"]["hits"] > 0,
                    sources=s,
                )
            for lang in ("C++", "C#", "Go", "Rust"):
                r = await search("library", filters=SearchFilters(languages=[lang]), limit=20)
                got = {c.primary_language for x in ALL for c in cards(r, x)}
                rep.check(
                    f"language_filter_{lang}",
                    got <= {lang} and (lang not in languages or bool(got)),
                    eligible_in_language=languages.get(lang, 0),
                    languages_returned=sorted(got),
                )
            r = await search("library", filters=SearchFilters(languages=["c++"]), limit=10)
            got = {c.primary_language for x in ALL for c in cards(r, x)}
            rep.check("language_filter_case_c++", got <= {"C++"}, languages_returned=sorted(got))

            # 7. Hostile / unusual input.
            for q in ("'; DROP TABLE repositories; --", "日本語 テキスト", "%_\\", "a" * 500):
                r = await search(q, limit=5)
                rep.check(
                    f"unusual_input_{q[:20]!r}",
                    all(p.status is not SourceStatus.UNAVAILABLE for p in r.sources.values()),
                    sources=summary(r),
                )
        finally:
            await provider.aclose()

    failed = [c["case"] for c in rep.cases if not c["ok"]]
    print(f"{len(rep.cases) - len(failed)}/{len(rep.cases)} passed; failed={failed}")
    return {
        "manifest": manifest,
        "passed": len(rep.cases) - len(failed),
        "failed": failed,
        "cases": rep.cases,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path, default=Path("reports/m3-validation.json"))
    out: Path = ap.parse_args().output
    result = asyncio.run(main())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str))
    sys.exit(1 if result["failed"] else 0)
