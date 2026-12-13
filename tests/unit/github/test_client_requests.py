"""Request construction, response parsing, pagination and lifecycle."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from git_affinity.config import Settings
from git_affinity.errors import MalformedResponseError, PermanentGitHubError
from git_affinity.github import GitHubClient
from git_affinity.schemas.protocols import GitHubClientProtocol
from tests.fixtures.factories import (
    make_org_payload,
    make_repo_payload,
    make_search_payload,
)
from tests.unit.github.support import API, START_TIME, BuildClient, json_response, sequence

NEXT_LINK = (
    f'<{API}/search/repositories?q=x&page=2>; rel="next", '
    f'<{API}/search/repositories?q=x&page=10>; rel="last"'
)
LAST_PAGE_LINK = (
    f'<{API}/search/repositories?q=x&page=1>; rel="first", '
    f'<{API}/search/repositories?q=x&page=9>; rel="prev"'
)


async def test_client_satisfies_protocol(make_settings: Callable[..., Settings]) -> None:
    client: GitHubClientProtocol = GitHubClient(make_settings())  # checked by mypy
    assert isinstance(client, GitHubClient)
    await client.aclose()


def test_missing_token_is_rejected(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(RuntimeError, match="GITHUB_TOKEN"):
        GitHubClient(make_settings(github_token=None))


async def test_default_headers_and_search_params(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(
        sequence(json_response(200, make_search_payload([make_repo_payload()])))
    )
    await client.search_repositories("topic:cli is:public", page=3, per_page=50)

    request = recorder.requests[0]
    assert request.method == "GET"
    assert request.url.host == "api.github.com"
    assert request.url.path == "/search/repositories"
    assert request.headers["Authorization"] == "Bearer test-token-not-real"
    assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert request.headers["User-Agent"] == "git-affinity/0.1"
    params = dict(request.url.params)
    assert params == {"q": "topic:cli is:public", "per_page": "50", "page": "3"}  # best match


async def test_search_with_sort_sends_sort_and_order(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(sequence(json_response(200, make_search_payload([]))))
    await client.search_repositories("x", sort="updated", order="asc")
    params = recorder.requests[0].url.params
    assert (params["sort"], params["order"]) == ("updated", "asc")


async def test_timeout_and_limits_configured(make_settings: Callable[..., Settings]) -> None:
    async with GitHubClient(
        make_settings(github_request_timeout_seconds=12.5, github_max_concurrency=4)
    ) as client:
        http = client._http
        assert http.timeout == httpx.Timeout(12.5, connect=10.0)
        assert http.follow_redirects is True


@pytest.mark.parametrize(("link", "expected"), [(NEXT_LINK, True), (LAST_PAGE_LINK, False)])
async def test_search_has_next_from_link(
    build_client: BuildClient, link: str, expected: bool
) -> None:
    payload = make_search_payload([make_repo_payload(1), make_repo_payload(2, "b")], total_count=7)
    client, _, _ = build_client(sequence(json_response(200, payload, headers={"Link": link})))
    page = await client.search_repositories("x", page=2)
    assert page.has_next is expected
    assert page.page == 2
    assert page.total_count == 7
    assert [repo.id for repo in page.items] == [1, 2]
    assert page.fetched_at == datetime.fromtimestamp(START_TIME, UTC)
    assert page.fetched_at.tzinfo is not None


async def test_search_without_link_has_no_next(build_client: BuildClient) -> None:
    client, _, _ = build_client(sequence(json_response(200, make_search_payload([]))))
    page = await client.search_repositories("x")
    assert page.has_next is False
    assert page.items == []


async def test_search_counts_malformed_items(build_client: BuildClient) -> None:
    broken = make_repo_payload(2, "broken")
    del broken["owner"]
    payload = make_search_payload(
        [make_repo_payload(1), broken, make_repo_payload(3, "c", id="x")], incomplete=True
    )
    payload["items"].insert(2, "not-an-object")
    client, _, _ = build_client(sequence(json_response(200, payload)))
    page = await client.search_repositories("x")
    assert [repo.id for repo in page.items] == [1]
    assert page.malformed_items == 3
    assert page.incomplete_results is True


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="{not json"),
        httpx.Response(200, content=b"\xff\xfe\x00"),
        httpx.Response(200, json=[1, 2, 3]),
        httpx.Response(200, json={"items": []}),
        httpx.Response(200, json={"total_count": "7", "items": []}),
        httpx.Response(200, json={"total_count": 7, "items": {}}),
    ],
)
async def test_search_malformed_body(build_client: BuildClient, response: httpx.Response) -> None:
    client, recorder, _ = build_client(sequence(response))
    with pytest.raises(MalformedResponseError) as excinfo:
        await client.search_repositories("x")
    assert excinfo.value.url_path == "/search/repositories"
    assert recorder.calls == 1  # not retried


async def test_list_org_repositories(build_client: BuildClient) -> None:
    link = f'<{API}/organizations/1001/repos?page=2>; rel="next"'
    broken = make_repo_payload(9)
    broken["fork"] = "maybe"
    client, recorder, _ = build_client(
        sequence(json_response(200, [make_repo_payload(1), broken], headers={"Link": link}))
    )
    page = await client.list_organization_repositories("acme-labs", page=1, per_page=30)
    request = recorder.requests[0]
    assert request.url.path == "/orgs/acme-labs/repos"
    assert dict(request.url.params) == {
        "type": "public",
        "sort": "pushed",
        "per_page": "30",
        "page": "1",
    }
    assert [repo.id for repo in page.items] == [1]
    assert page.malformed_items == 1
    assert page.has_next is True


async def test_list_org_repositories_requires_array(build_client: BuildClient) -> None:
    client, _, _ = build_client(sequence(json_response(200, {"items": []})))
    with pytest.raises(MalformedResponseError):
        await client.list_organization_repositories("acme-labs")


async def test_get_organization_and_repository(build_client: BuildClient) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/orgs/acme-labs":
            return json_response(200, make_org_payload())
        return json_response(200, make_repo_payload())

    client, recorder, _ = build_client(handler)
    org = await client.get_organization("acme-labs")
    repo = await client.get_repository("acme-labs", "widget")
    assert org.login == "acme-labs"
    assert repo.full_name == "acme-labs/widget"
    assert [r.url.path for r in recorder.requests] == ["/orgs/acme-labs", "/repos/acme-labs/widget"]


async def test_schema_mismatch_is_malformed(build_client: BuildClient) -> None:
    client, _, _ = build_client(sequence(json_response(200, {"id": "nope"})))
    with pytest.raises(MalformedResponseError):
        await client.get_repository("acme-labs", "widget")
    with pytest.raises(MalformedResponseError):
        await client.get_organization("acme-labs")


async def test_redirect_is_followed(build_client: BuildClient) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/acme-labs/old-name":
            return httpx.Response(301, headers={"Location": f"{API}/repositories/5001"})
        return json_response(200, make_repo_payload())

    client, recorder, _ = build_client(handler)
    repo = await client.get_repository("acme-labs", "old-name")
    assert repo.id == 5001
    assert recorder.calls == 2
    assert recorder.requests[1].headers["Authorization"] == "Bearer test-token-not-real"
    assert client.stats.requests == 2  # each hop is an HTTP attempt


@pytest.mark.parametrize(
    ("owner", "name"),
    [
        ("../etc", "x"),
        ("acme", "a/b"),
        ("", "x"),
        ("..", "x"),
        ("acme", "."),
        ("acme labs", "x"),
        ("acme", "x?y=1"),
        ("acme", "x#y"),
        ("acme%2F", "x"),
        ("acmé", "x"),
    ],
)
async def test_invalid_path_segments_rejected(
    build_client: BuildClient, owner: str, name: str
) -> None:
    client, recorder, _ = build_client(sequence(json_response(200, make_repo_payload())))
    with pytest.raises(ValueError):
        await client.get_repository(owner, name)
    with pytest.raises(ValueError):
        await client.get_readme(owner, name)
    assert recorder.calls == 0


@pytest.mark.parametrize("login", ["", "a/b", "../x", "x y", "x\n"])
async def test_invalid_login_rejected(build_client: BuildClient, login: str) -> None:
    client, recorder, _ = build_client(sequence(json_response(200, make_org_payload())))
    with pytest.raises(ValueError):
        await client.get_organization(login)
    with pytest.raises(ValueError):
        await client.list_organization_repositories(login)
    assert recorder.calls == 0


async def test_invalid_paging_and_sort_rejected(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(sequence(json_response(200, make_search_payload([]))))
    with pytest.raises(ValueError):
        await client.search_repositories("x", per_page=101)
    with pytest.raises(ValueError):
        await client.search_repositories("x", page=0)
    with pytest.raises(ValueError):
        await client.search_repositories("x", sort="best")
    with pytest.raises(ValueError):
        await client.search_repositories("   ")
    with pytest.raises(ValueError):
        await client.list_organization_repositories("acme-labs", repo_type="weird")
    assert recorder.calls == 0


async def test_stats_by_resource_and_rate_limits(build_client: BuildClient) -> None:
    reset = int(START_TIME) + 3600

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/search/"):
            headers = {
                "x-ratelimit-resource": "search",
                "x-ratelimit-limit": "30",
                "x-ratelimit-remaining": "29",
                "x-ratelimit-reset": str(reset),
                "x-ratelimit-used": "1",
            }
            return json_response(200, make_search_payload([]), headers=headers)
        headers = {
            "x-ratelimit-resource": "core",
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "4990",
            "x-ratelimit-reset": str(reset),
            "x-ratelimit-used": "10",
        }
        return json_response(200, make_repo_payload(), headers=headers)

    client, _, _ = build_client(handler, ingest_max_requests=10)
    await client.search_repositories("x")
    await client.get_repository("acme-labs", "widget")
    await client.get_repository("acme-labs", "widget")
    stats = client.stats
    assert stats.requests == 3
    assert stats.by_resource == {"search": 1, "core": 2}
    assert stats.retries == 0
    assert stats.failed_requests == 0
    assert stats.budget_limit == 10
    assert stats.budget_remaining == 7
    assert stats.rate_limits["search"]["remaining"] == 29
    assert stats.rate_limits["core"] == {
        "limit": 5000,
        "remaining": 4990,
        "reset": reset,
        "used": 10,
    }


async def test_async_context_manager_closes(make_settings: Callable[..., Settings]) -> None:
    async with GitHubClient(make_settings()) as client:
        assert client.is_closed is False
    assert client.is_closed is True


async def test_aclose_closes(make_settings: Callable[..., Settings]) -> None:
    client = GitHubClient(make_settings())
    await client.aclose()
    assert client.is_closed is True


async def test_stable_repository_identity(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(sequence(json_response(200, make_repo_payload())))
    assert (await client.repository_by_id(5001)).id == 5001
    assert recorder.requests[0].url.path == "/repositories/5001"
    with pytest.raises(MalformedResponseError, match="id mismatch"):
        await client.repository_by_id(99)


@pytest.mark.parametrize(
    "target",
    [
        "https://other.example/repo",
        "http://api.github.com/repo",
        "https://api.github.com:4433/repo",
    ],
)
async def test_redirect_must_stay_on_configured_origin(
    build_client: BuildClient, target: str
) -> None:
    client, recorder, _ = build_client(sequence(httpx.Response(302, headers={"Location": target})))
    with pytest.raises(PermanentGitHubError, match="configured API origin"):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == client.stats.requests == 1
