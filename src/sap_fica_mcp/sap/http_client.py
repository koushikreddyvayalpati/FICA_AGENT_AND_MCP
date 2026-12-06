import asyncio
import json
import re
import ssl
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from sap_fica_mcp.domain.errors import (
    IncompleteResultError,
    SAPAuthenticationError,
    SAPAuthorizationError,
    SAPBusinessError,
    SAPConnectionError,
    SAPDataValidationError,
    SAPRateLimited,
    SAPServiceUnavailable,
    SAPTimeoutError,
    UnsupportedOperation,
)
from sap_fica_mcp.observability.telemetry import availability, events, latency, size
from sap_fica_mcp.sap.urls import CONTRACT, continuation, validate_path
from sap_fica_mcp.security.audit import correlation_id
from sap_fica_mcp.settings import Settings


async def error_identifiers(response: httpx.Response, correlation: str) -> dict[str, str]:
    """Preserve bounded identifiers only; never SAP messages, headers or raw bodies."""
    result = {"server_correlation_id": correlation, "http_status": str(response.status_code)}
    try:
        raw = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=4096):
            raw.extend(chunk)
            if len(raw) > 16384:
                return result
        error = json.loads(raw).get("error", {})
        code = error.get("code")
        details = error.get("innererror", {}).get("ErrorDetails", {})
        transaction = details.get("@SAP__common.TransactionId")
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_/>.-]{1,80}", code):
            result["sap_error_code"] = code
        if isinstance(transaction, str) and re.fullmatch(r"[A-Fa-f0-9]{32}", transaction):
            result["sap_transaction_id"] = transaction
    except (ValueError, AttributeError, TypeError, httpx.HTTPError):
        pass
    return result


@dataclass
class CollectionBudget:
    remaining: int


