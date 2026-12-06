import asyncio
import os
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from sap_fica_mcp.clients.demo import demo_app


def endpoint(value: Any) -> Any:
    url = urlsplit(value)
    if (
        url.username
        or url.password
        or url.query
        or url.fragment
        or not url.hostname
        or url.scheme not in ("http", "https")
        or (url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"))
    ):
        raise ValueError("MCP_URL requires HTTPS except on loopback, without credentials/query")
    return value


@asynccontextmanager
async def session_context(mock: Any = False, timeout: Any = 30) -> Any:
    if not 0 < timeout <= 120:
        raise ValueError("Timeout must be between 0 and 120 seconds")
    if mock:
        async with (
            demo_app() as (app, token),
            app.router.lifespan_context(app),
            connected(
                "http://localhost:8000/mcp",
                token,
                timeout,
                transport=httpx.ASGITransport(app=app),
            ) as value,
        ):
            yield value
    else:
        url = endpoint(os.environ.get("MCP_URL", "http://localhost:8000/mcp"))
        token = os.environ.get("MCP_ACCESS_TOKEN")
        if not token and os.environ.get("MCP_TOKEN_FILE"):
            token = (await asyncio.to_thread(Path(os.environ["MCP_TOKEN_FILE"]).read_text)).strip()
        if not token:
            raise ValueError("Set MCP_ACCESS_TOKEN or MCP_TOKEN_FILE")
        async with connected(url, token, timeout) as value:
            yield value


@asynccontextmanager
async def user_session(url: str, token: str) -> AsyncIterator[Any]:
    """Open an MCP session with only the requesting user's delegated token."""
    async with connected(endpoint(url), token, 30, reuse_tls=True) as value:
        yield value


@lru_cache(maxsize=4)
def tls_context(cafile: str | None) -> ssl.SSLContext:
    return ssl.create_default_context(cafile=cafile)


@asynccontextmanager
async def connected(
    url: Any, token: Any, timeout: Any, transport: Any = None, *, reuse_tls: bool = False
) -> Any:
    cafile = os.environ.get("MCP_CA_BUNDLE")
    if reuse_tls:
        context = await asyncio.to_thread(tls_context, cafile)
    else:
        context = await asyncio.to_thread(ssl.create_default_context, cafile=cafile)
    async with (
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token},
            verify=context,
            transport=transport,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        ) as client,
        streamable_http_client(url, http_client=client) as (read, write, _),
        ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout)) as session,
    ):
        async with asyncio.timeout(timeout):
            initialized = await session.initialize()
        yield session, initialized
