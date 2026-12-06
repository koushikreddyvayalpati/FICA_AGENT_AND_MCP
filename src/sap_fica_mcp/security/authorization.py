import json
from collections import defaultdict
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
        self.by_account: dict[tuple[str, str, str], Grant | None] = {}
        grouped: dict[tuple[str, str], list[Grant]] = defaultdict(list)
        if path:
            raw = json.loads(Path(path).read_text())
            if not isinstance(raw, list):
                raise ValueError("Entitlements must be a list")
            for item in raw:
                grant = Grant.model_validate(item)
                owner = (grant.tenant, grant.subject)
                key = (*owner, grant.contract_account)
                # An ambiguous record confers no rights, including directory grants.
                self.by_account[key] = None if key in self.by_account else grant
            for grant in self.by_account.values():
                if grant is not None:
                    grouped[(grant.tenant, grant.subject)].append(grant)
        self.by_owner = {owner: tuple(grants) for owner, grants in grouped.items()}

    async def partner_grants(self, identity: Identity) -> tuple[Grant, ...]:
        return self.by_owner.get((identity.tenant, identity.subject), ())

    async def resolve(self, identity: Identity, account: str) -> Grant | None:
        return self.by_account.get((identity.tenant, identity.subject, account))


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
