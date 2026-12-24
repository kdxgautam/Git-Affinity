"""GitHub OAuth sign-in, session cookie, preferences and /api/popular (no network)."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from git_affinity.api import app as api
from git_affinity.api import auth
from git_affinity.config import Settings
from git_affinity.recommend.preferences import Preferences
from git_affinity.search.contract import RepositoryCard
from tests.unit.api.test_recommend_endpoints import FakeRS

SESSION_SECRET = "unit-test-session-secret"
CLIENT_SECRET = "unit-test-client-secret"
TOKEN = "gho_unit_test_token"
FETCH = {"X-Requested-With": "fetch"}


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "github_client_id": "cid",
        "github_client_secret": SecretStr(CLIENT_SECRET),
        "github_redirect_uri": "http://t/auth/github/callback",
        "session_secret": SecretStr(SESSION_SECRET),
    }
    return Settings(_env_file=None, **(values | overrides))


class GitHubFake:
    """Records requests to GitHub; serves token exchange, /user and revocation."""

    def __init__(self, token_body: dict[str, Any] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.token_body = token_body if token_body is not None else {"access_token": TOKEN}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == auth.TOKEN_URL:
            return httpx.Response(200, json=self.token_body)
        if url == auth.USER_URL:
            assert request.headers["authorization"] == f"Bearer {TOKEN}"
            return httpx.Response(
                200,
                json={
                    "id": 583231,
                    "login": "octocat",
                    "avatar_url": "https://avatars.githubusercontent.com/u/583231",
                },
            )
        if url == auth.REVOKE_URL.format(client_id="cid"):
            return httpx.Response(204)
        return httpx.Response(404)

    def by_url(self, url: str) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url) == url]


class FakePrefs:
    def __init__(self) -> None:
        self.rows: dict[int, tuple[str, Preferences]] = {}

    async def load(self, _engine: Any, github_id: int) -> Preferences | None:
        row = self.rows.get(github_id)
        return None if row is None else row[1]

    async def save(
        self, _engine: Any, github_id: int, login: str, prefs: Preferences
    ) -> Preferences:
        self.rows[github_id] = (login, prefs)
        return prefs


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHubFake:
    fake = GitHubFake()
    monkeypatch.setattr(
        auth, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake))
    )
    return fake


@pytest.fixture
def prefs(monkeypatch: pytest.MonkeyPatch) -> FakePrefs:
    fake = FakePrefs()
    monkeypatch.setattr(auth, "register_session", AsyncMock(return_value="actor"))
    monkeypatch.setattr(auth, "verify_session", AsyncMock(return_value="actor"))
    monkeypatch.setattr(auth, "hidden_repositories", AsyncMock(return_value=set()))
    monkeypatch.setattr(auth, "revoke_session", AsyncMock())
    monkeypatch.setattr(auth, "record", AsyncMock())
    monkeypatch.setattr(auth, "load_preferences", fake.load)
    monkeypatch.setattr(auth, "save_preferences", fake.save)
    monkeypatch.setitem(auth.auth_state, "engine", object())
    return fake


@pytest.fixture
def rs(monkeypatch: pytest.MonkeyPatch) -> FakeRS:
    fake = FakeRS()
    monkeypatch.setitem(api.state, "recommend", fake)
    monkeypatch.setattr(api, "limits", api._Limits())
    monkeypatch.setattr(auth, "_settings", _settings)
    return fake


@pytest.fixture
async def client(
    rs: FakeRS, github: GitHubFake, prefs: FakePrefs
) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://t"
    ) as c:
        yield c


def _session(uid: int = 7, login: str = "octocat", exp: int | None = None) -> str:
    exp = int(time.time()) + 3600 if exp is None else exp
    return auth.encode_session(
        SESSION_SECRET.encode(), auth.SessionUser(uid, login, "https://a/x.png", exp)
    )


async def _sign_in(c: httpx.AsyncClient) -> httpx.Response:
    login = await c.get("/auth/github/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    return await c.get("/auth/github/callback", params={"code": "abc", "state": state})


# --- OAuth flow ------------------------------------------------------------------------


async def test_login_redirects_with_state_and_no_scope(client: httpx.AsyncClient) -> None:
    r = await client.get("/auth/github/login")
    assert r.status_code == 302
    url = urlsplit(r.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == auth.AUTHORIZE_URL
    q = parse_qs(url.query)
    assert q["client_id"] == ["cid"] and q["allow_signup"] == ["true"]
    assert q["redirect_uri"] == ["http://t/auth/github/callback"]
    assert "scope" not in q
    assert len(q["state"][0]) >= 40
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{auth.STATE_COOKIE}={q['state'][0]};")
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=600" in cookie
    assert "Secure" not in cookie  # plain http test client
    https = await client.get("/auth/github/login", headers={"x-forwarded-proto": "https"})
    assert "Secure" in https.headers["set-cookie"]


async def test_callback_rejects_bad_state(client: httpx.AsyncClient, github: GitHubFake) -> None:
    await client.get("/auth/github/login")
    bad = await client.get("/auth/github/callback", params={"code": "abc", "state": "nope"})
    assert bad.status_code == 400
    assert (await client.get("/auth/github/callback", params={"code": "abc"})).status_code == 400
    client.cookies.clear()
    no_cookie = await client.get("/auth/github/callback", params={"code": "c", "state": "s"})
    assert no_cookie.status_code == 400
    assert github.requests == []  # nothing was sent to GitHub


async def test_callback_github_error_redirects_with_failure(
    client: httpx.AsyncClient, github: GitHubFake
) -> None:
    r = await client.get("/auth/github/callback", params={"error": "access_denied"})
    assert r.status_code == 302 and r.headers["location"] == auth.FAILED_URL
    assert auth.SESSION_COOKIE not in r.cookies and github.requests == []


async def test_callback_success_sets_session_and_revokes_token(
    client: httpx.AsyncClient, github: GitHubFake
) -> None:
    r = await _sign_in(client)
    assert r.status_code == 302 and r.headers["location"] == "/#recommend"
    cookies = r.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith(f"{auth.SESSION_COOKIE}="))
    assert "HttpOnly" in session and "SameSite=lax" in session and "Path=/" in session
    assert f"Max-Age={30 * 24 * 3600}" in session
    state_cleared = next(c for c in cookies if c.startswith(f"{auth.STATE_COOKIE}="))
    assert "Max-Age=0" in state_cleared
    # The token is never returned to the browser (cookie, headers or body).
    assert TOKEN not in json.dumps(dict(r.headers.items())) + r.text
    value = session.split(";")[0].split("=", 1)[1]
    payload = auth._b64d(value.split(".")[0])
    assert TOKEN.encode() not in payload
    assert set(json.loads(payload)) == {"uid", "login", "avatar", "exp", "nonce"}
    # Exchange, profile, then best-effort revocation with basic auth.
    exchange = github.by_url(auth.TOKEN_URL)[0]
    assert exchange.method == "POST" and exchange.headers["accept"] == "application/json"
    form = parse_qs(exchange.content.decode())
    assert form["code"] == ["abc"] and form["client_secret"] == [CLIENT_SECRET]
    revoke = github.by_url(auth.REVOKE_URL.format(client_id="cid"))
    assert len(revoke) == 1 and revoke[0].method == "DELETE"
    assert revoke[0].headers["authorization"].startswith("Basic ")
    assert json.loads(revoke[0].content) == {"access_token": TOKEN}
    me = (await client.get("/api/me")).json()
    assert me == {
        "authenticated": True,
        "login": "octocat",
        "avatar_url": "https://avatars.githubusercontent.com/u/583231",
        "preferences": None,
        "signin_available": True,
    }


async def test_callback_without_token_fails_softly(
    client: httpx.AsyncClient, github: GitHubFake
) -> None:
    github.token_body = {"error": "bad_verification_code"}
    r = await _sign_in(client)
    assert r.status_code == 302 and r.headers["location"] == auth.FAILED_URL
    assert github.by_url(auth.USER_URL) == []
    assert not (await client.get("/api/me")).json()["authenticated"]


async def test_disabled_without_secrets(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth, "_settings", lambda: _settings(session_secret=None))
    r = await client.get("/auth/github/login")
    assert r.status_code == 503 and "not configured" in r.json()["detail"]
    client.cookies.set(auth.SESSION_COOKIE, _session())
    me = (await client.get("/api/me")).json()
    assert me["authenticated"] is False and me["signin_available"] is False


# --- session cookie -------------------------------------------------------------------


async def test_tampered_or_expired_session_is_unauthenticated(
    client: httpx.AsyncClient,
) -> None:
    good = _session()
    client.cookies.set(auth.SESSION_COOKIE, good)
    assert (await client.get("/api/me")).json()["authenticated"] is True

    payload, sig = good.split(".")
    forged_body = json.loads(auth._b64d(payload)) | {"uid": 1, "login": "admin"}
    forged = auth._b64e(json.dumps(forged_body).encode()) + "." + sig
    expired = _session(exp=int(time.time()) - 1)
    other_key = auth.encode_session(
        b"another-secret", auth.SessionUser(7, "octocat", None, int(time.time()) + 60)
    )
    for value in (forged, expired, other_key, payload, "garbage", good + "x", "."):
        client.cookies.set(auth.SESSION_COOKIE, value)
        assert (await client.get("/api/me")).json()["authenticated"] is False, value
        assert (await client.get("/api/recommendations")).status_code == 401
        assert (await client.get("/api/recommendations/status")).status_code == 401


async def test_logout_requires_header_and_clears_cookie(client: httpx.AsyncClient) -> None:
    await _sign_in(client)
    assert (await client.get("/api/me")).json()["authenticated"] is True
    assert (await client.post("/auth/logout")).status_code == 403
    r = await client.post("/auth/logout", headers=FETCH)
    assert r.status_code == 204
    cleared = r.headers["set-cookie"]
    assert cleared.startswith(f"{auth.SESSION_COOKIE}=") and "Max-Age=0" in cleared
    assert (await client.get("/api/me")).json()["authenticated"] is False


# --- preferences ----------------------------------------------------------------------


async def test_preferences_require_session_header_and_valid_input(
    client: httpx.AsyncClient, prefs: FakePrefs
) -> None:
    body = {"interests": "observability", "languages": ["Go", " Rust ", "go"], "topics": ["otel"]}
    assert (await client.put("/api/me/preferences", json=body, headers=FETCH)).status_code == 401
    client.cookies.set(auth.SESSION_COOKIE, _session(uid=9))
    assert (await client.put("/api/me/preferences", json=body)).status_code == 403
    for bad in (
        {"interests": "x" * 301},
        {"languages": [f"l{i}" for i in range(9)]},
        {"languages": ["x" * 41]},
        {"topics": [f"t{i}" for i in range(13)]},
        {"topics": ["x" * 51]},
        {"topics": "not-a-list"},
        {"unknown": 1},
    ):
        r = await client.put("/api/me/preferences", json=bad, headers=FETCH)
        assert r.status_code == 422, bad
    assert prefs.rows == {}
    r = await client.put("/api/me/preferences", json=body, headers=FETCH)
    assert r.status_code == 200
    saved = {
        "interests": "observability",
        "languages": ["Go", "Rust"],
        "topics": ["otel"],
        "added_interests": [],
        "learning_goals": [],
        "declared_skills": [],
        "dismissed_topics": [],
        "corrections_version": 0,
    }
    assert r.json() == saved
    assert prefs.rows[9][0] == "octocat"
    assert (await client.get("/api/me")).json()["preferences"] == saved


# --- /api/recommendations with a session ------------------------------------------------


async def test_recommendations_use_session_user_and_saved_preferences(
    client: httpx.AsyncClient, rs: FakeRS, prefs: FakePrefs
) -> None:
    assert (await client.get("/api/recommendations")).status_code == 401
    assert (
        await client.get("/api/recommendations", params={"user": "bad name!"})
    ).status_code == 401
    assert (await client.get("/api/recommendations/status")).status_code == 401
    client.cookies.set(auth.SESSION_COOKIE, _session(uid=9))
    r = await client.get("/api/recommendations")
    assert r.status_code == 200 and r.json()["user"] == "octocat"
    assert rs.kw["login"] == "octocat" and rs.kw["languages"] == []

    prefs.rows[9] = ("octocat", Preferences(interests="tracing", languages=["Go"], topics=["otel"]))
    await client.get("/api/recommendations")
    assert (rs.kw["interests"], rs.kw["languages"], rs.kw["topics"]) == (
        "tracing",
        ["Go"],
        ["otel"],
    )
    # Explicit inputs override the saved preferences.
    await client.get("/api/recommendations", params={"topics": "cli"})
    assert rs.kw["topics"] == ["cli"] and rs.kw["interests"] is None
    # Client-supplied identities cannot redirect the profile or enrichment job.
    r = await client.get("/api/recommendations", params={"user": "torvalds"})
    assert r.status_code == 403 and rs.kw["login"] == "octocat"
    assert (
        await client.get("/api/recommendations/status", params={"user": "torvalds"})
    ).status_code == 403


# --- /api/popular ---------------------------------------------------------------------


async def test_popular_shape_cache_and_limits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str | None] = []

    async def fake_cards(language: str | None) -> list[RepositoryCard]:
        calls.append(language)
        return [
            RepositoryCard(
                repository_id=i,
                full_name=f"o/r{i}",
                html_url=f"https://github.com/o/r{i}",
                stargazers_count=100 - i,
                primary_language="Go",
                topics=["a", "b"],
                ingestion_source="search",
            )
            for i in range(30)
        ]

    monkeypatch.setattr(api, "_popular_cards", fake_cards)
    monkeypatch.setitem(api.state, "popular", {})
    r = await client.get("/api/popular")
    assert r.status_code == 200
    body = r.json()
    assert body["language"] is None and len(body["results"]) == 12
    assert set(body["results"][0]) == {
        "id",
        "full_name",
        "url",
        "description",
        "language",
        "license",
        "stars",
        "forks",
        "open_issues",
        "topics",
        "pushed_at",
        "score",
    }
    assert body["results"][0]["stars"] == 100 and body["results"][0]["score"] is None
    assert len((await client.get("/api/popular", params={"limit": 30})).json()["results"]) == 30
    await client.get("/api/popular", params={"language": "Go"})
    await client.get("/api/popular", params={"language": "go"})
    assert calls == [None, "Go"]  # cached per language, case-insensitively
    for bad in ({"limit": 0}, {"limit": 31}, {"language": "x" * 41}):
        assert (await client.get("/api/popular", params=bad)).status_code == 422
    monkeypatch.setattr(api.limits, "allow", lambda _c: False)
    assert (await client.get("/api/popular")).status_code == 429


async def test_custom_domain_session_and_redirects(
    monkeypatch: pytest.MonkeyPatch, rs: FakeRS, prefs: FakePrefs, github: GitHubFake
) -> None:
    from git_affinity.api.http_guard import RUN_HOSTS, HttpGuard

    site = "https://gitaffinity.kdxgautam.tech"
    callback = site + "/auth/github/callback"
    monkeypatch.setenv("GITHUB_REDIRECT_URI", callback)
    monkeypatch.setattr(auth, "_settings", lambda: _settings(github_redirect_uri=callback))
    erase = AsyncMock(return_value=True)
    monkeypatch.setattr(auth, "erase_account", erase)
    transport = httpx.ASGITransport(app=HttpGuard(api.app))
    async with httpx.AsyncClient(transport=transport, base_url=site) as c:
        for host in RUN_HOSTS:
            old = f"https://{host}"
            for page in ("/", "/privacy.html", "/terms.html", "/index.html"):
                r = await c.get(old + page + "?q=a%2Bb&lang=Go")
                assert r.status_code == 308
                assert r.headers["location"] == site + page + "?q=a%2Bb&lang=Go"
            login = await c.get(old + "/auth/github/login")
            assert login.headers["location"] == site + "/auth/github/login"
            assert "set-cookie" not in login.headers
            assert (await c.get(old + "/auth/github/callback?code=abc")).status_code == 400
            assert (await c.get(old + "/api/health")).status_code == 200
            for path in ("/api/ready", "/google4d16f22d302dc003.html", "/assets/logo.svg"):
                assert not (await c.get(old + path)).is_redirect
        assert (await c.get("https://other.example/")).status_code == 400
        login = await c.get("/auth/github/login")
        params = parse_qs(urlsplit(login.headers["location"]).query)
        assert params["redirect_uri"] == [callback]
        result = await c.get(callback, params={"state": params["state"][0], "code": "abc"})
        for response in (login, result):
            cookies = response.headers["set-cookie"].lower()
            assert "secure" in cookies and "httponly" in cookies and "samesite=lax" in cookies
            assert "domain=" not in cookies
        assert (await c.get("/api/recommendations")).json()["user"] == "octocat"
        assert (await c.get(old + "/api/recommendations")).status_code == 401
        headers = {**FETCH, "X-Confirm-Login": "octocat"}
        denied = await c.delete("/api/me", headers={**headers, "Origin": old})
        assert denied.status_code == 403
        erase.assert_not_awaited()
        deleted = await c.delete("/api/me", headers={**headers, "Origin": site})
        assert deleted.status_code == 204
        erase.assert_awaited_once()
        assert (await c.get("/api/recommendations")).status_code == 401
