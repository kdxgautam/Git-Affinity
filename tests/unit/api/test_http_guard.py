from collections.abc import AsyncIterator

import httpx
import pytest

from git_affinity.api.app import app
from git_affinity.api.http_guard import MAX_BODY, MAX_QUERY


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://site.test"
    ) as client:
        yield client


async def test_private_headers_and_write_origins(http: httpx.AsyncClient) -> None:
    me = await http.get("/api/me")
    assert me.headers["cache-control"] == "no-store"
    assert "noindex" in me.headers["x-robots-tag"]
    assert "frame-ancestors 'none'" in me.headers["content-security-policy"]
    assert (
        "script-src 'self' https://static.cloudflareinsights.com"
        in me.headers["content-security-policy"]
    )
    assert (
        "connect-src 'self' https://cloudflareinsights.com" in me.headers["content-security-policy"]
    )
    assert me.headers["x-content-type-options"] == "nosniff"
    assert me.headers["referrer-policy"] == "no-referrer"
    assert "strict-transport-security" in me.headers
    foreign = {"origin": "https://external.test", "x-requested-with": "fetch"}
    assert (await http.post("/auth/logout", headers=foreign)).status_code == 403
    preflight = await http.options("/api/me", headers=foreign)
    assert "access-control-allow-origin" not in preflight.headers
    valid = {"origin": "https://site.test", "x-requested-with": "fetch"}
    assert (await http.post("/auth/logout", headers=valid)).status_code == 204
    assert (await http.get("/api/feedback")).status_code == 404
    assert (await http.get("/api/events")).status_code == 404


async def test_bounded_input_with_and_without_length(http: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"a" * MAX_BODY
        yield b"b"

    for body in (chunks(), b"x" * (MAX_BODY + 1)):
        r = await http.post("/api/feedback", content=body)
        assert r.status_code == 413
        assert "noindex" in r.headers["x-robots-tag"]
    assert (await http.get("/api/search?q=" + "x" * MAX_QUERY)).status_code == 414


async def test_head_requests_supported_on_spa_and_static_assets(
    http: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from pathlib import Path

    from git_affinity.api import app as api_module

    static_dir = Path(str(tmp_path))
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    brand = static_dir / "brand"
    brand.mkdir()
    (brand / "og-image.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr(api_module, "STATIC_DIR", static_dir)

    root = await http.head("/")
    assert root.status_code == 200
    assert root.content == b""

    img = await http.head("/brand/og-image.png")
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"
    assert img.content == b""
