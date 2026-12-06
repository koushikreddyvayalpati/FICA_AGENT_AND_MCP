"""Local workspace and SSO gateway deployment for the same read-only chat UI."""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager, suppress
from functools import partial
from pathlib import Path
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from sap_fica_mcp.clients.agent import load_agent_env
from sap_fica_mcp.clients.connection import user_session
from sap_fica_mcp.clients.progress import progress_sink
from sap_fica_mcp.clients.studio import live_request
from sap_fica_mcp.clients.ui_sessions import SessionInputError, UISessions
from sap_fica_mcp.observability.telemetry import events as telemetry_events
from sap_fica_mcp.observability.telemetry import latency
from sap_fica_mcp.security.authentication import JWTVerifier, VerifiedToken
from sap_fica_mcp.settings import Settings

sessions = UISessions()

WEB = Path(__file__).with_name("web")


async def index(request: Request) -> Response:
    name = request.path_params.get("name", "index.html")
    if name not in {"index.html", "app.js", "style.css"}:
        return Response(status_code=404)
    return FileResponse(
        WEB / name,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'",
        },
    )


def same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    settings = getattr(request.app.state, "production_settings", None)
    if settings is not None:
        return origin in settings.allowed_origins
    return origin == str(request.base_url).rstrip("/")


class Admission:
    """Per-worker active-stream limits. No queue or dormant per-user state."""

    def __init__(self, total: int, per_user: int) -> None:
        self.total, self.per_user = total, per_user
        self.active = 0
        self.users: dict[tuple[str, str], int] = {}

    def enter(self, key: tuple[str, str]) -> bool:
        count = self.users.get(key, 0)
        if self.active >= self.total or count >= self.per_user:
            return False
        self.active += 1
        self.users[key] = count + 1
        return True

    def leave(self, key: tuple[str, str]) -> None:
        self.active -= 1
        self.users[key] -= 1
        if self.users[key] == 0:
            del self.users[key]