class SAPClient:
    def __init__(self, settings: Settings, transport: httpx.MockTransport | None = None) -> None:
        self.settings = settings
        self.mock = isinstance(transport, httpx.MockTransport)
        self.approved_read_paths: list[re.Pattern[str]] = []
        context = ssl.create_default_context(
            cafile=None if self.mock else settings.sap_ca_bundle_path
        )
        if settings.sap_live_enabled and not self.mock:
            if not settings.sap_client_cert_path or not settings.sap_client_key_path:
                raise UnsupportedOperation()
            context.load_cert_chain(settings.sap_client_cert_path, settings.sap_client_key_path)
        self.client = httpx.AsyncClient(
            verify=context,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(settings.request_timeout, connect=5, pool=5),
            limits=httpx.Limits(
                max_connections=settings.sap_concurrency,
                max_keepalive_connections=settings.sap_concurrency,
            ),
        )
        self.semaphore = asyncio.Semaphore(settings.sap_concurrency)
        self.failures = 0
        self.open_until = 0.0

    async def close(self) -> None:
        await self.client.aclose()

    def validate_read_path(self, path: str) -> None:
        if any(pattern.fullmatch(path) for pattern in self.approved_read_paths):
            return
        validate_path(path)

    async def service_metadata(self, service: str) -> bytes:
        root = self.settings.sap_read_service_roots.get(service)
        if not root:
            raise UnsupportedOperation()
        async with self.semaphore:
            return await self._metadata(root)

    async def business_partner_metadata(self) -> bytes:
        from sap_fica_mcp.sap.business_partners import ROOT

        return await self._metadata(ROOT)

    async def contract_metadata(self) -> bytes:
        return await self._metadata(CONTRACT)

    async def _metadata(self, root: str) -> bytes:
        """Fixed startup metadata read using the same verified mTLS transport."""
        if not self.mock and not self.settings.sap_live_enabled:
            raise UnsupportedOperation()
        correlation = str(uuid4())
        try:
            async with self.client.stream(
                "GET",
                self.settings.sap_base_url.rstrip("/") + root + "$metadata",
                params={"sap-client": self.settings.sap_client},
                headers={
                    "Accept": "application/xml",
                    "Accept-Encoding": "identity",
                    "X-Correlation-ID": correlation,
                },
            ) as response:
                if response.status_code != 200:
                    diagnostics = await error_identifiers(response, correlation)
                    if response.status_code == 401:
                        raise SAPAuthenticationError(diagnostics)
                    if response.status_code == 403:
                        raise SAPAuthorizationError(diagnostics)
                    raise SAPBusinessError(diagnostics)
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise SAPDataValidationError()
                raw = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    raw.extend(chunk)
                    if len(raw) > self.settings.max_response_bytes:
                        raise SAPDataValidationError()
                return bytes(raw)
        except httpx.TimeoutException:
            raise SAPTimeoutError() from None
        except httpx.TransportError:
            raise SAPConnectionError() from None

    async def get(
        self, path: str, params: dict[str, str], budget: CollectionBudget | None = None
    ) -> dict[str, Any]:
        self.validate_read_path(path)
        if set(params) - {"$filter", "$select", "$top", "sap-client", "$format"}:
            raise UnsupportedOperation()
        params = {**params, "sap-client": self.settings.sap_client}
        url = str(httpx.URL(self.settings.sap_base_url.rstrip("/") + path, params=params))
        return await self._read(url, budget)

    async def next(
        self, link: str, initial: str, budget: CollectionBudget | None = None
    ) -> dict[str, Any]:
        return await self._read(continuation(link, initial), budget)

    async def _read(self, url: str, budget: CollectionBudget | None) -> dict[str, Any]:
        target, origin = urlsplit(url), urlsplit(self.settings.sap_base_url)
        if (target.scheme, target.netloc) != (origin.scheme, origin.netloc) or target.fragment:
            raise UnsupportedOperation()
        self.validate_read_path(target.path)
        if not self.mock and not self.settings.sap_live_enabled:
            raise UnsupportedOperation()
        if time.monotonic() < self.open_until:
            raise SAPServiceUnavailable()
        async with self.semaphore:
            for attempt in range(3):
                if time.monotonic() < self.open_until:
                    raise SAPServiceUnavailable()
                start = time.monotonic()
                availability.add(1)
                try:
                    correlation = correlation_id.get() or str(uuid4())
                    async with self.client.stream(
                        "GET",
                        url,
                        headers={
                            "Accept": "application/json",
                            "Accept-Encoding": "identity",
                            "X-Correlation-ID": correlation,
                        },
                    ) as response:
                        status = response.status_code
                        diagnostics = (
                            await error_identifiers(response, correlation) if status != 200 else {}
                        )
                        if status == 401:
                            raise SAPAuthenticationError(diagnostics)
                        if status == 403:
                            raise SAPAuthorizationError(diagnostics)
                        if status == 429:
                            raise SAPRateLimited(diagnostics)
                        if status >= 500:
                            raise SAPServiceUnavailable(diagnostics)
                        if status != 200:
                            raise SAPBusinessError(diagnostics)
                        if response.headers.get("content-encoding", "identity") != "identity":
                            raise SAPDataValidationError()
                        raw = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            if budget is not None:
                                if len(chunk) > budget.remaining:
                                    raise IncompleteResultError()
                                budget.remaining -= len(chunk)
                            raw.extend(chunk)
                            if len(raw) > self.settings.max_response_bytes:
                                raise SAPDataValidationError()
                        size.record(len(raw))
                        try:
                            payload = json.loads(raw, parse_float=str)
                        except (ValueError, UnicodeError, RecursionError):
                            raise SAPDataValidationError() from None
                        if not isinstance(payload, dict) or "error" in payload:
                            raise SAPDataValidationError()
                        self.failures = 0
                        events.add(1, {"event": "sap_success"})
                        return payload
                except (httpx.TimeoutException, httpx.TransportError, SAPServiceUnavailable) as exc:
                    self.failures += 1
                    if self.failures >= 5:
                        self.open_until = time.monotonic() + 30
                    if attempt == 2:
                        if isinstance(exc, httpx.TimeoutException):
                            raise SAPTimeoutError() from None
                        if isinstance(exc, httpx.TransportError):
                            raise SAPConnectionError() from None
                        raise
                    events.add(1, {"event": "sap_retry"})
                    await asyncio.sleep(0.1 * 2**attempt + (uuid4().int % 100) / 1000)
                finally:
                    latency.record(time.monotonic() - start, {"layer": "sap"})
                    availability.add(-1)
        raise SAPServiceUnavailable()
