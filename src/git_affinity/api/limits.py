"""PostgreSQL quotas for public operations. Never persist client addresses or logins."""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import get_settings
from git_affinity.db.abuse import take

log = logging.getLogger(__name__)

# Fixed windows. The local rolling guard remains as an early load shedder.
_LIMITS = {
    "oauth": (5, 60),
    "recommend": (12, 60),
    "status": (45, 60),
    "similar": (10, 60),
    "feedback": (5, 60),
    "analytics": (60, 60),
    "rec_feedback": (60, 60),
    "bookmarks": (60, 60),
    "preferences": (30, 60),
    "profile": (2, 300),
    "github": (50, 60),
    "query": (int(os.environ.get("PUBLIC_DAILY_EMBED_CAP", "2000")), 86400),
}


def client_identity(request: Request) -> str:
    """Only the address appended by Cloud Run is authoritative in production."""
    address = request.client.host if request.client else ""
    if os.environ.get("K_SERVICE"):
        address = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1].strip() or address
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    if isinstance(ip, ipaddress.IPv6Address):
        # Do not grant a fresh allowance for every IPv6 interface address.
        return str(ip.ipv4_mapped or ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


async def allow(engine: AsyncEngine, action: str, identity: str) -> bool:
    maximum, seconds = _LIMITS[action]
    if action in ("github", "query"):
        key = action
    else:
        secret = get_settings().session_secret
        # Without a shared signing secret use a single anonymous bucket. Storing
        # unkeyed address or login hashes would enable dictionary matching.
        token = (
            hmac.digest(
                secret.get_secret_value().encode(), f"quota:{action}:{identity}".encode(), "sha256"
            ).hex()
            if secret
            else "anonymous"
        )
        key = f"{action}:{token}"
    permitted = await take(engine, key, maximum, seconds)
    if not permitted and action in ("github", "query"):
        event = "github_rate_limited" if action == "github" else "embedding_budget_exhausted"
        log.warning(
            "shared request quota reached", extra={"ctx": {"event": event, "scope": action}}
        )
    return permitted
