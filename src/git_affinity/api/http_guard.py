"""Small ASGI boundary for the public API and static site."""

import os
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

OFFICIAL_HOST = "gitaffinity.kdxgautam.tech"
RUN_HOSTS = {
    "git-affinity-765180907510.asia-southeast1.run.app",
    "git-affinity-cmwmtqckja-as.a.run.app",
}
PUBLIC_PAGES = {"/", "/index.html", "/privacy.html", "/terms.html"}


MAX_BODY = 16 * 1024
MAX_QUERY = 8192
SECURITY = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Strict-Transport-Security": "max-age=31536000",
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self'; script-src 'self' https://static.cloudflareinsights.com; "
        "connect-src 'self' https://cloudflareinsights.com; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https://avatars.githubusercontent.com https://github.com"
    ),
}


class HttpGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        # Deploy sets the callback and Vite origin together in a single revision.
        callback = urlsplit(os.getenv("GITHUB_REDIRECT_URI", ""))
        self.primary = callback.hostname if callback.scheme == "https" else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        headers = Headers(scope=scope)
        private = path.startswith(
            ("/auth/", "/api/me", "/api/recommendations", "/api/feedback", "/api/events")
        )

        async def secure(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out.update(SECURITY)
                if path.startswith(("/api/", "/auth/")):
                    out["X-Robots-Tag"] = "noindex, nofollow"
                if private:
                    out["Cache-Control"] = "no-store"
                if message["status"] == 429:
                    out.setdefault("Retry-After", "60")
            await send(message)

        async def reject(status: int, detail: str) -> None:
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, secure)

        if len(scope["query_string"]) > MAX_QUERY:
            await reject(414, "URL too long.")
            return
        if self.primary in RUN_HOSTS | {OFFICIAL_HOST}:
            host = headers.get("host", "").lower().removesuffix(":443")
            if host not in RUN_HOSTS and host != OFFICIAL_HOST:
                await reject(400, "Unknown host.")
                return
            if host != self.primary and scope["method"] in {"GET", "HEAD"}:
                # Issue state only on the callback host. Never forward an OAuth code.
                if path == "/auth/github/login":
                    await RedirectResponse(f"https://{self.primary}{path}", 302)(
                        scope, receive, secure
                    )
                    return
                if self.primary == OFFICIAL_HOST and path in PUBLIC_PAGES:
                    query = scope["query_string"].decode("latin-1")
                    target = f"https://{OFFICIAL_HOST}{path}"
                    await RedirectResponse(
                        target + ("?" + query if query else ""),
                        308,
                        headers={"Cache-Control": "no-store"},
                    )(scope, receive, secure)
                    return
        length = headers.get("content-length", "0")
        if (
            not length.isascii()
            or not length.isdecimal()
            or len(length) > 10
            or int(length) > MAX_BODY
        ):
            await reject(413, "Request too large.")
            return
        if scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = headers.get("origin")
            expected = f"{scope['scheme']}://{headers.get('host', '')}"
            if (origin and origin != expected) or headers.get("sec-fetch-site") == "cross-site":
                await reject(403, "Cross-site writes are not allowed.")
                return
            body = bytearray()
            while True:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                chunk = msg.get("body", b"")
                if len(body) + len(chunk) > MAX_BODY:
                    await reject(413, "Request too large.")
                    return
                body.extend(chunk)
                if not msg.get("more_body"):
                    break
            delivered = False

            async def bounded() -> Message:
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            await self.app(scope, bounded, secure)
            return
        await self.app(scope, receive, secure)
