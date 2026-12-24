"""Persistent, evidence-grounded developer profiles (M23.1).

Reuses the deterministic evidence contract validated in M22.9–M22.11:
- Stars indicate interest, never coding proficiency or contribution.
- Ownership and manifests indicate project metadata, never verified personal skill.
- Demonstrated technologies require a verified merged public PR changing source files;
  otherwise they remain unknown.
- Optional Gemini Flash-Lite synthesis is gated behind `RECOMMEND_DEV_PROFILE_MODE=gemini_opt_in`
  and never runs synchronously on normal `GET /api/recommendations` requests.
- Zero OpenAI calls.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.recommend.preferences import Preferences
from git_affinity.recommend.profile import Activity

SCHEMA_VERSION = "developer-profile-v2"
PROFILE_TTL = timedelta(hours=24)
INCOMPLETE_PROFILE_TTL = timedelta(hours=1)
MAX_CLAIMS_PER_SECTION = 12
LANGUAGE_EXTENSIONS: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".c": "C",
    ".cc": "C++",
    ".cpp": "C++",
    ".rb": "Ruby",
    ".swift": "Swift",
    ".cs": "C#",
}


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _safe_github_url(full_name: str | None) -> str | None:
    if not full_name or "/" not in full_name:
        return None
    owner, repo = full_name.split("/", 1)
    if not owner or not repo or " " in full_name:
        return None
    return f"https://github.com/{owner}/{repo}"


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal[
        "starred",
        "owned",
        "merged_pr",
        "feedback",
        "preference",
        "declared_goal",
        "declared_skill",
        "manifest",
    ]
    repository_id: int | None = None
    full_name: str | None = None
    source_url: str | None = None
    occurred_at: datetime | None = None
    observed_at: datetime
    language: str | None = None
    topics: list[str] = Field(default_factory=list)
    description: str | None = None
    changed_paths: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    owner_verified: bool = False
    author_verified: bool = False
    merged: bool = False
    feedback_action: str | None = None

    @model_validator(mode="after")
    def _validate(self) -> EvidenceItem:
        if self.kind == "owned" and not self.owner_verified:
            raise ValueError("owned evidence requires owner_verified=True")
        if self.kind == "merged_pr" and (not self.author_verified or not self.merged):
            raise ValueError("merged_pr evidence requires author_verified=True and merged=True")
        if self.kind == "feedback" and self.feedback_action not in {
            "interested",
            "not_interested",
            "hide",
        }:
            raise ValueError("feedback evidence requires a known action")
        return self


ClaimBasis = Literal[
    "pr_verified_code",
    "verified_merged_pr",
    "owned_project_metadata",
    "declared_in_owned_manifest",
    "recent_public_star",
    "older_public_star",
    "emerging_public_interest",
    "positive_feedback",
    "user_declared_interest",
    "user_declared_goal",
    "user_declared_skill",
]


class ProfileClaim(BaseModel):
    """Grounded profile entry with provenance labels — no arbitrary proficiency score."""

    model_config = ConfigDict(extra="forbid")

    value: str
    basis: ClaimBasis
    basis_label: str
    source_count: int = Field(ge=1)
    evidence_ids: list[str] = Field(min_length=1)
    evidence_urls: list[str] = Field(default_factory=list)


_BASIS_LABELS: dict[str, str] = {
    "pr_verified_code": "PR-verified source code",
    "verified_merged_pr": "Verified merged public PR",
    "owned_project_metadata": "Public repo metadata (not proficiency)",
    "declared_in_owned_manifest": "Declared in project manifest (not proficiency)",
    "recent_public_star": "Recent public star",
    "older_public_star": "Earlier public star",
    "emerging_public_interest": "Emerging in recent stars",
    "positive_feedback": "Marked Interested",
    "user_declared_interest": "You declared",
    "user_declared_goal": "Learning goal (you declared)",
    "user_declared_skill": "Self-declared (not PR-verified)",
}


class DeveloperProfile(BaseModel):
    """Versioned grounded developer profile exposed to the UI and retrieval."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    evidence_sha256: str
    cache_key: str
    corrections_version: int = 0
    source_mode: Literal["deterministic", "gemini_opt_in"] = "deterministic"
    as_of: datetime
    history_complete: bool = True
    demonstrated_technologies: list[ProfileClaim] = Field(default_factory=list)
    project_technologies: list[ProfileClaim] = Field(default_factory=list)
    technical_domains: list[ProfileClaim] = Field(default_factory=list)
    current_interests: list[ProfileClaim] = Field(default_factory=list)
    emerging_interests: list[ProfileClaim] = Field(default_factory=list)
    contribution_experience: list[ProfileClaim] = Field(default_factory=list)
    learning_goals: list[ProfileClaim] = Field(default_factory=list)
    declared_skills: list[ProfileClaim] = Field(default_factory=list)
    dismissed_topics: list[str] = Field(default_factory=list)
    unknown_fields: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    llm_draft: dict[str, Any] | None = None


