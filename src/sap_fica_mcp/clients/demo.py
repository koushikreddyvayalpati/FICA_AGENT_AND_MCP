"""Loopback-only synthetic server using the existing server factory and real JWT verifier."""

from typing import Any

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.middleware.trustedhost import TrustedHostMiddleware

from sap_fica_mcp.domain.service import Service
from sap_fica_mcp.mcp.server import create_server
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
from sap_fica_mcp.security.authentication import JWTVerifier
from sap_fica_mcp.security.authorization import Grant, Identity, Policy
from sap_fica_mcp.security.transport import RequestLimits
from sap_fica_mcp.settings import Settings


class DemoEntitlements:
    async def resolve(self, identity: Identity, account: str) -> Grant | None:
        if identity != Identity(subject="demo", tenant="demo") or account != "20000140":
            return None
        return Grant(
            subject="demo",
            tenant="demo",
            role="CUSTOMER",
            contract_account=account,
            business_partners={"1000586"},
            company_codes={"1000"},
        )


@asynccontextmanager
async def demo_app(
    adapter: Any = None,
    settings: Settings | None = None,
    entitlements: Any = None,
    policy: Policy | None = None,
) -> Any:
    # Explicit values isolate the demo from .env AND exported production settings.
    settings = settings or Settings(
        _env_file=None, **{name: field.default for name, field in Settings.model_fields.items()}
    )
    settings.allowed_origins = [
        "http://localhost:8000",
        "http://localhost:6274",
        "http://127.0.0.1:6274",
    ]
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), "kid": "demo"}
    now = int(time.time())
    token = jwt.encode(
        dict(
            iss=settings.oauth_issuer,
            aud=settings.oauth_audience,
            sub="demo",
            tenant_id="demo",
            scope="fica.read",
            iat=now,
            nbf=now,
            exp=now + 900,
        ),
        key,
        algorithm="RS256",
        headers={"kid": "demo"},
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [jwk]})),
        trust_env=False,
    ) as jwks:
        server = create_server(
            settings,
            Service(
                adapter or MockContractAccounts(),
                policy or Policy(entitlements or DemoEntitlements()),
            ),
            JWTVerifier(settings, jwks),
        )
        app = server.streamable_http_app()
        app.add_middleware(RequestLimits)
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
        yield app, token


async def serve() -> Any:
    os.umask(0o077)
    token_file = Path(".local/mcp-demo.token")
    token_file.parent.mkdir(mode=0o700, exist_ok=True)
    async with demo_app() as (app, token):
        fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(token)
        print(
            "Synthetic MCP: http://localhost:8000/mcp; token: .local/mcp-demo.token (15 min)",
            flush=True,
        )
        try:
            await uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=8000,
                    proxy_headers=False,
                    access_log=False,
                    log_level="warning",
                )
            ).serve()
        finally:
            token_file.unlink(missing_ok=True)


def main() -> Any:
    asyncio.run(serve())


if __name__ == "__main__":
    main()
