"""Loopback web UI: same live agent handler, request-local SSE progress, no browser secrets."""

import asyncio
import json
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from sap_fica_mcp.clients.agent import load_agent_env
from sap_fica_mcp.clients.progress import progress_sink
from sap_fica_mcp.clients.studio import live_request
from sap_fica_mcp.clients.ui_sessions import SessionInputError, UISessions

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


async def chat(request: Request) -> Response:
    # JSON plus same-origin checking prevents another site from issuing local SAP reads.
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
        return JSONResponse({"error": "Same-origin requests required"}, status_code=403)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        return JSONResponse({"error": "JSON required"}, status_code=415)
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
                for m in messages
            )
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JSONResponse(
            {"error": "Send 1–40 user messages, each up to 4000 characters"}, status_code=400
        )

    async def events() -> Any:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def run() -> None:
            token = progress_sink.set(queue.put_nowait)
            try:
                if payload.get("interactive") or resume_token:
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

        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=10)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield "data: " + json.dumps(event) + "\n\n"
                if event["type"] in {"result", "interrupt", "error"}:
                    break
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def cancel(request: Request) -> Response:
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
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


def main() -> None:
    import uvicorn

    os.umask(0o077)
    load_agent_env(".env.agent")
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    uvicorn.run(app, host="127.0.0.1", port=8080)


if __name__ == "__main__":
    main()