def _claims(
    values: dict[str, list[str]],
    urls_by_id: dict[str, str],
    basis: ClaimBasis,
    *,
    limit: int = MAX_CLAIMS_PER_SECTION,
) -> list[ProfileClaim]:
    ranked = sorted(values.items(), key=lambda pair: (-len(set(pair[1])), pair[0].casefold()))
    out: list[ProfileClaim] = []
    for value, refs in ranked[:limit]:
        unique_refs = sorted(set(refs))
        urls = list(dict.fromkeys(urls_by_id[r] for r in unique_refs if r in urls_by_id))[:3]
        out.append(
            ProfileClaim(
                value=value,
                basis=basis,
                basis_label=_BASIS_LABELS[basis],
                source_count=len(unique_refs),
                evidence_ids=unique_refs[:5],
                evidence_urls=urls,
            )
        )
    return out


def _parse_datetime(raw: object) -> datetime | None:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def evidence_from_activity(
    activity: Activity,
    *,
    observed_at: datetime | None = None,
    interested_repos: Sequence[dict[str, Any]] = (),
    merged_prs: Sequence[dict[str, Any]] = (),
) -> list[EvidenceItem]:
    """Convert cached public GitHub Activity (+ optional PR/feedback rows) into EvidenceItems."""
    now = observed_at or _parse_datetime(activity.fetched_at) or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    items: list[EvidenceItem] = []
    seen_ids: set[str] = set()
    for ref in activity.items:
        eid = f"{ref.relation}:{ref.github_id}"
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        when = _parse_datetime(ref.at)
        if when is None:
            when = _parse_datetime(ref.when)
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        if when is not None and when > now:
            when = now
        items.append(
            EvidenceItem(
                id=eid,
                kind="owned" if ref.relation == "owned" else "starred",
                repository_id=ref.github_id,
                full_name=ref.full_name,
                source_url=_safe_github_url(ref.full_name),
                occurred_at=when,
                observed_at=now,
                language=ref.language,
                topics=list(ref.topics)[:12],
                description=(ref.description or "")[:300] or None,
                owner_verified=(ref.relation == "owned"),
            )
        )
    for fb in interested_repos:
        rid = int(fb["repository_id"])
        eid = f"feedback:{rid}"
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        items.append(
            EvidenceItem(
                id=eid,
                kind="feedback",
                repository_id=rid,
                full_name=fb.get("full_name"),
                source_url=_safe_github_url(fb.get("full_name")),
                occurred_at=fb.get("updated_at") or now,
                observed_at=now,
                language=fb.get("primary_language"),
                topics=list(fb.get("topics") or ())[:8],
                feedback_action="interested",
            )
        )
    for idx, pr in enumerate(merged_prs):
        if not (pr.get("author_verified") and pr.get("merged")):
            continue
        eid = f"merged_pr:{pr.get('id') or idx}"
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        items.append(
            EvidenceItem(
                id=eid,
                kind="merged_pr",
                repository_id=pr.get("repository_id"),
                full_name=pr.get("full_name"),
                source_url=pr.get("source_url") or _safe_github_url(pr.get("full_name")),
                occurred_at=pr.get("occurred_at"),
                observed_at=now,
                topics=list(pr.get("topics") or ()),
                description=(pr.get("description") or "")[:200] or None,
                changed_paths=list(pr.get("changed_paths") or ())[:50],
                author_verified=True,
                merged=True,
            )
        )
    return items


