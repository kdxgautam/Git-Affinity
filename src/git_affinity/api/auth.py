"""GitHub OAuth sign-in, signed session cookie and saved preferences.

Endpoints:
- GET  /auth/github/login     -> 302 to GitHub (no scope: public profile only)
- GET  /auth/github/callback  -> verifies state, reads the public profile, revokes the
                                 token, sets `ga_session`, 302 to /#recommend
- POST /auth/logout           -> 204, clears the session (needs X-Requested-With: fetch)
- GET  /api/me                -> {authenticated, login, avatar_url, preferences}
- PUT  /api/me/preferences    -> saves {interests, languages, topics}

The GitHub access token is used for one profile request and then revoked; it is never
stored, logged or sent to the browser. The session cookie is
base64url(json payload) "." base64url(HMAC-SHA256(SESSION_SECRET, payload)), verified with
a constant-time comparison, expiry check and revocable session registry. Sign-in is disabled
(503 / unauthenticated) unless GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET and SESSION_SECRET
are configured.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.background import BackgroundTask

from git_affinity.api.bookmarks import router as bookmarks_router
from git_affinity.api.insights import VISITOR_COOKIE, record, visitor_key
from git_affinity.api.insights import router as insights_router
from git_affinity.config import Settings, get_settings
from git_affinity.db.sessions import (
    SessionScope as SessionScope,
)
from git_affinity.db.sessions import (
    erase_account,
    register_session,
    revoke_session,
    verify_session,
)
from git_affinity.db.sessions import (
    hidden_repositories as hidden_repositories,
)
from git_affinity.recommend.preferences import Preferences, load_preferences, save_preferences

log = logging.getLogger("git_affinity.api.auth")

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105 - URL, not a secret
USER_URL = "https://api.github.com/user"
REVOKE_URL = "https://api.github.com/applications/{client_id}/token"
STATE_COOKIE = "ga_oauth_state"
STATE_MAX_AGE = 600
SESSION_COOKIE = "ga_session"
CSRF_HEADER, CSRF_VALUE = "x-requested-with", "fetch"
HTTP_TIMEOUT_SECONDS = 10.0
DONE_URL = "/#recommend"
FAILED_URL = "/?signin=failed#recommend"
_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")

router = APIRouter()
# Set by the app lifespan (`configure`); tests replace it with a fake.
auth_state: dict[str, Any] = {}


def configure(engine: Any) -> None:
    auth_state["engine"] = engine
    auth_state["quota_engine"] = engine


def _settings() -> Settings:
    return get_settings()


def _http_client() -> httpx.AsyncClient:
    """All GitHub calls go through this factory (tests substitute a MockTransport)."""
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS)


@dataclass(frozen=True)
class OAuthConfig:
    client_id: str
    client_secret: str
    session_secret: bytes
    redirect_uri: str | None
    max_age: int


def _config() -> OAuthConfig | None:
    s = _settings()
    secret = s.github_client_secret.get_secret_value() if s.github_client_secret else ""
    session = s.session_secret.get_secret_value() if s.session_secret else ""
    if not s.github_client_id or not secret or not session:
        return None
    return OAuthConfig(
        s.github_client_id,
        secret,
        session.encode(),
        s.github_redirect_uri or None,
        s.session_max_age_seconds,
    )


def _require_config() -> OAuthConfig:
    cfg = _config()
    if cfg is None:
        raise HTTPException(status_code=503, detail="GitHub sign-in is not configured.")
    return cfg


# --- session cookie -----------------------------------------------------------------


@dataclass(frozen=True)
class SessionUser:
    uid: int
    login: str
    avatar: str | None
    exp: int


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _sign(secret: bytes, payload: str) -> str:
    return _b64e(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())


def encode_session(secret: bytes, user: SessionUser) -> str:
    body = {
        "uid": user.uid,
        "login": user.login,
        "avatar": user.avatar,
        "exp": user.exp,
        "nonce": secrets.token_hex(24),
    }
    payload = _b64e(json.dumps(body, separators=(",", ":")).encode())
    return f"{payload}.{_sign(secret, payload)}"


def decode_session(secret: bytes, value: str, now: float | None = None) -> SessionUser | None:
    payload, sep, signature = value.partition(".")
    if not sep or not payload or not signature:
        return None
    try:
        expected = _sign(secret, payload)
    except UnicodeEncodeError:
        return None
    if not hmac.compare_digest(expected.encode(), signature.encode("utf-8", "replace")):
        return None
    try:
        data = json.loads(_b64d(payload))
    except (binascii.Error, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    uid, login, avatar, exp = (data.get(k) for k in ("uid", "login", "avatar", "exp"))
    if (
        not isinstance(uid, int)
        or isinstance(uid, bool)
        or not isinstance(login, str)
        or not _LOGIN.match(login)
        or not (avatar is None or isinstance(avatar, str))
        or not isinstance(exp, int)
        or exp <= (time.time() if now is None else now)
    ):
        return None
    return SessionUser(uid, login, avatar, exp)


def current_user(request: Request) -> SessionUser | None:
    """Verify signature only. Endpoints must use session_user to check revocation."""
    value = request.cookies.get(SESSION_COOKIE)
    if not value:
        return None
    cfg = _config()
    if cfg is None:
        return None
    return decode_session(cfg.session_secret, value)


async def issue_session(engine: AsyncEngine, user: SessionUser, cookie: str) -> str:
    return await register_session(engine, user.uid, user.login, user.exp, cookie)


async def session_user(request: Request) -> SessionUser | None:
    user = current_user(request)
    if user is None:
        return None
    actor = await verify_session(auth_state["engine"], request.cookies[SESSION_COOKIE])
    if not actor:
        return None
    request.state.actor = actor
    return user


async def visible_recommendations(user: SessionUser, results: list[Any]) -> list[Any]:
    hidden = await hidden_repositories(auth_state["engine"], user.uid)
    return [r for r in results if r.repository_id not in hidden]


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return (proto or request.url.scheme) == "https"


def _clear(response: Response, request: Request, name: str) -> None:
    response.delete_cookie(name, path="/", secure=_is_https(request), httponly=True, samesite="lax")


def _require_fetch_header(request: Request) -> None:
    if request.headers.get(CSRF_HEADER, "").lower() != CSRF_VALUE:
        raise HTTPException(status_code=403, detail="Missing X-Requested-With: fetch header.")


# --- OAuth flow -----------------------------------------------------------------------


def _redirect_uri(request: Request, cfg: OAuthConfig) -> str:
    if cfg.redirect_uri:
        return cfg.redirect_uri
    url = request.url_for("github_callback")
    return str(url.replace(scheme="https")) if _is_https(request) else str(url)


@router.get("/auth/github/login", include_in_schema=False)
async def github_login(request: Request) -> RedirectResponse:
    cfg = _require_config()
    state = secrets.token_urlsafe(32)
    query = urlencode(
        {
            "client_id": cfg.client_id,
            "redirect_uri": _redirect_uri(request, cfg),
            "state": state,
            "allow_signup": "true",
        }
    )
    response = RedirectResponse(f"{AUTHORIZE_URL}?{query}", status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_MAX_AGE,
        path="/",
        secure=_is_https(request),
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _failed(request: Request, reason: str) -> RedirectResponse:
    log.warning("github sign-in failed", extra={"ctx": {"reason": reason}})
    response = RedirectResponse(FAILED_URL, status_code=302)
    _clear(response, request, STATE_COOKIE)
    return response


async def _exchange_and_fetch(
    cfg: OAuthConfig, code: str, redirect_uri: str
) -> dict[str, Any] | None:
    """Code -> token -> public profile; the token is revoked before returning."""
    async with _http_client() as http:
        resp = await http.post(
            TOKEN_URL,
            headers={"Accept": "application/json"},
            data={
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        body = resp.json() if resp.status_code == 200 else {}
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            return None
        try:
            user = await http.get(
                USER_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            data = user.json() if user.status_code == 200 else None
        finally:
            await _revoke(http, cfg, token)
    return data if isinstance(data, dict) else None


async def _revoke(http: httpx.AsyncClient, cfg: OAuthConfig, token: str) -> None:
    try:
        resp = await http.request(
            "DELETE",
            REVOKE_URL.format(client_id=cfg.client_id),
            auth=(cfg.client_id, cfg.client_secret),
            headers={"Accept": "application/vnd.github+json"},
            json={"access_token": token},
        )
        if resp.status_code != 204:
            log.warning("token revoke failed", extra={"ctx": {"status": resp.status_code}})
    except httpx.HTTPError as exc:
        log.warning("token revoke failed", extra={"ctx": {"error": type(exc).__name__}})


@router.get("/auth/github/callback", name="github_callback", include_in_schema=False)
async def github_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    cfg = _require_config()
    if error:
        return _failed(request, "github_error")
    expected = request.cookies.get(STATE_COOKIE, "")
    if (
        not state
        or not expected
        or not hmac.compare_digest(
            state.encode("utf-8", "replace"), expected.encode("utf-8", "replace")
        )
    ):
        raise HTTPException(status_code=400, detail="Invalid or expired sign-in state.")
    if not code or len(code) > 200:
        raise HTTPException(status_code=400, detail="Missing authorization code.")
    from git_affinity.api.limits import allow, client_identity

    quota = auth_state.get("quota_engine")
    if quota is not None and not await allow(quota, "oauth", client_identity(request)):
        raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.")
    try:
        profile = await _exchange_and_fetch(cfg, code, _redirect_uri(request, cfg))
    except (httpx.HTTPError, ValueError) as exc:
        return _failed(request, type(exc).__name__)
    if profile is None:
        return _failed(request, "exchange")
    uid, login, avatar = profile.get("id"), profile.get("login"), profile.get("avatar_url")
    if (
        type(uid) is not int
        or not 0 < uid < 2**63
        or not isinstance(login, str)
        or not _LOGIN.fullmatch(login)
    ):
        return _failed(request, "profile")
    if not (
        isinstance(avatar, str)
        and avatar.startswith("https://avatars.githubusercontent.com/")
        and len(avatar) <= 512
    ):
        avatar = None
    user = SessionUser(uid, login, avatar, int(time.time()) + cfg.max_age)
    cookie = encode_session(cfg.session_secret, user)
    actor = await issue_session(auth_state["engine"], user, cookie)
    response = RedirectResponse(
        DONE_URL,
        status_code=302,
        background=BackgroundTask(record, auth_state["engine"], actor, True, [{"event": "signin"}]),
    )
    _clear(response, request, STATE_COOKIE)
    response.set_cookie(
        SESSION_COOKIE,
        cookie,
        max_age=cfg.max_age,
        path="/",
        secure=_is_https(request),
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    log.info("github sign-in", extra={"ctx": {"event": "signin"}})
    return response


@router.post("/auth/logout", status_code=204, include_in_schema=False)
async def logout(request: Request) -> Response:
    _require_fetch_header(request)
    if current_user(request):
        await revoke_session(auth_state["engine"], request.cookies[SESSION_COOKIE])
    response = Response(status_code=204)
    _clear(response, request, SESSION_COOKIE)
    return response


# --- current user and preferences ------------------------------------------------------


async def saved_preferences(user: SessionUser) -> Preferences | None:
    return await load_preferences(auth_state["engine"], user.uid)


@router.get("/api/me")
async def me(request: Request) -> JSONResponse:
    user = await session_user(request)
    if user is None:
        body: dict[str, Any] = {
            "authenticated": False,
            "login": None,
            "avatar_url": None,
            "preferences": None,
            "signin_available": _config() is not None,
        }
    else:
        prefs = await saved_preferences(user)
        body = {
            "authenticated": True,
            "login": user.login,
            "avatar_url": user.avatar,
            "preferences": None if prefs is None else prefs.model_dump(),
            "signin_available": True,
        }
    response = JSONResponse(body, headers={"Cache-Control": "no-store"})
    if user is None and SESSION_COOKIE in request.cookies:
        _clear(response, request, SESSION_COOKIE)
    return response


@router.put("/api/me/preferences")
async def put_preferences(request: Request) -> JSONResponse:
    user = await session_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
    _require_fetch_header(request)
    from git_affinity.api.limits import allow

    quota = auth_state.get("quota_engine")
    if quota is not None and not await allow(quota, "preferences", f"user:{user.uid}"):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    raw = await request.body()
    if len(raw) > 8192:
        raise HTTPException(status_code=413, detail="Request body too large.")
    try:
        prefs = Preferences.model_validate_json(raw)
    except ValidationError as exc:
        errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)
    saved = await save_preferences(auth_state["engine"], user.uid, user.login, prefs)
    # Invalidate & recompute cached developer profile deterministically ($0, no GitHub call).
    from git_affinity.recommend.dev_profile import recompute_from_cached_evidence

    try:
        await recompute_from_cached_evidence(auth_state["engine"], user.uid, user.login, saved)
    except Exception as exc:
        log.warning("profile recompute skipped", extra={"ctx": {"error": type(exc).__name__}})
    return JSONResponse(saved.model_dump(), headers={"Cache-Control": "no-store"})


@router.delete("/api/me", status_code=204)
async def delete_account(request: Request) -> Response:
    _require_fetch_header(request)
    user = await session_user(request)
    if user is None:
        raise HTTPException(401, "Sign in with GitHub first.")
    if request.headers.get("X-Confirm-Login") != user.login:
        raise HTTPException(409, "Your account changed. Reload before deleting.")
    if not await erase_account(
        auth_state["engine"], user.uid, request.cookies[SESSION_COOKIE], visitor_key(request)
    ):
        raise HTTPException(401, "Session expired.")
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    for name in (SESSION_COOKIE, STATE_COOKIE, VISITOR_COOKIE):
        _clear(response, request, name)
    return response


router.include_router(insights_router)
router.include_router(bookmarks_router)
