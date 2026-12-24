"""Personalized and similar-repository recommendations (M6).

- User vector: weighted mean of L2-normalised repository vectors, re-normalised.
  Strategies (compared in the evaluation): `centroid` (all equal), `weighted`
  (starred 1.0, owned 0.5), `weighted_recency` (+ half-life decay on starred_at /
  pushed_at). Cold-start / explicit interests are a query vector; with a profile they
  are blended in (0.7 profile, 0.3 interests).
- Candidates: the existing semantic source (pgvector HNSW, production filters) with
  the user vector; repositories the user starred or owns are excluded; at most
  `org_cap` results per organization (optional diversity; off by default because it
  lowered recall in the M6 evaluation).
- Explanations come only from actual signals: the profile repositories most similar
  to the candidate (cosine of the stored vectors), topics shared with the profile,
  and language overlap.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from git_affinity.recommend.profile import Activity, RepoRef, catalog_vectors
from git_affinity.search.contract import SourceName
from git_affinity.search.filters import SearchFilters

STRATEGIES: Final[dict[str, dict[str, float | None]]] = {
    "centroid": {"starred": 1.0, "owned": 1.0, "half_life_days": None},
    "weighted": {"starred": 1.0, "owned": 0.5, "half_life_days": None},
    "weighted_recency": {"starred": 1.0, "owned": 0.5, "half_life_days": 365.0},
}
DEFAULT_STRATEGY: Final = "weighted_recency"
INTEREST_BLEND: Final = 0.3
ORG_CAP: Final = 2  # evaluated in M6; hurt recall, so off by default (DEFAULT_ORG_CAP)
DEFAULT_ORG_CAP: Final[int | None] = None
MAX_FETCH: Final = 100
FEEDBACK_POS_WEIGHT: Final = 0.08
FEEDBACK_NEG_WEIGHT: Final = 0.10
FEEDBACK_DELTA_MIN: Final = -0.12
FEEDBACK_DELTA_MAX: Final = 0.08
CONTRIB_POLICY_V21: Final = "m22-contribution-policy-v2.1"
_REPO: Final = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:github\.com/)?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)


def parse_repo(value: str) -> tuple[str, str] | None:
    m = _REPO.match(value.strip())
    return (m.group(1), m.group(2)) if m else None


def _unit(v: Sequence[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def item_weight(ref: RepoRef, strategy: str, now: datetime) -> float:
    s = STRATEGIES[strategy]
    w = float(s[ref.relation] or 0.0)
    hl = s["half_life_days"]
    when = ref.when
    if hl and when is not None:
        age = max(0.0, (now - when).total_seconds() / 86400)
        w *= 0.5 ** (age / hl)
    return w


def pool(
    items: Sequence[tuple[RepoRef, Sequence[float]]], strategy: str, now: datetime | None = None
) -> list[float] | None:
    now = now or datetime.now(UTC)
    acc: list[float] | None = None
    total = 0.0
    for ref, vec in items:
        w = item_weight(ref, strategy, now)
        if w <= 0:
            continue
        u = _unit(vec)
        acc = (
            [w * x for x in u] if acc is None else [a + w * x for a, x in zip(acc, u, strict=True)]
        )
        total += w
    return _unit(acc) if acc is not None and total > 0 else None


def blend(profile: list[float] | None, interest: list[float] | None) -> list[float] | None:
    if profile is None or interest is None:
        return profile or interest
    a, b = _unit(profile), _unit(interest)
    return _unit([(1 - INTEREST_BLEND) * x + INTEREST_BLEND * y for x, y in zip(a, b, strict=True)])


def interest_text(
    interests: str | None, languages: Sequence[str], topics: Sequence[str]
) -> str | None:
    parts = [interests.strip()] if interests and interests.strip() else []
    if topics:
        parts.append("Topics: " + ", ".join(topics))
    if languages:
        parts.append("Language: " + ", ".join(languages))
    return "\n".join(parts) or None


@dataclass
class Rec:
    repository_id: int
    score: float
    card: Any
    explanation: dict[str, Any] = field(default_factory=dict)
    contribution_policy: dict[str, Any] | None = None
    feedback_action: str | None = None
    section: str | None = None


def feedback_delta(
    candidate_vector: Sequence[float] | None,
    positive_vectors: Sequence[Sequence[float]],
    negative_vectors: Sequence[Sequence[float]],
) -> float:
    """Bounded per-user adjustment from Interested / Not interested repo vectors.

    Strictly clamped to [-0.12, +0.08]; returns 0.0 without vectors.
    """
    if candidate_vector is None or (not positive_vectors and not negative_vectors):
        return 0.0
    cv = _unit(candidate_vector)
    pos = (
        sum(max(0.0, _dot(cv, _unit(v))) for v in positive_vectors) / len(positive_vectors)
        if positive_vectors
        else 0.0
    )
    neg = (
        sum(max(0.0, _dot(cv, _unit(v))) for v in negative_vectors) / len(negative_vectors)
        if negative_vectors
        else 0.0
    )
    raw = FEEDBACK_POS_WEIGHT * pos - FEEDBACK_NEG_WEIGHT * neg
    return max(FEEDBACK_DELTA_MIN, min(FEEDBACK_DELTA_MAX, raw))


def eligibility_filters(
    base: SearchFilters | None,
    *,
    policy: str = "off",
    contrib_policy_version: str = "m20",
    contrib_only_open: bool = False,
    stars_max_override: int | None = None,
    now: datetime | None = None,
) -> SearchFilters | None:
    """Apply M22 stars>=30 recommendation eligibility without touching general search."""
    if policy != "stars30" and not contrib_only_open and stars_max_override is None:
        return base
    ref_now = now or datetime.now(UTC)
    data = base.model_dump(exclude_none=True) if base is not None else {}
    if policy == "stars30":
        data["stars_min"] = max(30, int(data.get("stars_min") or 0))
        data["forks_min"] = max(2, int(data.get("forks_min") or 0))
        data["min_age_days"] = max(30, int(data.get("min_age_days") or 0))
        data["require_language"] = True
        data["exclude_example_names"] = True
        pushed_floor = ref_now - timedelta(days=365)
        cur_pushed = data.get("pushed_from")
        if cur_pushed is None or cur_pushed < pushed_floor:
            data["pushed_from"] = pushed_floor
        if contrib_policy_version == "v2.1":
            data["contrib_policy_version"] = CONTRIB_POLICY_V21
            data["contrib_statuses"] = ["open"] if contrib_only_open else ["open", "unknown"]
    elif contrib_only_open and contrib_policy_version == "v2.1":
        data["contrib_policy_version"] = CONTRIB_POLICY_V21
        data["contrib_statuses"] = ["open"]
    if stars_max_override is not None:
        cur_max = data.get("stars_max")
        data["stars_max"] = (
            stars_max_override if cur_max is None else min(int(cur_max), stars_max_override)
        )
    return SearchFilters.model_validate(data)


async def retrieve(
    service: Any,
    vector: list[float],
    *,
    exclude: set[int],
    filters: SearchFilters | None,
    limit: int,
    org_cap: int | None = ORG_CAP,
    label: str = "recommendation",
    dismissed_topics: Sequence[str] = (),
    feedback_pos_vectors: Sequence[Sequence[float]] = (),
    feedback_neg_vectors: Sequence[Sequence[float]] = (),
    candidate_vectors: Mapping[int, Sequence[float]] | None = None,
) -> list[Rec]:
    want = min(MAX_FETCH, limit * 3 + len(exclude))
    resp = await service.search(
        label, sources=[SourceName.SEMANTIC], limit=want, filters=filters, vector=vector
    )
    page = resp.sources[SourceName.SEMANTIC]
    out: list[Rec] = []
    per_org: Counter[str] = Counter()
    dismissed = {t.strip().casefold() for t in dismissed_topics if t and t.strip()}
    hits = list(page.hits)
    if candidate_vectors and (feedback_pos_vectors or feedback_neg_vectors):
        hits = sorted(
            hits,
            key=lambda h: (
                -(
                    h.score
                    + feedback_delta(
                        candidate_vectors.get(h.repository_id),
                        feedback_pos_vectors,
                        feedback_neg_vectors,
                    )
                ),
                h.repository_id,
            ),
        )
    for h in hits:
        if h.repository_id in exclude:
            continue
        card = resp.repositories[h.repository_id]
        if dismissed and any(t.casefold() in dismissed for t in (card.topics or ())):
            continue
        org = card.full_name.split("/", 1)[0].lower()
        if org_cap is not None and per_org[org] >= org_cap:
            continue
        per_org[org] += 1
        out.append(Rec(h.repository_id, h.score, card))
        if len(out) >= limit:
            break
    return out


def explain(
    rec: Rec,
    rec_vector: Sequence[float] | None,
    profile: Sequence[tuple[RepoRef, Sequence[float]]],
    *,
    source: RepoRef | None = None,
    preferred_languages: Sequence[str] = (),
    preferred_topics: Sequence[str] = (),
    from_metadata: bool = False,
) -> dict[str, Any]:
    """Deterministic explanation from stored vectors and metadata."""
    card = rec.card
    topics = set(card.topics or ())
    similar: list[dict[str, Any]] = []
    if rec_vector is not None and profile:
        rv = _unit(rec_vector)
        scored = sorted(
            ((round(_dot(rv, _unit(v)), 3), ref) for ref, v in profile),
            key=lambda x: (-x[0], x[1].full_name),
        )[:2]
        similar = [
            {"full_name": r.full_name, "relation": r.relation, "similarity": s} for s, r in scored
        ]
    refs = [r for r, _ in profile] if source is None else [source]
    topic_counts = Counter(t for r in refs for t in r.topics)
    shared = sorted(topics & set(topic_counts), key=lambda t: (-topic_counts[t], t))[:3]
    langs = Counter(r.language for r in refs if r.language)
    language_match = bool(card.primary_language) and card.primary_language in {
        lang for lang, _ in langs.most_common(3)
    }
    parts: list[str] = []
    if source is not None:
        parts.append(f"Semantically close to {source.full_name}")
        if card.full_name.split("/")[0].lower() == source.full_name.split("/")[0].lower():
            parts.append("same organization")
    elif similar:
        verb = {"starred": "you starred", "owned": "you own"}
        names = " and ".join(f"{s['full_name']} ({verb[s['relation']]})" for s in similar)
        parts.append(f"Similar to {names}")
    preferred = {t.casefold() for t in preferred_topics}
    matched = [t for t in card.topics or () if t.casefold() in preferred][:3]
    shared = list(dict.fromkeys([*matched, *shared]))[:3]
    overlap = [t for t in shared if t not in matched]
    if overlap:
        parts.append("shares topics " + ", ".join(overlap))
    if matched:
        parts.append("matches your chosen topics " + ", ".join(matched))
    if language_match:
        n = langs[card.primary_language]
        parts.append(
            f"written in {card.primary_language}"
            + (f", like {n} of your repositories" if source is None else "")
        )
    if (
        card.primary_language
        and not language_match
        and any(lang.casefold() == card.primary_language.casefold() for lang in preferred_languages)
    ):
        language_match = True
        parts.append(f"written in {card.primary_language}, one of your chosen languages")
    if not parts:
        if from_metadata:
            parts.append("Based on the languages, topics and descriptions in your GitHub activity")
        else:
            parts.append("Matches your described interests")
    parts[0] = parts[0][0].upper() + parts[0][1:]
    return {
        "text": "; ".join(parts) + ".",
        "similar_to": similar,
        "shared_topics": shared,
        "language_match": language_match,
    }


# --- orchestration --------------------------------------------------------------------


@dataclass
class ProfileResult:
    vector: list[float] | None
    used: list[tuple[RepoRef, list[float]]]
    stats: dict[str, Any]
    notes: list[str]


async def profile_vectors(
    engine: Any,
    activity: Activity,
    *,
    external: Callable[[list[RepoRef]], Any] | None,
    strategy: str = DEFAULT_STRATEGY,
) -> ProfileResult:
    """Vectors for the activity's repositories and the pooled user vector. `external`
    resolves repositories outside the catalogue (None: catalogue only)."""
    items = activity.items
    cat = await catalog_vectors(engine, [r.github_id for r in items])
    now = datetime.now(UTC)
    # New external embeddings go to the repositories that weigh most in the profile.
    outside = sorted(
        (r for r in items if r.github_id not in cat),
        key=lambda r: (-item_weight(r, strategy, now), r.github_id),
    )
    ext: Mapping[int, list[float]] = {}
    ext_stats: dict[str, Any] = {
        "embedded": 0,
        "reused": 0,
        "skipped": len(outside),
        "cost_usd": 0.0,
    }
    notes = list(activity.notes)
    if external is not None and outside:
        ext, st = await external(outside)
        ext_stats = {
            "embedded": st.embedded,
            "reused": st.reused,
            "skipped": st.skipped,
            "cost_usd": round(st.cost_usd, 6),
        }
        notes += st.notes
    used = [
        (r, cat.get(r.github_id) or ext[r.github_id])
        for r in items
        if r.github_id in cat or r.github_id in ext
    ]
    vec = pool(used, strategy)
    stats = {
        "starred": sum(r.relation == "starred" for r in items),
        "owned": sum(r.relation == "owned" for r in items),
        "catalog_matched": len(cat),
        "external_embedded": ext_stats["embedded"],
        "external_reused": ext_stats["reused"],
        "external_skipped": ext_stats["skipped"],
        "external_cost_usd": ext_stats["cost_usd"],
        "complete": activity.complete,
        "cached": activity.cached,
    }
    if activity.items and not used:
        notes.append("none of these repositories could be represented")
    return ProfileResult(vec, used, stats, notes)


def missing_external(activity: Activity, prof: ProfileResult, strategy: str) -> list[RepoRef]:
    """Activity repositories without any vector yet, heaviest profile weight first."""
    have = {r.github_id for r, _ in prof.used}
    now = datetime.now(UTC)
    return sorted(
        (r for r in activity.items if r.github_id not in have),
        key=lambda r: (-item_weight(r, strategy, now), r.github_id),
    )


def metadata_text(activity: Activity, max_topics: int = 8) -> str | None:
    """A query text from the profile's metadata (descriptions, languages, topics), used
    for initial recommendations before any repository vector exists."""
    langs = Counter(r.language for r in activity.items if r.language)
    topics = Counter(t for r in activity.items for t in r.topics)
    descs = [r.description for r in activity.items[:5] if r.description]
    text_ = interest_text(
        "; ".join(descs[:3]) or None,
        [lang for lang, _ in langs.most_common(3)],
        [t for t, _ in topics.most_common(max_topics)],
    )
    return text_[:600] if text_ else None


async def recommend(
    service: Any,
    engine: Any,
    *,
    profile: ProfileResult | None,
    interest_vector: list[float] | None,
    preferred_languages: Sequence[str] = (),
    preferred_topics: Sequence[str] = (),
    learning_goals: Sequence[str] = (),
    dismissed_topics: Sequence[str] = (),
    from_metadata: bool = False,
    exclude: set[int],
    filters: SearchFilters | None,
    limit: int,
    org_cap: int | None = DEFAULT_ORG_CAP,
    feedback_pos_vectors: Sequence[Sequence[float]] = (),
    feedback_neg_vectors: Sequence[Sequence[float]] = (),
    candidate_vectors: Mapping[int, Sequence[float]] | None = None,
) -> tuple[str, list[Rec]]:
    pv = profile.vector if profile else None
    vec = blend(pv, interest_vector)
    if vec is None:
        return "empty", []
    mode = (
        "blended"
        if pv is not None and interest_vector is not None
        else ("profile" if pv is not None else "cold_start")
    )
    if from_metadata:
        mode = "metadata"
    need_fb_rerank = bool(feedback_pos_vectors or feedback_neg_vectors)
    if need_fb_rerank and candidate_vectors is None and engine is not None:
        want = min(MAX_FETCH, limit * 3 + len(exclude))
        raw = await service.search(
            "recommendation", sources=[SourceName.SEMANTIC], limit=want, filters=filters, vector=vec
        )
        raw_hits = list(raw.sources[SourceName.SEMANTIC].hits)
        vecs_all = await catalog_vectors(engine, [h.repository_id for h in raw_hits])
        dismissed = {t.strip().casefold() for t in dismissed_topics if t and t.strip()}
        raw_hits.sort(
            key=lambda h: (
                -(
                    h.score
                    + feedback_delta(
                        vecs_all.get(h.repository_id),
                        feedback_pos_vectors,
                        feedback_neg_vectors,
                    )
                ),
                h.repository_id,
            )
        )
        per_org: Counter[str] = Counter()
        recs = []
        for h in raw_hits:
            if h.repository_id in exclude:
                continue
            card = raw.repositories[h.repository_id]
            if dismissed and any(t.casefold() in dismissed for t in (card.topics or ())):
                continue
            org = card.full_name.split("/", 1)[0].lower()
            if org_cap is not None and per_org[org] >= org_cap:
                continue
            per_org[org] += 1
            recs.append(Rec(h.repository_id, h.score, card))
            if len(recs) >= limit:
                break
        used = profile.used if profile else []
        for r in recs:
            r.explanation = explain(
                r,
                vecs_all.get(r.repository_id),
                used,
                preferred_languages=preferred_languages,
                preferred_topics=[*preferred_topics, *learning_goals],
                from_metadata=from_metadata,
            )
        return mode, recs

    recs = await retrieve(
        service,
        vec,
        exclude=exclude,
        filters=filters,
        limit=limit,
        org_cap=org_cap,
        dismissed_topics=dismissed_topics,
        feedback_pos_vectors=feedback_pos_vectors,
        feedback_neg_vectors=feedback_neg_vectors,
        candidate_vectors=candidate_vectors,
    )
    used = profile.used if profile else []
    vecs = (
        dict(candidate_vectors)
        if candidate_vectors is not None
        else (await catalog_vectors(engine, [r.repository_id for r in recs]) if used else {})
    )
    for r in recs:
        r.explanation = explain(
            r,
            vecs.get(r.repository_id),
            used,
            preferred_languages=preferred_languages,
            preferred_topics=[*preferred_topics, *learning_goals],
            from_metadata=from_metadata,
        )
    return mode, recs


async def similar(
    service: Any,
    engine: Any,
    source: RepoRef,
    vector: list[float],
    *,
    filters: SearchFilters | None,
    limit: int,
) -> list[Rec]:
    recs = await retrieve(
        service,
        vector,
        exclude={source.github_id},
        filters=filters,
        limit=limit,
        org_cap=None,
        label="similar",
    )
    for r in recs:
        r.explanation = explain(r, None, [], source=source)
    return recs