def build_profile(
    evidence: Sequence[EvidenceItem],
    preferences: Preferences | None = None,
    *,
    as_of: datetime | None = None,
    history_complete: bool = True,
    llm_draft: dict[str, Any] | None = None,
) -> DeveloperProfile:
    """Pure deterministic grounded profile builder ($0.00 cost)."""
    now = as_of or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    prefs = preferences or Preferences()
    dismissed_list = list(prefs.dismissed_topics)
    dismissed = {x.casefold() for x in dismissed_list}

    urls_by_id: dict[str, str] = {e.id: e.source_url for e in evidence if e.source_url}
    code_langs: dict[str, list[str]] = defaultdict(list)
    project_tech: dict[str, list[str]] = defaultdict(list)
    domains: dict[str, list[str]] = defaultdict(list)
    recent: dict[str, list[str]] = defaultdict(list)
    older: dict[str, list[str]] = defaultdict(list)
    fb_pos: dict[str, list[str]] = defaultdict(list)
    contributions: dict[str, list[str]] = defaultdict(list)
    older_seen = False

    def _keep(val: str | None) -> bool:
        return bool(val and val.strip() and val.strip().casefold() not in dismissed)

    for item in evidence:
        if item.kind == "owned":
            if _keep(item.language):
                project_tech[str(item.language)].append(item.id)
            for dep in item.dependencies:
                if _keep(dep):
                    project_tech[dep].append(item.id)
            for topic in item.topics:
                if _keep(topic):
                    domains[topic].append(item.id)
        elif item.kind == "manifest" and item.owner_verified:
            for dep in item.dependencies:
                if _keep(dep):
                    project_tech[dep].append(item.id)
        elif item.kind == "starred":
            vals = [*item.topics, *([item.language] if item.language else [])]
            occurred = item.occurred_at or item.observed_at
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=UTC)
            is_recent = occurred >= now - timedelta(days=180)
            for val in vals:
                if not _keep(val):
                    continue
                if is_recent:
                    recent[str(val)].append(item.id)
                else:
                    older_seen = True
                    older[str(val).casefold()].append(item.id)
            for topic in item.topics:
                if _keep(topic):
                    domains[topic].append(item.id)
        elif item.kind == "feedback" and item.feedback_action == "interested":
            for val in [*item.topics, *([item.language] if item.language else [])]:
                if _keep(val):
                    fb_pos[str(val)].append(item.id)
        elif item.kind == "merged_pr":
            label = f"Merged PR in {item.full_name}" if item.full_name else "Merged public PR"
            contributions[label].append(item.id)
            for topic in item.topics:
                if _keep(topic):
                    domains[topic].append(item.id)
            for path in item.changed_paths:
                lower = path.lower()
                for ext, lang in LANGUAGE_EXTENSIONS.items():
                    if lower.endswith(ext) and _keep(lang):
                        code_langs[lang].append(item.id)
                        break

    emerging_map = (
        {
            k: v
            for k, v in recent.items()
            if k.casefold() not in older and k.casefold() not in dismissed
        }
        if history_complete and older_seen
        else {}
    )

    # Merge explicit user declarations without overwriting evidence provenance.
    declared_interest_claims = [
        ProfileClaim(
            value=val,
            basis="user_declared_interest",
            basis_label=_BASIS_LABELS["user_declared_interest"],
            source_count=1,
            evidence_ids=["preference:user"],
        )
        for val in [*prefs.added_interests, *prefs.topics]
        if _keep(val)
    ]
    seen_ci: set[str] = set()
    current_claims: list[ProfileClaim] = []
    for cl in (
        declared_interest_claims
        + _claims(fb_pos, urls_by_id, "positive_feedback", limit=6)
        + _claims(recent, urls_by_id, "recent_public_star", limit=10)
    ):
        key = cl.value.casefold()
        if key not in seen_ci:
            seen_ci.add(key)
            current_claims.append(cl)
        if len(current_claims) >= MAX_CLAIMS_PER_SECTION:
            break

    goal_claims = [
        ProfileClaim(
            value=g,
            basis="user_declared_goal",
            basis_label=_BASIS_LABELS["user_declared_goal"],
            source_count=1,
            evidence_ids=["preference:learning_goals"],
        )
        for g in prefs.learning_goals
        if _keep(g)
    ]
    skill_claims = [
        ProfileClaim(
            value=s,
            basis="user_declared_skill",
            basis_label=_BASIS_LABELS["user_declared_skill"],
            source_count=1,
            evidence_ids=["preference:declared_skills"],
        )
        for s in prefs.declared_skills
        if _keep(s)
    ]

    ev_sha = _digest(
        [e.model_dump(mode="json") for e in sorted(evidence, key=lambda item: item.id)]
    )
    cache_key = _digest(
        {
            "schema_version": SCHEMA_VERSION,
            "evidence_sha256": ev_sha,
            "corrections_version": prefs.corrections_version,
            "interests": prefs.interests,
            "languages": sorted(x.casefold() for x in prefs.languages),
            "topics": sorted(x.casefold() for x in prefs.topics),
            "added_interests": sorted(x.casefold() for x in prefs.added_interests),
            "learning_goals": sorted(x.casefold() for x in prefs.learning_goals),
            "declared_skills": sorted(x.casefold() for x in prefs.declared_skills),
            "dismissed_topics": sorted(dismissed),
            "history_complete": history_complete,
        }
    )

    profile = DeveloperProfile(
        evidence_sha256=ev_sha,
        cache_key=cache_key,
        corrections_version=prefs.corrections_version,
        source_mode="gemini_opt_in" if llm_draft else "deterministic",
        as_of=now,
        history_complete=history_complete,
        demonstrated_technologies=_claims(code_langs, urls_by_id, "pr_verified_code"),
        project_technologies=_claims(project_tech, urls_by_id, "owned_project_metadata"),
        technical_domains=_claims(domains, urls_by_id, "owned_project_metadata", limit=10),
        current_interests=current_claims,
        emerging_interests=_claims(emerging_map, urls_by_id, "emerging_public_interest", limit=8),
        contribution_experience=_claims(contributions, urls_by_id, "verified_merged_pr", limit=8),
        learning_goals=goal_claims,
        declared_skills=skill_claims,
        dismissed_topics=dismissed_list,
        llm_draft=llm_draft,
    )

    notes: list[str] = []
    if not evidence:
        notes.append(
            "No public stars or owned repositories were found. Add interests or learning goals "
            "to personalize your recommendations."
        )
    if not profile.demonstrated_technologies:
        notes.append(
            "Demonstrated languages remain unverified until public merged pull requests "
            "changing source files are recorded. Owned repos and stars never prove proficiency."
        )
    if not history_complete:
        notes.append(
            "Public history is incomplete; emerging interests are left blank rather than guessed."
        )
    profile.notes = notes
    profile.unknown_fields = [
        name
        for name in (
            "demonstrated_technologies",
            "project_technologies",
            "technical_domains",
            "current_interests",
            "emerging_interests",
            "contribution_experience",
            "learning_goals",
        )
        if not getattr(profile, name)
    ]
    return profile


