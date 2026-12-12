"""Scriptable fake GitHub client implementing GitHubClientProtocol (no HTTP)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from git_affinity.errors import BudgetExhaustedError, GitHubError, NotFoundError
from git_affinity.schemas.domain import ReadmeFetchResult, ReadmeStatus
from git_affinity.schemas.github import GitHubOrganization, GitHubRepository
from git_affinity.schemas.protocols import RepositoryListPage, SearchPage
from git_affinity.schemas.runs import RequestStats
from tests.fixtures.factories import FIXED_NOW, SAMPLE_README_MD, make_org_payload

PageSpec = tuple[list[dict[str, Any]], int, bool]  # items, total_count, has_next


@dataclass
class FakeGitHubClient:
    """Search results are matched by a substring of the query (first match wins)."""

    details: dict[int, dict[str, Any]] = field(default_factory=dict)
    search: dict[str, dict[int, PageSpec]] = field(default_factory=dict)
    org_repos: dict[str, dict[int, tuple[list[dict[str, Any]], bool]]] = field(default_factory=dict)
    orgs: dict[str, dict[str, Any]] = field(default_factory=dict)
    readmes: dict[str, bytes | None] = field(default_factory=dict)  # full_name -> bytes/None
    # Errors to raise: callable(kind, key) -> exception or None
    fail: Callable[[str, str], BaseException | None] | None = None
    budget: int | None = None
    fetched_at: datetime = FIXED_NOW
    readme_delay: float = 0.0
    calls: list[tuple[str, str]] = field(default_factory=list)
    _requests: int = 0
    _by_resource: dict[str, int] = field(default_factory=dict)

    def _consume(self, kind: str, key: str, resource: str) -> None:
        if self.budget is not None and self._requests >= self.budget:
            raise BudgetExhaustedError("fake budget exhausted")
        self._requests += 1
        self._by_resource[resource] = self._by_resource.get(resource, 0) + 1
        self.calls.append((kind, key))
        if self.fail is not None:
            exc = self.fail(kind, key)
            if exc is not None:
                raise exc

    async def search_repositories(
        self,
        query: str,
        *,
        sort: str | None = None,
        order: str = "desc",
        page: int = 1,
        per_page: int = 100,
    ) -> SearchPage:
        self._consume("search", f"{query}#{page}", "search")
        spec: PageSpec = ([], 0, False)
        for needle, pages in self.search.items():
            if needle in query:
                spec = pages.get(page, ([], pages.get(1, ([], 0, False))[1], False))
                break
        items, total, has_next = spec
        return SearchPage(
            total_count=total,
            incomplete_results=False,
            items=[GitHubRepository.model_validate(i) for i in items],
            page=page,
            has_next=has_next,
            fetched_at=self.fetched_at,
        )

    async def get_organization(self, login: str) -> GitHubOrganization:
        self._consume("org", login, "core")
        payload = self.orgs.get(login)
        if payload is None:
            payload = make_org_payload(login=login)
        return GitHubOrganization.model_validate(payload)

    async def list_organization_repositories(
        self,
        login: str,
        *,
        page: int = 1,
        per_page: int = 100,
        repo_type: str = "public",
        sort: str = "pushed",
    ) -> RepositoryListPage:
        self._consume("org_repos", f"{login}#{page}", "core")
        pages = self.org_repos.get(login)
        if pages is None:
            raise NotFoundError("not found", status_code=404)
        items, has_next = pages.get(page, ([], False))
        return RepositoryListPage(
            items=[GitHubRepository.model_validate(i) for i in items][:per_page],
            page=page,
            has_next=has_next,
            fetched_at=self.fetched_at,
        )

    async def repository_by_id(self, repository_id: int) -> GitHubRepository:
        self._consume("detail", str(repository_id), "core")
        if repository_id not in self.details:
            raise NotFoundError("missing")
        return GitHubRepository.model_validate(self.details[repository_id])

    async def get_repository(self, owner: str, name: str) -> GitHubRepository:
        raise NotImplementedError

    async def get_readme(self, owner: str, name: str) -> ReadmeFetchResult:
        full = f"{owner}/{name}"
        self._consume("readme", full, "core")
        if self.readme_delay:
            await asyncio.sleep(self.readme_delay)
        content = self.readmes.get(full, SAMPLE_README_MD.encode())
        if content is None:
            return ReadmeFetchResult(status=ReadmeStatus.MISSING)
        return ReadmeFetchResult(
            status=ReadmeStatus.PRESENT,
            content=content,
            downloaded_bytes=len(content),
            encoding="raw",
        )

    @property
    def stats(self) -> RequestStats:
        remaining = None if self.budget is None else max(0, self.budget - self._requests)
        return RequestStats(
            requests=self._requests,
            by_resource=dict(self._by_resource),
            budget_limit=self.budget,
            budget_remaining=remaining,
        )

    async def aclose(self) -> None:
        return None

    def count(self, kind: str) -> int:
        return sum(1 for k, _ in self.calls if k == kind)


def transient(message: str = "boom") -> GitHubError:
    from git_affinity.errors import RetryExhaustedError, TransientGitHubError

    return RetryExhaustedError(message, last_error=TransientGitHubError(message, status_code=502))
