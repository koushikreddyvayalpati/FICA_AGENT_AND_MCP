"""Loopback MCP -> live SAP, with an explicit account grant and ephemeral caller JWT."""

import argparse
import asyncio
import logging
import os
import re
from pathlib import Path
from typing import Any

import uvicorn

from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.domain.errors import AccountAccessDenied, FICAError
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.security.authorization import (
    BusinessPartnerAccess,
    FileEntitlements,
    Grant,
    Identity,
    Policy,
)
from sap_fica_mcp.settings import Settings


class LocalEntitlements:
    def __init__(self, grant: Grant) -> None:
        self.grant = grant

    async def partner_grants(self, identity: Identity) -> tuple[Grant, ...]:
        return (
            (self.grant,)
            if (identity.subject, identity.tenant) == (self.grant.subject, self.grant.tenant)
            else ()
        )

    async def resolve(self, identity: Identity, account: str) -> Grant | None:
        if (identity.subject, identity.tenant, account) == (
            self.grant.subject,
            self.grant.tenant,
            self.grant.contract_account,
        ):
            return self.grant
        return None


class LocalConsultantPolicy(Policy):
    """Explicit loopback test scope: any CA/BP, one operator-selected company.

    Not selected by JWT claims or enabled in the shared server.
    """

    def __init__(
        self,
        company: str,
        partner_resolver: Any = None,
        account_wide_read: bool = False,
        business_partner_wide_read: bool = False,
        business_partner_directory_read: bool = False,
    ) -> None:
        super().__init__(FileEntitlements(None))
        if not re.fullmatch(r"[A-Z0-9]{4}", company):
            raise ValueError("Invalid company")
        self.company = company
        self.partner_resolver = partner_resolver
        self.account_wide_read = account_wide_read
        self.business_partner_wide_read = business_partner_wide_read
        self.business_partner_directory_read = business_partner_directory_read

    async def require_business_partners(self, identity, bp=None, account=None):
        if identity != Identity(subject="demo", tenant="demo"):
            raise AccountAccessDenied({"reason": "caller_identity_mismatch"})
        if account is not None:
            return await super().require_business_partners(identity, bp, account)
        if not self.business_partner_directory_read:
            raise AccountAccessDenied({"reason": "business_partner_directory_read_required"})
        return BusinessPartnerAccess(business_partners=frozenset({bp}) if bp else None)

    async def require(self, identity: Identity, account: str, bp: str | None = None) -> Grant:
        if identity != Identity(subject="demo", tenant="demo"):
            raise AccountAccessDenied({"reason": "caller_identity_mismatch"})
        if not re.fullmatch(r"[0-9]{1,12}", account):
            raise AccountAccessDenied({"reason": "invalid_contract_account"})
        if bp is None:
            if self.partner_resolver is None:
                raise AccountAccessDenied({"reason": "partner_resolution_unavailable"})
            partners = await self.partner_resolver(account, self.company)
        else:
            if not re.fullmatch(r"[0-9]{1,10}", bp):
                raise AccountAccessDenied({"reason": "invalid_business_partner"})
            partners = {bp}
        return Grant(
            subject=identity.subject,
            tenant=identity.tenant,
            role="FICA_CONSULTANT",
            contract_account=account,
            business_partners=partners,
            company_codes={self.company},
            account_wide_read=self.account_wide_read,
            business_partner_wide_read=self.business_partner_wide_read,
        )


def policy_for_args(args: argparse.Namespace) -> Policy:
    role = getattr(args, "role", "CUSTOMER")
    broad = {
        "account_wide_read": getattr(args, "allow_account_wide_reads", False),
        "business_partner_wide_read": getattr(args, "allow_bp_wide_reads", False),
        "business_partner_directory_read": getattr(args, "allow_bp_directory_reads", False),
    }
    if any(broad.values()) and role != "FICA_CONSULTANT":
        raise ValueError("Broader read permissions require explicit FICA_CONSULTANT mode")
    if getattr(args, "all_accounts", False):
        if role != "FICA_CONSULTANT":
            raise ValueError("--all-accounts requires --role FICA_CONSULTANT")
        if args.account or args.business_partner:
            raise ValueError("Use CA/BP tool arguments in all-account mode, not launcher arguments")
        return LocalConsultantPolicy(args.company, **broad)
    if not args.account or not args.business_partner:
        raise ValueError("Scoped mode requires --account and --business-partner")
    return Policy(
        LocalEntitlements(
            Grant(
                subject="demo",
                tenant="demo",
                role=role,
                contract_account=args.account,
                business_partners={args.business_partner},
                company_codes={args.company},
                **broad,
            )
        )
    )


