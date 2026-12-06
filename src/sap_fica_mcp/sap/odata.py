import asyncio
from typing import Any, Literal
from urllib.parse import urljoin

import httpx

from sap_fica_mcp.domain.errors import (
    IncompleteResultError,
    SAPDataValidationError,
    SAPTimeoutError,
)
from sap_fica_mcp.sap.http_client import CollectionBudget, SAPClient


class OData:
    def __init__(self, client: SAPClient, version: Literal["v2", "v4"]) -> None:
        self.client, self.version = client, version

    def unpack(self, payload: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        try:
            if self.version == "v4":
                rows, link = payload["value"], payload.get("@odata.nextLink")
            else:
                rows, link = payload["d"]["results"], payload["d"].get("__next")
            if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                raise ValueError()
            if link is not None and (not isinstance(link, str) or not link):
                raise ValueError()
            return rows, link
        except (KeyError, TypeError, ValueError):
            raise SAPDataValidationError() from None

    async def collection(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        try:
            async with asyncio.timeout(self.client.settings.sap_collection_timeout):
                return await self._collection(path, params)
        except TimeoutError:
            raise SAPTimeoutError() from None

    async def _collection(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        initial = str(
            httpx.URL(
                self.client.settings.sap_base_url.rstrip("/") + path,
                params={**params, "sap-client": self.client.settings.sap_client},
            )
        )
        budget = CollectionBudget(self.client.settings.max_collection_bytes)
        payload = await self.client.get(path, params, budget)
        self.unpack(payload)  # validate the envelope before inspecting optional count metadata
        declared_count = (
            payload.get("@odata.count")
            if self.version == "v4"
            else payload.get("d", {}).get("__count")
        )
        if declared_count is not None:
            if isinstance(declared_count, bool) or not str(declared_count).isdigit():
                raise SAPDataValidationError()
            declared_count = int(declared_count)
            if declared_count > self.client.settings.max_items:
                raise IncompleteResultError()
        result: list[dict[str, Any]] = []
        seen: set[str] = {initial}
        for page in range(self.client.settings.max_pages):
            rows, link = self.unpack(payload)
            if len(result) + len(rows) > self.client.settings.max_items:
                raise IncompleteResultError()
            result.extend(rows)
            if link is None:
                if declared_count is not None and declared_count != len(result):
                    raise IncompleteResultError()
                return result
            if page + 1 == self.client.settings.max_pages:
                raise IncompleteResultError()
            url = urljoin(initial, link)
            if url in seen:
                raise IncompleteResultError()
            seen.add(url)
            payload = await self.client.next(url, initial, budget)
        raise IncompleteResultError()


class ODataV4(OData):
    def __init__(self, client: SAPClient) -> None:
        super().__init__(client, "v4")


class ODataV2(OData):
    def __init__(self, client: SAPClient) -> None:
        super().__init__(client, "v2")
