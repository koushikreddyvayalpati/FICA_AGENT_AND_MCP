import json
import time
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sap_fica_mcp.security.authentication import JWTVerifier, VerifiedToken
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWK = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "test-key"}


def token(**changes):
    now = int(time.time())
    data = dict(
        iss="https://identity.example.invalid",
        aud="http://localhost:8000/mcp",
        exp=now + 300,
        iat=now,
        nbf=now - 1,
        sub="test-user",
        tenant_id="test-tenant",
        scope="fica.read",
    )
    return jwt.encode({**data, **changes}, KEY, algorithm="RS256", headers={"kid": "test-key"})


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "wrong"},
        {"exp": 1},
        {"nbf": 9999999999},
        {"scope": "other"},
        {"iss": "https://evil.example"},
        {"sub": ""},
        {"tenant_id": ""},
        {"exp": 9999999999},
    ],
)
@asynchronous
async def test_invalid_claims(changes):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [JWK]}))
    ) as client:
        assert await JWTVerifier(Settings(), client).verify_token(token(**changes)) is None


@asynchronous
async def test_valid_cache_and_role_claim_not_authority():
    count = 0

    def respond(r):
        nonlocal count
        count += 1
        return httpx.Response(200, json={"keys": [JWK]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        verifier = JWTVerifier(Settings(), client)
        for _ in range(2):
            verified = await verifier.verify_token(token(role="FICA_ADMIN"))
            assert isinstance(verified, VerifiedToken)
            assert not hasattr(verified.identity, "role")
        assert count == 1


@asynchronous
async def test_bad_signature_and_unsigned():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    unsigned = jwt.encode({"sub": "admin"}, key="", algorithm="none")
    wrong = jwt.encode({"sub": "admin"}, other, algorithm="RS256", headers={"kid": "test-key"})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [JWK]}))
    ) as client:
        verifier = JWTVerifier(Settings(), client)
        for value in [unsigned, wrong, "garbage"]:
            assert await verifier.verify_token(value) is None
