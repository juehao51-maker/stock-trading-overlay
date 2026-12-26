"""CORS for Chrome/Edge extensions, Trading 212, and local demo pages."""

from __future__ import annotations

import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

ALLOWED_ORIGIN_RES = [
    re.compile(r"^chrome-extension://[a-p]{32}$"),
    re.compile(r"^chrome-extension://.+$"),
    re.compile(r"^edge-extension://.+$"),
    re.compile(r"^https://app\.trading212\.com$"),
    re.compile(r"^http://127\.0\.0\.1(?::\d+)?$"),
    re.compile(r"^http://localhost(?::\d+)?$"),
]


def origin_allowed(origin: str | None) -> bool:
    if not origin:
        return False
    return any(pattern.match(origin) for pattern in ALLOWED_ORIGIN_RES)


class ExtensionCORSMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        origin = headers.get("origin")
        method = scope.get("method", "GET")

        if method == "OPTIONS" and origin_allowed(origin):
            response_headers = [
                (b"access-control-allow-origin", origin.encode("latin-1")),
                (b"access-control-allow-methods", b"GET,POST,OPTIONS"),
                (
                    b"access-control-allow-headers",
                    b"content-type,authorization,cache-control,x-t212-overlay-action",
                ),
                (b"access-control-max-age", b"600"),
                (b"vary", b"Origin"),
                (b"content-length", b"0"),
            ]
            await send({"type": "http.response.start", "status": 204, "headers": response_headers})
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start" and origin_allowed(origin):
                mutable = MutableHeaders(scope=message)
                mutable["Access-Control-Allow-Origin"] = origin or ""
                mutable["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
                mutable["Access-Control-Allow-Headers"] = "content-type,authorization,cache-control,x-t212-overlay-action"
                mutable["Vary"] = "Origin"
            await send(message)

        await self.app(scope, receive, send_with_cors)
