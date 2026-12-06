import asyncio
import functools
from sap_fica_mcp.security.authorization import Grant, Identity


def asynchronous(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapped


IDENTITY = Identity(subject="test-user", tenant="test-tenant")
GRANT = Grant(
    subject="test-user",
    tenant="test-tenant",
    role="CUSTOMER",
    contract_account="20000140",
    business_partners={"1000586"},
    company_codes={"1000"},
)


class Entitlements:
    async def resolve(self, identity, account):
        return GRANT if identity == IDENTITY and account == GRANT.contract_account else None
