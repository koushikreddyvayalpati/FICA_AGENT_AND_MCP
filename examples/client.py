"""Client for a configured external IdP. Access token is read from the environment."""

import asyncio
import os
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + os.environ["MCP_ACCESS_TOKEN"]},
        timeout=30,
        follow_redirects=False,
    ) as client:
        async with streamable_http_client(os.environ["MCP_URL"], http_client=client) as (
            read,
            write,
            _,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                print([t.name for t in (await session.list_tools()).tools])


if __name__ == "__main__":
    asyncio.run(main())
