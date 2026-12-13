"""Async GitHub REST client implementing `GitHubClientProtocol` (design section 3.1).

Per attempt: [search semaphore → wait for a known search reset → search spacing]
→ (core: wait for a known core reset) → global semaphore → budget → send → read body
→ update rate-limit tracker → classify. Sleeps (backoff, rate-limit waits) never hold
the global semaphore. `asyncio.CancelledError` is never caught.

Security: the token only ever lives in the `Authorization` header of the shared
`httpx.AsyncClient`; headers are never logged and exceptions carry URL paths only.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Self
from urllib.parse import quote

import httpx
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.errors import (
    GitHubError,
    MalformedResponseError,
    PermanentGitHubError,
    RateLimitedError,
    RateLimitExhaustedError,
    RetryExhaustedError,
    TransientGitHubError,
)
from git_affinity.github.rate_limit import (
    RateLimitTracker,
    RequestBudget,
    SearchPacer,
    infer_resource,
)
from git_affinity.github.retry import backoff_delay, classify_response, compute_rate_limit_wait
from git_affinity.schemas.domain import ReadmeFetchResult, ReadmeStatus
from git_affinity.schemas.github import GitHubOrganization, GitHubRepository
from git_affinity.schemas.protocols import RepositoryListPage, SearchPage
from git_affinity.schemas.runs import RequestStats

log = logging.getLogger(__name__)

USER_AGENT = "git-affinity/0.1"
JSON_MEDIA_TYPE = "application/vnd.github+json"
STAR_MEDIA_TYPE = "application/vnd.github.star+json"  # adds starred_at
RAW_MEDIA_TYPE = "application/vnd.github.raw+json"

# Upper bound for a JSON API body (a 100-item search page is ~0.5-1 MiB).
MAX_JSON_BODY_BYTES = 32 * 1024 * 1024
# Error bodies are only read for GitHub's `message` field.
MAX_ERROR_BODY_BYTES = 64 * 1024

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SEARCH_SORTS = frozenset({"stars", "forks", "help-wanted-issues", "updated"})
_ORDERS = frozenset({"asc", "desc"})
_ORG_REPO_TYPES = frozenset({"all", "public", "private", "forks", "sources", "member"})
_ORG_REPO_SORTS = frozenset({"created", "updated", "pushed", "full_name"})
_STRIP_ON_REBUILD = ("content-encoding", "content-length", "transfer-encoding")
_BASE64_CONTENT_RE = re.compile(rb'"content"\s*:\s*"((?:[A-Za-z0-9+/=]|\\n|\\r)*)')

BodyLimit = Callable[[httpx.Response], int]


def _segment(value: str, what: str) -> str:
    """Validate an untrusted login/name before it becomes a URL path segment."""
    if (
        not isinstance(value, str)
        or not _SEGMENT_RE.fullmatch(value)
        or set(value) == {"."}
        or len(value) > 255
    ):
        raise ValueError(f"invalid GitHub {what}: {value!r:.120}")
    return quote(value, safe="")


def _check_paging(page: int, per_page: int) -> None:
    if page < 1:
        raise ValueError("page must be >= 1")
    if not 1 <= per_page <= 100:
        raise ValueError("per_page must be between 1 and 100")


def _mime(response: httpx.Response) -> str:
    content_type = str(response.headers.get("content-type", ""))
    return content_type.split(";", 1)[0].strip().lower()


@dataclass(frozen=True, slots=True)
class _Fetched:
    response: httpx.Response  # rebuilt, fully read (possibly cut at the body limit)
    complete: bool  # False when the body exceeded the limit and reading stopped
    wire_bytes: int  # bytes received from the network (before content decoding)


class GitHubClient:
    """GitHub REST client. Use as `async with GitHubClient(settings) as gh: ...`."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        budget: RequestBudget | None = None,
        public_engine: AsyncEngine | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
    ) -> None:
        self._settings = settings
        self._public_engine = public_engine
        self._budget = budget if budget is not None else RequestBudget(settings.ingest_max_requests)
        self._sleep = sleep
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._tracker = RateLimitTracker()
        self._semaphore = asyncio.Semaphore(settings.github_max_concurrency)
        self._search_semaphore = asyncio.Semaphore(settings.github_search_concurrency)
        self._search_pacer = SearchPacer(
            settings.github_search_min_interval_seconds, clock=clock, sleep=sleep
        )

        self._requests = 0
        self._by_resource: dict[str, int] = {}
        self._retries = 0
        self._failed_requests = 0
        self._rate_limit_waits = 0
        self._rate_limit_wait_seconds = 0.0

        self._http = httpx.AsyncClient(
            base_url=settings.github_api_url,
            transport=transport,
            timeout=httpx.Timeout(settings.github_request_timeout_seconds, connect=10.0),
            limits=httpx.Limits(
                max_connections=settings.github_max_concurrency,
                max_keepalive_connections=settings.github_max_concurrency,
            ),
            follow_redirects=True,
            headers={
                "Authorization": f"Bearer {settings.require_github_token()}",
                "Accept": JSON_MEDIA_TYPE,
                "X-GitHub-Api-Version": settings.github_api_version,
                "User-Agent": USER_AGENT,
            },
            # Called before every HTTP request is sent, including redirect hops.
            event_hooks={"request": [self._before_send]},
            # Never pick up proxies / netrc credentials from the environment.
            trust_env=False,
        )

    # --- lifecycle -----------------------------------------------------------------

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    @property
    def is_closed(self) -> bool:
        return self._http.is_closed

    @property
    def budget(self) -> RequestBudget:
        return self._budget

    @property
    def stats(self) -> RequestStats:
        return RequestStats(
            requests=self._requests,
            by_resource=dict(self._by_resource),
            retries=self._retries,
            failed_requests=self._failed_requests,
            rate_limit_waits=self._rate_limit_waits,
            rate_limit_wait_seconds=self._rate_limit_wait_seconds,
            budget_limit=self._budget.limit,
            budget_remaining=self._budget.remaining,
            rate_limits=self._tracker.snapshot(),
        )

    # --- public API ----------------------------------------------------------------

    async def search_repositories(
        self,
        query: str,
        *,
        sort: str | None = None,
        order: str = "desc",
        page: int = 1,
        per_page: int = 100,
    ) -> SearchPage:
        if not query.strip():
            raise ValueError("search query must not be empty")
        if sort is not None and sort not in _SEARCH_SORTS:
            raise ValueError(f"unsupported search sort: {sort!r}")
        if order not in _ORDERS:
            raise ValueError(f"unsupported order: {order!r}")
        _check_paging(page, per_page)
        params: dict[str, str | int] = {"q": query, "per_page": per_page, "page": page}
        if sort is not None:  # omitted = best match
            params["sort"] = sort
            params["order"] = order
        fetched = await self._execute("GET", "/search/repositories", params=params)
        payload = self._json(fetched)
        if not isinstance(payload, dict):
            raise self._malformed(fetched, "expected a JSON object")
        total_count = payload.get("total_count")
        raw_items = payload.get("items")
        if (
            not isinstance(total_count, int)
            or isinstance(total_count, bool)
            or not isinstance(raw_items, list)
        ):
            raise self._malformed(fetched, "missing or invalid total_count/items")
        items, malformed = self._validate_repositories(raw_items)
        return SearchPage(
            total_count=total_count,
            incomplete_results=bool(payload.get("incomplete_results", False)),
            items=items,
            malformed_items=malformed,
            page=page,
            has_next="next" in fetched.response.links,
            fetched_at=self._now(),
        )

    async def get_organization(self, login: str) -> GitHubOrganization:
        path = f"/orgs/{_segment(login, 'organization login')}"
        fetched = await self._execute("GET", path)
        try:
            return GitHubOrganization.model_validate(self._json(fetched))
        except ValidationError as exc:
            raise self._malformed(fetched, "organization schema mismatch") from exc

    async def list_organization_repositories(
        self,
        login: str,
        *,
        page: int = 1,
        per_page: int = 100,
        repo_type: str = "public",
        sort: str = "pushed",
    ) -> RepositoryListPage:
        if repo_type not in _ORG_REPO_TYPES:
            raise ValueError(f"unsupported repo_type: {repo_type!r}")
        if sort not in _ORG_REPO_SORTS:
            raise ValueError(f"unsupported sort: {sort!r}")
        _check_paging(page, per_page)
        path = f"/orgs/{_segment(login, 'organization login')}/repos"
        params: dict[str, str | int] = {
            "type": repo_type,
            "sort": sort,
            "per_page": per_page,
            "page": page,
        }
        fetched = await self._execute("GET", path, params=params)
        payload = self._json(fetched)
        if not isinstance(payload, list):
            raise self._malformed(fetched, "expected a JSON array")
        items, malformed = self._validate_repositories(payload)
        return RepositoryListPage(
            items=items,
            malformed_items=malformed,
            page=page,
            has_next="next" in fetched.response.links,
            fetched_at=self._now(),
        )

    async def list_user_starred(
        self, login: str, *, page: int = 1, per_page: int = 100
    ) -> tuple[list[tuple[datetime | None, GitHubRepository]], bool]:
        """One page of a user's public stars, newest first, with `starred_at`."""
        _check_paging(page, per_page)
        path = f"/users/{_segment(login, 'user login')}/starred"
        fetched = await self._execute(
            "GET",
            path,
            params={"per_page": per_page, "page": page, "sort": "created", "direction": "desc"},
            accept=STAR_MEDIA_TYPE,
        )
        payload = self._json(fetched)
        if not isinstance(payload, list):
            raise self._malformed(fetched, "expected a JSON array")
        out: list[tuple[datetime | None, GitHubRepository]] = []
        for raw in payload:
            if not isinstance(raw, dict) or "repo" not in raw:
                continue
            items, _ = self._validate_repositories([raw["repo"]])
            if items:
                when = raw.get("starred_at")
                try:
                    ts = datetime.fromisoformat(when.replace("Z", "+00:00")) if when else None
                except (AttributeError, ValueError):
                    ts = None
                out.append((ts, items[0]))
        return out, "next" in fetched.response.links

    async def list_user_repositories(
        self, login: str, *, page: int = 1, per_page: int = 100
    ) -> tuple[list[GitHubRepository], bool]:
        """One page of the public repositories a user owns, most recently pushed first."""
        _check_paging(page, per_page)
        path = f"/users/{_segment(login, 'user login')}/repos"
        params: dict[str, str | int] = {
            "type": "owner",
            "sort": "pushed",
            "per_page": per_page,
            "page": page,
        }
        fetched = await self._execute("GET", path, params=params)
        payload = self._json(fetched)
        if not isinstance(payload, list):
            raise self._malformed(fetched, "expected a JSON array")
        items, _ = self._validate_repositories(payload)
        return items, "next" in fetched.response.links

    async def list_fork_owners(
        self, owner: str, name: str, *, page: int = 1, per_page: int = 100
    ) -> list[str]:
        """User logins owning the newest forks of a repository (evaluation sampling;
        the stargazers endpoint is not available to fine-grained tokens)."""
        _check_paging(page, per_page)
        path = f"/repos/{_segment(owner, 'owner login')}/{_segment(name, 'repository name')}/forks"
        params: dict[str, str | int] = {"sort": "newest", "per_page": per_page, "page": page}
        fetched = await self._execute("GET", path, params=params)
        payload = self._json(fetched)
        if not isinstance(payload, list):
            raise self._malformed(fetched, "expected a JSON array")
        out = []
        for f in payload:
            o = f.get("owner") if isinstance(f, dict) else None
            if isinstance(o, dict) and o.get("type") == "User" and isinstance(o.get("login"), str):
                out.append(o["login"])
        return out

    async def get_repository(self, owner: str, name: str) -> GitHubRepository:
        path = f"/repos/{_segment(owner, 'owner login')}/{_segment(name, 'repository name')}"
        return await self._repository(path)

    async def repository_by_id(self, repository_id: int) -> GitHubRepository:
        """Resolve the immutable ID even after a transfer or rename."""
        repo = await self._repository(f"/repositories/{repository_id}")
        if repo.id != repository_id:
            raise MalformedResponseError("GitHub repository id mismatch")
        return repo

    async def _repository(self, path: str) -> GitHubRepository:
        fetched = await self._execute("GET", path)
        try:
            return GitHubRepository.model_validate(self._json(fetched))
        except ValidationError as exc:
            raise self._malformed(fetched, "repository schema mismatch") from exc

    async def get_readme(self, owner: str, name: str) -> ReadmeFetchResult:
        path = f"/repos/{_segment(owner, 'owner login')}/{_segment(name, 'repository name')}/readme"
        max_bytes = self._settings.readme_max_bytes

        def body_limit(response: httpx.Response) -> int:
            # A base64 JSON envelope is ~1.37x the decoded size plus metadata.
            return max_bytes * 2 + 64 * 1024 if _mime(response) == "application/json" else max_bytes

        fetched = await self._execute(
            "GET",
            path,
            accept=RAW_MEDIA_TYPE,
            body_limit=body_limit,
            ok_statuses=frozenset({404}),
        )
        response = fetched.response
        if response.status_code == 404:
            return ReadmeFetchResult(
                status=ReadmeStatus.MISSING, downloaded_bytes=fetched.wire_bytes
            )

        if _mime(response) == "application/json":
            content, complete = self._decode_base64_readme(fetched)
            encoding = "base64"
        else:
            content, complete = response.content, fetched.complete
            encoding = "raw"
        truncated = not complete or len(content) > max_bytes
        return ReadmeFetchResult(
            status=ReadmeStatus.TRUNCATED if truncated else ReadmeStatus.PRESENT,
            content=content[:max_bytes],
            downloaded_bytes=fetched.wire_bytes,
            encoding=encoding,
        )

    # --- request engine ------------------------------------------------------------

    async def _before_send(self, request: httpx.Request) -> None:
        """httpx request hook: runs before each HTTP request is sent (redirects too)."""
        base = self._http.base_url
        url = request.url
        if (url.scheme, url.host, url.port) != (base.scheme, base.host, base.port) or url.userinfo:
            raise PermanentGitHubError("GitHub redirected outside the configured API origin")
        self._budget.consume()  # raises BudgetExhaustedError before anything is sent
        if self._public_engine is not None:
            from git_affinity.api.limits import allow

            if not await allow(self._public_engine, "github", ""):
                raise RateLimitExhaustedError("Interactive GitHub request quota reached")
        self._requests += 1
        resource = infer_resource(request.url.path)
        self._by_resource[resource] = self._by_resource.get(resource, 0) + 1

    async def _execute(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        accept: str | None = None,
        body_limit: BodyLimit | None = None,
        ok_statuses: frozenset[int] = frozenset(),
    ) -> _Fetched:
        resource = infer_resource(path)
        max_retries = self._settings.github_max_retries
        retries = 0
        rate_limit_repeats = 0
        while True:
            attempt = retries + 1
            error: GitHubError | None
            fetched: _Fetched | None = None
            try:
                fetched = await self._attempt(
                    method, path, resource, params=params, accept=accept, body_limit=body_limit
                )
            except httpx.TimeoutException as exc:
                error = TransientGitHubError(
                    f"GitHub request timed out ({type(exc).__name__}) for {path}", url_path=path
                )
            except httpx.TransportError as exc:
                error = TransientGitHubError(
                    f"GitHub connection error ({type(exc).__name__}) for {path}", url_path=path
                )
            except httpx.TooManyRedirects as exc:
                self._failed_requests += 1
                raise PermanentGitHubError(f"too many redirects for {path}", url_path=path) from exc
            except httpx.DecodingError as exc:
                self._failed_requests += 1
                raise MalformedResponseError(
                    f"undecodable GitHub response body for {path}", url_path=path
                ) from exc
            else:
                status = fetched.response.status_code
                error = (
                    None
                    if status in ok_statuses
                    else classify_response(fetched.response, now=self._clock())
                )
                log.debug(
                    "github response",
                    extra={
                        "ctx": {
                            "method": method,
                            "resource": resource,
                            "status": status,
                            "attempt": attempt,
                        }
                    },
                )
                if error is None:
                    return fetched

            self._failed_requests += 1
            if isinstance(error, PermanentGitHubError):
                log.info(
                    "github permanent error",
                    extra={
                        "ctx": {
                            "method": method,
                            "resource": resource,
                            "status": error.status_code,
                            "attempt": attempt,
                            "error": type(error).__name__,
                        }
                    },
                )
                raise error
            if isinstance(error, RateLimitedError):
                log.warning(
                    "GitHub quota reached",
                    extra={"ctx": {"event": "github_rate_limited", "resource": resource}},
                )
            if retries >= max_retries:
                log.warning(
                    "github retries exhausted",
                    extra={
                        "ctx": {
                            "method": method,
                            "resource": resource,
                            "status": error.status_code,
                            "attempt": attempt,
                        }
                    },
                )
                raise RetryExhaustedError(
                    f"GitHub request {method} {path} failed after {attempt} attempts: {error}",
                    last_error=error,
                ) from error

            if isinstance(error, RateLimitedError) and fetched is not None:
                wait = compute_rate_limit_wait(fetched.response, self._clock(), rate_limit_repeats)
                if wait is None:  # defensive: classification and timing disagree
                    wait = backoff_delay(
                        retries,
                        base=self._settings.github_backoff_base_seconds,
                        cap=self._settings.github_backoff_max_seconds,
                        rng=self._rng,
                    )
                rate_limit_repeats += 1
                self._check_wait_cap(wait, error.resource or resource, path)
                self._rate_limit_waits += 1
                self._rate_limit_wait_seconds += wait
                reason = "secondary_rate_limit" if error.secondary else "primary_rate_limit"
            else:
                wait = backoff_delay(
                    retries,
                    base=self._settings.github_backoff_base_seconds,
                    cap=self._settings.github_backoff_max_seconds,
                    rng=self._rng,
                )
                reason = "transient"
            retries += 1
            self._retries += 1
            log.info(
                "github retry scheduled",
                extra={
                    "ctx": {
                        "method": method,
                        "resource": resource,
                        "status": error.status_code,
                        "attempt": attempt,
                        "wait": round(wait, 3),
                        "reason": reason,
                    }
                },
            )
            await self._sleep(wait)  # no semaphore is held here

    async def _attempt(
        self,
        method: str,
        path: str,
        resource: str,
        *,
        params: Mapping[str, str | int] | None,
        accept: str | None,
        body_limit: BodyLimit | None,
    ) -> _Fetched:
        async with AsyncExitStack() as stack:
            if resource == "search":
                # Held across the reset wait and the spacing sleep on purpose: it
                # serialises search. The global semaphore is only taken afterwards.
                await stack.enter_async_context(self._search_semaphore)
            await self._wait_for_known_reset(resource, path)
            if resource == "search":
                await self._search_pacer.wait_turn()
            async with self._semaphore:
                return await self._send(
                    method, path, params=params, accept=accept, body_limit=body_limit
                )
        raise AssertionError("unreachable")  # pragma: no cover

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None,
        accept: str | None,
        body_limit: BodyLimit | None,
    ) -> _Fetched:
        headers = {"Accept": accept} if accept else None
        async with self._http.stream(method, path, params=params, headers=headers) as response:
            if response.is_success:
                limit = body_limit(response) if body_limit else MAX_JSON_BODY_BYTES
            else:
                limit = body_limit(response) if body_limit else MAX_ERROR_BODY_BYTES
                limit = min(limit, MAX_ERROR_BODY_BYTES)
            buffer = bytearray()
            complete = True
            async for chunk in response.aiter_bytes():
                buffer.extend(chunk)
                if len(buffer) > limit:
                    complete = False
                    break
            # Bytes pulled from the network (pre content-decoding). A body that was
            # already loaded (never streamed, e.g. by some transports) reports 0, so
            # fall back to the bytes read.
            wire_bytes = response.num_bytes_downloaded or len(buffer)
            rebuilt_headers = [
                (key, value)
                for key, value in response.headers.multi_items()
                if key.lower() not in _STRIP_ON_REBUILD
            ]
            rebuilt = httpx.Response(
                response.status_code,
                headers=rebuilt_headers,
                content=bytes(buffer),
                request=response.request,
            )
        self._tracker.update(rebuilt.headers, path=rebuilt.request.url.path)
        return _Fetched(rebuilt, complete, wire_bytes)

    async def _wait_for_known_reset(self, resource: str, path: str) -> None:
        wait = self._tracker.required_wait(resource, self._clock())
        if wait <= 0:
            return
        self._check_wait_cap(wait, resource, path)
        self._rate_limit_waits += 1
        self._rate_limit_wait_seconds += wait
        log.info(
            "github rate limit exhausted, waiting for reset",
            extra={"ctx": {"resource": resource, "wait": round(wait, 3)}},
        )
        await self._sleep(wait)

    def _check_wait_cap(self, wait: float, resource: str, path: str) -> None:
        cap = self._settings.github_max_rate_limit_wait_seconds
        if wait > cap:
            log.warning(
                "github rate limit wait exceeds cap",
                extra={"ctx": {"resource": resource, "wait": round(wait, 3)}},
            )
            raise RateLimitExhaustedError(
                f"rate limit wait of {wait:.0f}s for {resource} ({path}) exceeds cap of {cap:.0f}s"
            )

    # --- parsing helpers -----------------------------------------------------------

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    @staticmethod
    def _malformed(fetched: _Fetched, reason: str) -> MalformedResponseError:
        path = fetched.response.request.url.path
        return MalformedResponseError(
            f"malformed GitHub response for {path}: {reason}",
            status_code=fetched.response.status_code,
            url_path=path,
        )

    def _json(self, fetched: _Fetched) -> Any:
        if not fetched.complete:
            raise self._malformed(fetched, "body exceeds size limit")
        try:
            return json.loads(fetched.response.content)
        except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
            raise self._malformed(fetched, "invalid JSON") from exc

    @staticmethod
    def _validate_repositories(raw_items: list[Any]) -> tuple[list[GitHubRepository], int]:
        items: list[GitHubRepository] = []
        malformed = 0
        for raw in raw_items:
            try:
                items.append(GitHubRepository.model_validate(raw))
            except ValidationError:
                malformed += 1
        if malformed:
            log.info("github items failed validation", extra={"ctx": {"malformed": malformed}})
        return items, malformed

    def _decode_base64_readme(self, fetched: _Fetched) -> tuple[bytes, bool]:
        """Decode a `{content, encoding: base64}` README envelope.

        Returns (decoded bytes, complete). If the envelope exceeded the read limit, the
        base64 prefix that did arrive is decoded and `complete` is False.
        """
        if fetched.complete:
            payload = self._json(fetched)
            if (
                not isinstance(payload, dict)
                or payload.get("encoding") != "base64"
                or not isinstance(payload.get("content"), str)
            ):
                raise self._malformed(fetched, "README JSON without base64 content")
            encoded = "".join(payload["content"].split()).encode("ascii", "ignore")
            try:
                return base64.b64decode(encoded, validate=True), True
            except (binascii.Error, ValueError) as exc:
                raise self._malformed(fetched, "invalid base64 README content") from exc
        match = _BASE64_CONTENT_RE.search(fetched.response.content)
        if match is None:
            raise self._malformed(fetched, "README JSON too large to decode")
        encoded = match.group(1).replace(b"\\n", b"").replace(b"\\r", b"").rstrip(b"=")
        encoded = encoded[: len(encoded) - len(encoded) % 4]
        try:
            return base64.b64decode(encoded, validate=True), False
        except (binascii.Error, ValueError) as exc:
            raise self._malformed(fetched, "invalid base64 README content") from exc
