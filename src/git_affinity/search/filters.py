"""Metadata filters (design §7, R7).

`SearchFilters` is validated before any SQL runs (unknown keys, inverted ranges and lists
over 50 items are rejected). `compile_filters` turns it into SQL predicates on the
`repositories` alias of a source's INNER statement, so filtering happens before
`ORDER BY ... LIMIT` in every source. Predicates are fixed SQL fragments; every value is
a bind parameter (names prefixed `f_`), never interpolated.

`in_manifest` restricts to a frozen manifest (`embedding_subsets.name`); benchmarks and
ANN recall use it to evaluate identical populations.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

from git_affinity.quality.features import FEATURE_VERSION

MAX_ITEMS: Final = 50
_Items = Annotated[list[str], Field(max_length=MAX_ITEMS)]


class QualityFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    bulk_created_burst: bool | None = None
    pushed_within_1d_of_creation: bool | None = None
    shared_content: bool | None = None  # shared_content_count > 0
    star_buckets: _Items | None = None
    age_buckets: _Items | None = None
    activity_buckets: _Items | None = None
    has_description: bool | None = None
    org_expanded: bool | None = None
    inferred_domains_any: _Items | None = None

    def is_empty(self) -> bool:
        return all(v is None for v in self.model_dump().values())


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    languages: _Items | None = None
    licenses: _Items | None = None
    topics_any: _Items | None = None
    topics_all: _Items | None = None
    organizations: Annotated[list[str | int], Field(max_length=MAX_ITEMS)] | None = None
    stars_min: Annotated[int, Field(ge=0)] | None = None
    stars_max: Annotated[int, Field(ge=0)] | None = None
    forks_min: Annotated[int, Field(ge=0)] | None = None
    min_age_days: Annotated[int, Field(ge=0)] | None = None
    require_language: bool | None = None
    exclude_example_names: bool | None = None
    contrib_policy_version: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    contrib_statuses: _Items | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    pushed_from: datetime | None = None
    pushed_to: datetime | None = None
    ingestion_sources: _Items | None = None
    quality: QualityFilters | None = None
    in_manifest: Annotated[str, Field(min_length=1, max_length=200)] | None = None

    @model_validator(mode="after")
    def _ranges(self) -> SearchFilters:
        for lo, hi in (
            ("stars_min", "stars_max"),
            ("created_from", "created_to"),
            ("pushed_from", "pushed_to"),
        ):
            a, b = getattr(self, lo), getattr(self, hi)
            if a is not None and b is not None and a > b:
                raise ValueError(f"{lo} must not be greater than {hi}")
        return self

    def is_empty(self) -> bool:
        data = self.model_dump(exclude={"quality", "in_manifest"})
        return all(v is None for v in data.values()) and (
            self.quality is None or self.quality.is_empty()
        )

    def canonical(self) -> dict[str, Any]:
        """Stable JSON form (cursor request hashes)."""
        return self.model_dump(mode="json", exclude_none=True)


def _lower(values: list[str]) -> list[str]:
    return sorted({v.strip().lower() for v in values if v.strip()})


def compile_filters(
    filters: SearchFilters | None, r: str = "r"
) -> tuple[list[str], dict[str, Any]]:
    """SQL predicates on alias `r` (`repositories`) plus their bind parameters."""
    if not r.isidentifier():
        raise ValueError("alias must be an identifier")
    if filters is None:
        return [], {}
    preds: list[str] = []
    params: dict[str, Any] = {}
    f = filters
    if f.languages is not None:
        preds.append(f"lower({r}.primary_language) = ANY(CAST(:f_languages AS text[]))")
        params["f_languages"] = _lower(f.languages)
    if f.licenses is not None:
        preds.append(f"lower({r}.license_spdx_id) = ANY(CAST(:f_licenses AS text[]))")
        params["f_licenses"] = _lower(f.licenses)
    if f.topics_any is not None:
        preds.append(
            "EXISTS (SELECT 1 FROM repository_topics ft "  # noqa: S608 - alias only
            f"WHERE ft.repository_id = {r}.github_id "
            "AND ft.topic = ANY(CAST(:f_topics_any AS text[])))"
        )
        params["f_topics_any"] = _lower(f.topics_any)
    if f.topics_all is not None:
        topics = _lower(f.topics_all)
        preds.append(
            "(SELECT count(DISTINCT ft.topic) FROM repository_topics ft "  # noqa: S608
            f"WHERE ft.repository_id = {r}.github_id "
            "AND ft.topic = ANY(CAST(:f_topics_all AS text[]))) = :f_topics_all_n"
        )
        params["f_topics_all"] = topics
        params["f_topics_all_n"] = len(topics)
    if f.organizations is not None:
        logins = _lower([o for o in f.organizations if isinstance(o, str)])
        ids = sorted({o for o in f.organizations if isinstance(o, int)})
        preds.append(
            f"(lower({r}.organization_login) = ANY(CAST(:f_org_logins AS text[])) "
            f"OR {r}.organization_id = ANY(CAST(:f_org_ids AS bigint[])))"
        )
        params["f_org_logins"] = logins
        params["f_org_ids"] = ids
    for key, col, op in (
        ("stars_min", "stargazers_count", ">="),
        ("stars_max", "stargazers_count", "<="),
        ("forks_min", "forks_count", ">="),
        ("created_from", "github_created_at", ">="),
        ("created_to", "github_created_at", "<="),
        ("pushed_from", "github_pushed_at", ">="),
        ("pushed_to", "github_pushed_at", "<="),
    ):
        value = getattr(f, key)
        if value is not None:
            preds.append(f"{r}.{col} {op} :f_{key}")
            params[f"f_{key}"] = value
    if f.min_age_days is not None:
        preds.append(
            f"({r}.github_pushed_at IS NOT NULL AND {r}.github_created_at IS NOT NULL "
            f"AND {r}.github_pushed_at >= {r}.github_created_at "
            "+ make_interval(days => :f_min_age_days))"
        )
        params["f_min_age_days"] = f.min_age_days
    if f.require_language is True:
        preds.append(f"{r}.primary_language IS NOT NULL")
    if f.exclude_example_names is True:
        preds.append(f"lower({r}.full_name) !~* :f_example_re")
        params["f_example_re"] = (
            r"(^|[-_/])(examples?|cookbook|tutorials?|boilerplate|awesome|"
            r"first-contributions?(-guide)?|for-beginners|project-based-guide)($|[-_/])"
            r"|[-_](course|courses|guide|guides)$"
        )
    if f.contrib_statuses is not None:
        statuses = _lower(f.contrib_statuses)
        pv = f.contrib_policy_version or "m22-contribution-policy-v2.1"
        all_known = {"open", "restricted", "closed", "unknown"}
        if "unknown" in statuses:
            excluded = sorted(all_known - set(statuses))
            if excluded:
                preds.append(
                    "NOT EXISTS (SELECT 1 FROM repository_contribution_policy cp "  # noqa: S608
                    f"WHERE cp.repository_id = {r}.github_id "
                    "AND cp.policy_version = :f_cp_version "
                    "AND cp.status = ANY(CAST(:f_cp_excluded AS text[])))"
                )
                params["f_cp_version"] = pv
                params["f_cp_excluded"] = excluded
        else:
            preds.append(
                "EXISTS (SELECT 1 FROM repository_contribution_policy cp "  # noqa: S608
                f"WHERE cp.repository_id = {r}.github_id "
                "AND cp.policy_version = :f_cp_version "
                "AND cp.status = ANY(CAST(:f_cp_statuses AS text[])))"
            )
            params["f_cp_version"] = pv
            params["f_cp_statuses"] = statuses
    if f.ingestion_sources is not None:
        preds.append(f"{r}.ingestion_source = ANY(CAST(:f_ingestion_sources AS text[]))")
        params["f_ingestion_sources"] = _lower(f.ingestion_sources)
    if f.in_manifest is not None:
        preds.append(
            "EXISTS (SELECT 1 FROM embedding_subsets fm "  # noqa: S608 - alias only
            "WHERE fm.name = :f_manifest "
            f"AND fm.repository_id = {r}.github_id)"
        )
        params["f_manifest"] = f.in_manifest
    if f.quality is not None and not f.quality.is_empty():
        q = f.quality
        inner = ["fq.feature_version = :f_feature_version"]
        params["f_feature_version"] = FEATURE_VERSION
        for key in (
            "bulk_created_burst",
            "pushed_within_1d_of_creation",
            "has_description",
            "org_expanded",
        ):
            value = getattr(q, key)
            if value is not None:
                inner.append(f"fq.{key} = :f_q_{key}")
                params[f"f_q_{key}"] = value
        if q.shared_content is not None:
            inner.append(
                "coalesce(fq.shared_content_count, 0) > 0"
                if q.shared_content
                else "coalesce(fq.shared_content_count, 0) = 0"
            )
        for key, col in (
            ("star_buckets", "star_bucket"),
            ("age_buckets", "age_bucket"),
            ("activity_buckets", "activity_bucket"),
        ):
            value = getattr(q, key)
            if value is not None:
                inner.append(f"fq.{col} = ANY(CAST(:f_q_{key} AS text[]))")
                params[f"f_q_{key}"] = sorted(set(value))
        if q.inferred_domains_any is not None:
            inner.append("fq.inferred_domains && CAST(:f_q_domains AS text[])")
            params["f_q_domains"] = sorted(set(q.inferred_domains_any))
        preds.append(
            "EXISTS (SELECT 1 FROM repository_quality_features fq "  # noqa: S608 - fixed
            f"WHERE fq.repository_id = {r}.github_id AND {' AND '.join(inner)})"
        )
    return preds, params
