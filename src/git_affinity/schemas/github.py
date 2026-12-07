"""Typed subset of GitHub REST API payloads (shared contract).

Only fields M1 uses are modelled; unknown fields are ignored. Fields GitHub may omit
are Optional with `None` meaning "not provided", which is distinct from a real `0`
or `False`. All timestamps are timezone-aware UTC.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _GitHubModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


def _to_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class GitHubOwner(_GitHubModel):
    id: int
    login: str
    # "Organization", "User" or "Bot". Organisation ownership is verified with this.
    type: str
    html_url: str | None = None


class GitHubLicense(_GitHubModel):
    key: str | None = None
    # GitHub reports "NOASSERTION" when it detected a license file it cannot classify.
    spdx_id: str | None = None
    name: str | None = None


class GitHubRepository(_GitHubModel):
    """Repository object as returned by search, org listings and `/repos/{o}/{r}`."""

    id: int
    name: str
    full_name: str
    owner: GitHubOwner
    private: bool
    visibility: str | None = None
    html_url: str
    description: str | None = None
    fork: bool
    archived: bool | None = None
    disabled: bool | None = None
    is_template: bool | None = None
    language: str | None = None
    topics: list[str] = Field(default_factory=list)
    license: GitHubLicense | None = None
    default_branch: str | None = None
    stargazers_count: int | None = None
    forks_count: int | None = None
    open_issues_count: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    pushed_at: datetime | None = None

    @field_validator("created_at", "updated_at", "pushed_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return _to_utc(value)

    @field_validator("topics", mode="before")
    @classmethod
    def _topics(cls, value: object) -> object:
        return [] if value is None else value


class GitHubOrganization(_GitHubModel):
    """`GET /orgs/{org}` payload."""

    id: int
    login: str
    name: str | None = None
    description: str | None = None
    html_url: str | None = None
    blog: str | None = None
    is_verified: bool | None = None
    public_repos: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    type: str | None = None

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return _to_utc(value)