async def chat(request: Request) -> Response:
    # JSON plus same-origin checking prevents another site from issuing local SAP reads.
    if not same_origin(request):
        return JSONResponse({"error": "Same-origin requests required"}, status_code=403)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        return JSONResponse({"error": "JSON required"}, status_code=415)
    settings = getattr(request.app.state, "production_settings", None)
    verified = None
    if settings is not None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token and not any(c.isspace() for c in token):
            verified = await request.app.state.verifier.verify_token(token)
        if not isinstance(verified, VerifiedToken):
            return JSONResponse(
                {"error": "Your sign-in is missing or expired. Sign in again."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 200000:
            return JSONResponse({"error": "Request too large"}, status_code=413)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise TypeError
        resume_token = payload.get("resume_token")
        if resume_token is not None and (
            not isinstance(resume_token, str) or not 20 <= len(resume_token) <= 100
        ):
            raise ValueError
        messages = payload["messages"]
        if (
            not isinstance(messages, list)
            or not 1 <= len(messages) <= 40
            or any(
                not isinstance(m, dict)
                or m.get("role") != "user"
                or not isinstance(m.get("content"), str)
                or not 1 <= len(m["content"]) <= 4000
                or any(0xD800 <= ord(c) <= 0xDFFF for c in m["content"])
                for m in messages
            )
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        return JSONResponse(
            {"error": "Send 1–40 user messages, each up to 4000 characters"}, status_code=400
        )

    if settings is not None and resume_token:
        return JSONResponse({"error": "Start a new conversation to continue."}, status_code=400)

    async def events() -> Any:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=65)
        admission = request.app.state.admission if verified is not None else None
        key = (verified.identity.tenant, verified.identity.subject) if verified else None
        if admission is not None and key is not None and not admission.enter(key):
            telemetry_events.add(1, {"event": "agent_capacity_rejected"})
            yield 'data: {"type":"error","message":"The assistant is busy. Try again in a moment."}\n\n'
            return

        def emit_progress(event: dict[str, Any]) -> None:
            if queue.qsize() < 64:
                queue.put_nowait(event)

        async def run() -> None:
            token = progress_sink.set(emit_progress)
            try:
                if settings is not None and verified is not None:
                    result = await live_request(
                        {"messages": messages},
                        open_session=partial(user_session, settings.oauth_audience, verified.token),
                    )
                    queue.put_nowait(
                        {
                            "type": "result",
                            "response": result["response"],
                            "presentation": result["presentation"],
                        }
                    )
                elif payload.get("interactive") or resume_token:
                    result = await sessions.run(
                        live_request,
                        messages,
                        resume_token,
                        messages[-1]["content"] if resume_token else None,
                    )
                    queue.put_nowait(result)
                else:
                    result = await live_request({"messages": messages})
                    queue.put_nowait(
                        {
                            "type": "result",
                            "response": result["response"],
                            "presentation": result["presentation"],
                        }
                    )
            except SessionInputError as error:
                queue.put_nowait({"type": "error", "message": str(error)})
            except Exception:  # noqa: BLE001 -- redact failures at the public boundary
                queue.put_nowait({"type": "error", "message": "Request failed. Please try again."})
            finally:
                progress_sink.reset(token)

        started = time.monotonic()
        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=10)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                try:
                    frame = json.dumps(event, allow_nan=False).encode("ascii")
                except (TypeError, ValueError, RecursionError):
                    telemetry_events.add(1, {"event": "agent_invalid_response"})
                    yield 'data: {"type":"error","message":"The response could not be displayed."}\n\n'
                    break
                if len(frame) > 4_000_000:
                    yield 'data: {"type":"error","message":"The response is too large. Narrow the account or date range."}\n\n'
                    break
                yield b"data: " + frame + b"\n\n"
                if event["type"] in {"result", "interrupt", "error"}:
                    break
        finally:
            task.cancel()
            try:
                with suppress(asyncio.CancelledError):
                    await task
            finally:
                if admission is not None and key is not None:
                    admission.leave(key)
                    latency.record(time.monotonic() - started, {"layer": "agent"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def cancel(request: Request) -> Response:
    if not same_origin(request):
        return Response(status_code=403)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        return Response(status_code=415)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 1024:
            return Response(status_code=413)
    try:
        payload = json.loads(body)
        token = payload["resume_token"]
        if not isinstance(token, str) or len(token) > 100:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return Response(status_code=400)
    entry = sessions.pending.get(token)
    if entry and entry.busy:
        return Response(status_code=409)
    if entry:
        await sessions.discard(token)
    return Response(status_code=204)


@asynccontextmanager
async def lifespan(app: Starlette) -> Any:
    async def cleanup() -> None:
        while True:
            await asyncio.sleep(60)
            await sessions.expire()

    task = asyncio.create_task(cleanup())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        for token in list(sessions.pending):
            await sessions.discard(token)


app = Starlette(
    lifespan=lifespan,
    routes=[
        Route("/", index),
        Route("/assets/{name}", index),
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/cancel", cancel, methods=["POST"]),
    ],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def create_production_app() -> Starlette:
    settings = Settings()
    if settings.profile != "production" or not settings.allowed_origins:
        raise ValueError(
            "Production workspace requires PROFILE=production and explicit HTTPS origins"
        )
    if os.getenv("MCP_URL", settings.oauth_audience) != settings.oauth_audience:
        raise ValueError("Production MCP_URL must match the HTTPS OAuth audience exactly")
    if not os.getenv("MCP_MODEL") or not os.getenv("MCP_APPROVED_TOOLS"):
        raise ValueError("Configure a production MCP_MODEL and MCP_APPROVED_TOOLS")
    from sap_fica_mcp.clients.models import model_config

    model_config()
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"

    @asynccontextmanager
    async def production_lifespan(app: Starlette) -> Any:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            app.state.verifier = JWTVerifier(settings, client)
            yield

    production = Starlette(
        lifespan=production_lifespan,
        routes=[
            Route("/", index),
            Route("/assets/{name}", index),
            Route("/api/chat", chat, methods=["POST"]),
        ],
    )
    production.state.production_settings = settings
    production.state.admission = Admission(
        settings.agent_concurrency, settings.agent_user_concurrency
    )
    production.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    return production


def main() -> None:
    import uvicorn

    os.umask(0o077)
    load_agent_env(".env.agent")
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    uvicorn.run(app, host="127.0.0.1", port=8080)


if __name__ == "__main__":
    main()
