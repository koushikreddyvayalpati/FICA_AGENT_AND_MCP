"""Explicit live GET diagnostic: validates mTLS and reads metadata, never financial data."""

import asyncio
import socket
import ssl
import sys

import httpx

from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.sap.urls import CONTRACT
from sap_fica_mcp.settings import Settings


async def check() -> int:
    settings = Settings()
    if not all(
        [settings.sap_client_cert_path, settings.sap_client_key_path, settings.sap_ca_bundle_path]
    ):
        print("Missing certificate, private-key or CA-bundle path in .env.")
        return 1
    context = ssl.create_default_context(cafile=settings.sap_ca_bundle_path)
    context.load_cert_chain(
        settings.sap_client_cert_path, settings.sap_client_key_path, password=lambda: ""
    )
    print("Client certificate loaded; CA and hostname verification enabled.")
    print("Sending one live GET for Contract Account metadata. No business records or writes.")
    url = settings.sap_base_url.rstrip("/") + CONTRACT + "$metadata"
    async with httpx.AsyncClient(
        verify=context,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(20, connect=10),
    ) as client:
        try:
            async with client.stream(
                "GET",
                url,
                params={"sap-client": settings.sap_client},
                headers={"Accept": "application/xml", "Accept-Encoding": "identity"},
            ) as response:
                print("HTTP status:", response.status_code)
                if response.status_code != 200:
                    print("Read failed. Response body withheld; check SAP service/authentication.")
                    return 1
                raw = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    raw.extend(chunk)
                    if len(raw) > 2_000_000:
                        print("Metadata exceeds the 2 MB limit.")
                        return 1
                metadata = inspect_metadata(bytes(raw))
                print("PASS: TLS verification and metadata GET succeeded.")
                print("Entity sets:", ", ".join(sorted(metadata.entities)))
                print("This does not establish end-user authorization or balance correctness.")
                return 0
        except httpx.HTTPError as error:
            cause: BaseException | None = error
            while cause is not None:
                if isinstance(cause, socket.gaierror):
                    print("FAIL: DNS resolution. Check local DNS, VPN and host availability.")
                    return 1
                if isinstance(cause, ssl.SSLCertVerificationError):
                    print("FAIL: TLS verification:", cause.verify_message)
                    return 1
                cause = cause.__cause__
            print("FAIL:", type(error).__name__, str(error))
            return 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(check()))
    except Exception as error:
        print("Local configuration or metadata validation failed:", type(error).__name__)
        sys.exit(1)
