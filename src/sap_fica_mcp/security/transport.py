"""Bound body buffering before SDK parsing, and a process-wide request budget."""

import asyncio
import time
from collections import deque
from starlette.types import ASGIApp, Receive, Scope, Send, Message
from starlette.responses import JSONResponse


class RequestLimits:
    def __init__(self, app: ASGIApp, max_bytes: int = 65536, per_minute: int = 600) -> None:
        self.app, self.max_bytes, self.per_minute = app, max_bytes, per_minute
        self.times: deque[float] = deque()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != "/mcp":
            await self.app(scope, receive, send)
            return
        now = time.monotonic()
        while self.times and self.times[0] < now - 60:
            self.times.popleft()
        if len(self.times) >= self.per_minute:
            await JSONResponse({"error": "rate_limited"}, 429)(scope, receive, send)
            return
        self.times.append(now)
        body = bytearray()
        try:
            async with asyncio.timeout(10):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > self.max_bytes:
                        await JSONResponse({"error": "request_too_large"}, 413)(
                            scope, receive, send
                        )
                        return
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await JSONResponse({"error": "request_timeout"}, 408)(scope, receive, send)
            return
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
