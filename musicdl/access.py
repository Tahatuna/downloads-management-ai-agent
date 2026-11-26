"""Request guard: Host allowlist, CSRF header and Origin check, security headers."""
from __future__ import annotations

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = b"x-requested-with"
MAX_BODY_BYTES = 1_000_000  # the largest legitimate request is a pasted list, about 600 KB

SECURITY_HEADERS = [
    (b"content-security-policy", b"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                 b"media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                 b"form-action 'self'"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
]


def _host_ok(h: dict[bytes, bytes]) -> bool:
    host = h.get(b"host", b"").decode("latin-1").lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0]
    return host in ALLOWED_HOSTS


def _too_large(h: dict[bytes, bytes]) -> bool:
    length = h.get(b"content-length", b"")
    return length.isdigit() and int(length) > MAX_BODY_BYTES


def _origin_ok(h: dict[bytes, bytes]) -> bool:
    origin = h.get(b"origin")
    if origin is None:
        return True
    return origin.decode("latin-1").split("://", 1)[-1].lower() == h.get(b"host", b"").decode("latin-1").lower()


class AccessMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = {k.lower(): v for k, v in scope.get("headers", [])}
        path = scope["path"]

        async def send_wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), *SECURITY_HEADERS]
                if path.startswith("/api/"):
                    if path.endswith("/thumb"):  # revalidated by ETag; the UI adds ?v=<updated_at> on change
                        headers.append((b"cache-control", b"no-cache"))
                    elif not path.endswith("/media"):  # media files may be cached by the browser
                        headers.append((b"cache-control", b"no-store"))
                else:
                    headers.append((b"cache-control", b"no-cache"))
                message["headers"] = headers
            await send(message)

        async def deny(code: int, detail: str) -> None:
            body = json.dumps({"detail": detail}).encode()
            await send_wrapped({"type": "http.response.start", "status": code,
                                "headers": [(b"content-type", b"application/json"),
                                            (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})

        if not _host_ok(h):
            return await deny(421, "Unknown host")
        if scope["method"] not in SAFE_METHODS and (h.get(CSRF_HEADER) is None or not _origin_ok(h)):
            return await deny(403, "Cross-site request blocked")
        if scope["method"] not in SAFE_METHODS and _too_large(h):
            return await deny(413, "Request too large")
        await self.app(scope, receive, send_wrapped)
