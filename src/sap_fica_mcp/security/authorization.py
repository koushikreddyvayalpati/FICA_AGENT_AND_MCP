import json
from pathlib import Path
from typing import Literal, Protocol

from pydantic import Field

from sap_fica_mcp.domain.errors import AccountAccessDenied
from sap_fica_mcp.domain.models import Identifier, Item, Model


class Identity(Model):
    subject: str = Field(min_length=1, max_length=256)
    tenant: str = Field(min_length=1, max_length=128)


class Grant(Model):
    subject: str
    tenant: str
    role: Literal["CUSTOMER", "FICA_CONSULTANT", "FICA_ADMIN"]
    contract_account: Identifier
    business_partners: frozenset[Identifier] = Field(min_length=1)
    company_codes: frozenset[str] = Field(min_length=1)
    business_partner_wide_read: bool = False
    account_wide_read: bool = False
    business_partner_directory_read: bool = False


class BusinessPartnerAccess(Model):
    # None means explicit directory-wide access; an empty set never grants access.
    business_partners: frozenset[Identifier] | None


class Entitlements(Protocol):
    async def resolve(self, identity: Identity, account: str) -> Grant | None: ...


class FileEntitlements:
    """Trusted administrator-owned snapshot. No client claims grant a role."""

    def __init__(self, path: str | None) -> None:
        self.grants = (
            tuple(Grant.model_validate(g) for g in json.loads(Path(path).read_text()))
            if path
            else ()
        )

    async def partner_grants(self, identity: Identity) -> tuple[Grant, ...]:
        return tuple(
            g for g in self.grants if (g.subject, g.tenant) == (identity.subject, identity.tenant)
        )

    async def resolve(self, identity: Identity, account: str) -> Grant | None:
        matches = [
            g
            for g in self.grants
            if (g.subject, g.tenant, g.contract_account)
            == (identity.subject, identity.tenant, account)
        ]
        return matches[0] if len(matches) == 1 else None


class Policy:
    def __init__(self, entitlements: Entitlements) -> None:
        self.entitlements = entitlements

    async def require(self, identity: Identity, account: str, bp: str | None = None) -> Grant:
        grant = await self.entitlements.resolve(identity, account)
        if grant is None or (bp is not None and bp not in grant.business_partners):
            raise AccountAccessDenied()
        return grant

    async def require_business_partners(
        self, identity: Identity, bp: str | None = None, account: str | None = None
    ) -> BusinessPartnerAccess:
        if account is not None:
            grants = (await self.require(identity, account, bp),)
        else:
            resolver = getattr(self.entitlements, "partner_grants", None)
            grants = await resolver(identity) if resolver else ()
        grants = tuple(
            g for g in grants if (g.subject, g.tenant) == (identity.subject, identity.tenant)
        )
        directory = any(
            g.business_partner_directory_read and g.role in {"FICA_CONSULTANT", "FICA_ADMIN"}
            for g in grants
        )
        allowed = frozenset(
            bp_id
            for g in grants
            if g.business_partner_wide_read or (directory and account is not None)
            for bp_id in g.business_partners
        )
        if not directory and (not allowed or (bp is not None and bp not in allowed)):
            raise AccountAccessDenied({"reason": "business_partner_wide_read_required"})
        return BusinessPartnerAccess(
            business_partners=(
                frozenset({bp}) if bp else None if directory and account is None else allowed
            )
        )

    def validate_rows(self, grant: Grant, rows: list[Item]) -> None:
        if any(
            r.contract_account != grant.contract_account
            or r.business_partner not in grant.business_partners
            or r.company_code not in grant.company_codes
            for r in rows
        ):
            raise AccountAccessDenied()