async def load_developer_profile(
    engine: AsyncEngine, github_id: int
) -> tuple[DeveloperProfile, list[EvidenceItem], datetime, datetime] | None:
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT profile_payload, evidence_payload, fetched_at, expires_at "
                        "FROM developer_profiles WHERE github_id = :id"
                    ),
                    {"id": github_id},
                )
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    prof = DeveloperProfile.model_validate(row["profile_payload"])
    ev_raw = (row["evidence_payload"] or {}).get("items") or []
    evidence = [EvidenceItem.model_validate(x) for x in ev_raw]
    return prof, evidence, row["fetched_at"], row["expires_at"]


async def save_developer_profile(
    engine: AsyncEngine,
    github_id: int,
    login: str,
    profile: DeveloperProfile,
    evidence: Sequence[EvidenceItem],
    *,
    error: str | None = None,
) -> None:
    from git_affinity.db.sessions import guard_write

    ttl = PROFILE_TTL if profile.history_complete else INCOMPLETE_PROFILE_TTL
    fetched_at = profile.as_of
    expires_at = fetched_at + ttl
    ev_json = json.dumps({"items": [e.model_dump(mode="json") for e in evidence]})
    prof_json = json.dumps(profile.model_dump(mode="json"))
    draft_json = json.dumps(profile.llm_draft) if profile.llm_draft else None
    async with engine.begin() as conn:
        await guard_write(conn)
        await conn.execute(
            text(
                "INSERT INTO developer_profiles "
                "(github_id, login, schema_version, cache_key, evidence_sha256, "
                "corrections_version, source_mode, history_complete, evidence_payload, "
                "profile_payload, llm_draft_payload, error, fetched_at, expires_at, updated_at) "
                "VALUES (:id, :login, :sv, :ck, :esha, :cv, :mode, :hc, "
                "CAST(:ev AS jsonb), CAST(:prof AS jsonb), CAST(:draft AS jsonb), "
                ":err, :fa, :ea, now()) "
                "ON CONFLICT (github_id) DO UPDATE SET "
                "login = EXCLUDED.login, schema_version = EXCLUDED.schema_version, "
                "cache_key = EXCLUDED.cache_key, evidence_sha256 = EXCLUDED.evidence_sha256, "
                "corrections_version = EXCLUDED.corrections_version, "
                "source_mode = EXCLUDED.source_mode, "
                "history_complete = EXCLUDED.history_complete, "
                "evidence_payload = EXCLUDED.evidence_payload, "
                "profile_payload = EXCLUDED.profile_payload, "
                "llm_draft_payload = EXCLUDED.llm_draft_payload, "
                "error = EXCLUDED.error, fetched_at = EXCLUDED.fetched_at, "
                "expires_at = EXCLUDED.expires_at, updated_at = now()"
            ),
            {
                "id": github_id,
                "login": login.lower(),
                "sv": profile.schema_version,
                "ck": profile.cache_key,
                "esha": profile.evidence_sha256,
                "cv": profile.corrections_version,
                "mode": profile.source_mode,
                "hc": profile.history_complete,
                "ev": ev_json,
                "prof": prof_json,
                "draft": draft_json,
                "err": error,
                "fa": fetched_at,
                "ea": expires_at,
            },
        )


