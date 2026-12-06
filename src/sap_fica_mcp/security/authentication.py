import asyncio
import json
import time
from typing import Any, Protocol

import httpx
import jwt
from mcp.server.auth.provider import AccessToken

from sap_fica_mcp.security.authorization import Identity
from sap_fica_mcp.settings import Settings


class VerifiedToken(AccessToken):
    identity: Identity


class Revocations(Protocol):
    async def revoked(self, claims: dict[str, Any]) -> bool: ...


class JWTVerifier:
    """RS256 only. Cache bounded JWKS for 5 minutes; refresh at most every 10s."""

    def __init__(
        self, settings: Settings, client: httpx.AsyncClient, revocations: Revocations | None = None
    ) -> None:
        self.settings, self.client, self.revocations = settings, client, revocations
        self.keys: dict[str, Any] = {}
        self.fetched = float("-inf")
        self.last_attempt = float("-inf")
        self.lock = asyncio.Lock()

    async def refresh(self) -> None:
        async with self.lock:
            if time.monotonic() - self.last_attempt < 10:
                return
            # A failed refresh also consumes the refresh budget.
            self.last_attempt = time.monotonic()
            async with self.client.stream(
                "GET", self.settings.oauth_jwks_url, follow_redirects=False
            ) as response:
                if response.status_code != 200:
                    raise ValueError("JWKS unavailable")
                raw = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=16384):
                    raw.extend(chunk)
                    if len(raw) > 128000:
                        raise ValueError("JWKS too large")
                data = json.loads(raw)
            keys = data.get("keys") if isinstance(data, dict) else None
            if not isinstance(keys, list) or len(keys) > 32:
                raise ValueError("Invalid JWKS")
            parsed: dict[str, Any] = {}
            for key in keys:
                if (
                    not isinstance(key, dict)
                    or key.get("kty") != "RSA"
                    or key.get("use", "sig") != "sig"
                    or key.get("alg", "RS256") != "RS256"
                ):
                    continue
                if not isinstance(key.get("kid"), str) or key["kid"] in parsed:
                    raise ValueError("Duplicate key")
                parsed[key["kid"]] = jwt.PyJWK.from_dict(key, algorithm="RS256").key
            if not parsed:
                raise ValueError("No signing keys in JWKS")
            self.keys = parsed
            self.fetched = time.monotonic()

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            if len(token) > 16000:
                return None
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
                return None
            if time.monotonic() - self.fetched > 300 or header["kid"] not in self.keys:
                await self.refresh()
            if time.monotonic() - self.fetched > 300:
                return None
            key = self.keys.get(header["kid"])
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.settings.oauth_audience,
                issuer=self.settings.oauth_issuer,
                options={
                    "require": ["exp", "iat", "nbf", "sub", "iss", "aud", "tenant_id", "scope"]
                },
            )
            if claims["exp"] - claims["iat"] > 900:
                return None
            if not isinstance(claims["scope"], str):
                return None
            scopes = claims["scope"].split()
            if "fica.read" not in scopes:
                return None
            identity = Identity(subject=claims["sub"], tenant=claims["tenant_id"])
            if self.revocations and await self.revocations.revoked(claims):
                return None
            return VerifiedToken(
                token=token,
                client_id=str(claims.get("client_id", identity.subject)),
                scopes=scopes,
                expires_at=int(claims["exp"]),
                resource=self.settings.oauth_audience,
                identity=identity,
            )
        except (jwt.PyJWTError, ValueError, KeyError, TypeError, RecursionError, httpx.HTTPError):
            return None