def local_settings() -> Settings:
    configured = Settings()
    values: dict[str, Any] = {name: field.default for name, field in Settings.model_fields.items()}
    for name in (
        "sap_read_service_roots",
        "sap_business_partner_enabled",
        "sap_base_url",
        "sap_client",
        "sap_client_cert_path",
        "sap_client_key_path",
        "sap_ca_bundle_path",
        "sap_concurrency",
        "request_timeout",
        "max_pages",
        "max_collection_bytes",
        "sap_collection_timeout",
        "max_items",
        "max_response_bytes",
        "requests_per_minute",
    ):
        values[name] = getattr(configured, name)
    values.update(profile="local", sap_live_enabled=True)
    return Settings(_env_file=None, **values)


async def serve(args: argparse.Namespace) -> None:
    settings = local_settings()
    policy = policy_for_args(args)
    os.umask(0o077)
    token_file = Path(".local/mcp-live.token")
    token_file.parent.mkdir(mode=0o700, exist_ok=True)
    # Invalidate stale startup tokens even if metadata loading subsequently fails.
    token_file.unlink(missing_ok=True)
    sap = SAPClient(settings)
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()  # Verified mTLS + exact metadata signature; fail closed.
        if adapter.business_partners.unavailable:
            print(
                f"Business Partner tools unavailable: {adapter.business_partners.unavailable}",
                flush=True,
            )
        for service, status in adapter.read_services.unavailable.items():
            print(f"Optional read service unavailable: {service}: {status}", flush=True)
        print(
            f"Additional metadata-validated read tools: {len(adapter.read_services.ready)}",
            flush=True,
        )
        if isinstance(policy, LocalConsultantPolicy):
            policy.partner_resolver = adapter.resolve_business_partners
        async with demo_app(adapter, settings, policy=policy) as (app, token):
            fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(token)
            print(
                (
                    "CONSULTANT TEST: any CA/BP in configured company; BP auto-resolved when omitted. "
                    if isinstance(policy, LocalConsultantPolicy)
                    else "SCOPED ACCOUNT TEST. "
                )
                + f"LIVE SAP MCP: http://localhost:8000/mcp; {6 + len(adapter.read_services.ready) + 2 * adapter.business_partners.ready} live read tools; "
                "token: .local/mcp-live.token (15 min). No synthetic fallback.",
                flush=True,
            )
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
        await sap.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account")
    parser.add_argument("--business-partner")
    parser.add_argument("--company", required=True)
    parser.add_argument(
        "--role",
        choices=["CUSTOMER", "FICA_CONSULTANT"],
        default="CUSTOMER",
        help="Local demo grant only; shared deployments use administrator-managed entitlements",
    )
    parser.add_argument(
        "--all-accounts",
        action="store_true",
        help="Consultant-only local test: allow any CA/BP within --company; BP resolved from SAP if omitted",
    )
    parser.add_argument(
        "--allow-account-wide-reads",
        action="store_true",
        help="Explicitly grant reads with no company field, such as account-wide deposits",
    )
    parser.add_argument(
        "--allow-bp-wide-reads",
        action="store_true",
        help="Explicitly grant BP-wide creditworthiness reads, beyond company scope",
    )
    parser.add_argument(
        "--allow-bp-directory-reads",
        action="store_true",
        help="Allow BP lookup and listing across the SAP client, without CA/company filtering",
    )
    args = parser.parse_args()
    try:
        policy_for_args(args)
    except ValueError as error:
        parser.error(str(error))
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        asyncio.run(serve(args))
    except FICAError as error:
        print("Live startup failed:", str(error))  # stable error class + safe identifiers only
        raise SystemExit(1)
    except (ValueError, OSError):
        print("Live startup failed: check .env, certificate files and explicit account scope.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