async def recompute_from_cached_evidence(
    engine: AsyncEngine,
    github_id: int,
    login: str,
    preferences: Preferences | None,
) -> DeveloperProfile | None:
    """Instant $0 recompute when a user edits goals/skills/dismissals — zero GitHub calls."""
    stored = await load_developer_profile(engine, github_id)
    if stored is None:
        return None
    old_prof, evidence, fetched_at, _ = stored
    rebuilt = build_profile(
        evidence,
        preferences,
        as_of=fetched_at,
        history_complete=old_prof.history_complete,
        llm_draft=None,  # invalidate draft summary whenever corrections change
    )
    await save_developer_profile(engine, github_id, login, rebuilt, evidence)
    return rebuilt


async def maybe_generate_llm_draft(
    *,
    mode: str,
    settings: Any,
    profile: DeveloperProfile,
    evidence: Sequence[EvidenceItem],
    allow_llm: bool = False,
) -> dict[str, Any] | None:
    """Optional Gemini Flash-Lite draft hook; strictly disabled unless opted in & approved.

    Never called from normal GET /api/recommendations requests. Zero OpenAI calls.
    """
    if mode != "gemini_opt_in" or not allow_llm:
        return None
    if getattr(settings, "judge_max_cost_usd_total", 0.0) <= 0.0:
        return None
    # Deferred Vertex call: only executed when both feature flag and explicit cap are enabled.
    del profile, evidence
    return None
