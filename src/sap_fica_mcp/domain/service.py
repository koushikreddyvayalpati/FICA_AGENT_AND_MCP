import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from datetime import date
from typing import TypeVar
from uuid import uuid4

from sap_fica_mcp.domain.balances import calculate
from sap_fica_mcp.domain.errors import FICAError, SAPRateLimited, SAPServiceUnavailable
from sap_fica_mcp.domain.models import (
    Account,
    Balance,
    BalanceRequest,
    Breakdown,
    BreakdownItem,
    ItemField,
)
from sap_fica_mcp.observability.telemetry import events, latency, tracer
from sap_fica_mcp.sap.contract_accounts import ContractAccounts
from sap_fica_mcp.security.audit import audit, correlation_id
from sap_fica_mcp.security.authorization import BusinessPartnerAccess, Grant, Identity, Policy

T = TypeVar("T")
Access = TypeVar("Access", Grant, BusinessPartnerAccess)


class Service:
    def __init__(
        self,
        adapter: ContractAccounts,
        policy: Policy,
        rate: int = 120,
        user_rate: int | None = None,
    ) -> None:
        self.adapter, self.policy, self.rate = adapter, policy, rate
        self.user_rate = user_rate
        self.calls: deque[tuple[float, tuple[str, str]]] = deque()
        self.user_calls: Counter[tuple[str, str]] = Counter()

    async def run(
        self,
        identity: Identity,
        request: BalanceRequest,
        action: str,
        operation: Callable[[Grant], Awaitable[T]],
    ) -> T:
        return await self._run(
            identity,
            request.contract_account,
            action,
            lambda: self.policy.require(
                identity, request.contract_account, request.business_partner
            ),
            operation,
        )

    async def run_business_partners(self, identity, action, operation, bp=None, account=None):
        return await self._run(
            identity,
            account or bp or "business_partner_directory",
            action,
            lambda: self.policy.require_business_partners(identity, bp, account),
            operation,
        )

    async def _run(
        self,
        identity: Identity,
        object_id: str,
        action: str,
        authorize: Callable[[], Awaitable[Access]],
        operation: Callable[[Access], Awaitable[T]],
    ) -> T:
        correlation = str(uuid4())
        context_token = correlation_id.set(correlation)
        start = time.monotonic()
        outcome = "error"
        reason = None
        try:
            key = (identity.tenant, identity.subject)
            while self.calls and self.calls[0][0] <= start - 60:
                _, expired_key = self.calls.popleft()
                self.user_calls[expired_key] -= 1
                if not self.user_calls[expired_key]:
                    del self.user_calls[expired_key]
            if len(self.calls) >= self.rate or (
                self.user_rate is not None and self.user_calls[key] >= self.user_rate
            ):
                raise SAPRateLimited()
            self.calls.append((start, key))
            self.user_calls[key] += 1
            grant = await authorize()
            with tracer.start_as_current_span(action):
                result = await operation(grant)
            outcome = "success"
            return result
        except FICAError as exc:
            outcome = type(exc).__name__
            reason = exc.diagnostics.get("reason")
            events.add(1, {"event": outcome})
            raise
        except Exception:  # noqa: BLE001 -- redact unexpected provider errors
            raise SAPServiceUnavailable() from None
        finally:
            audit(identity, object_id, action, outcome, correlation, reason)
            correlation_id.reset(context_token)
            latency.record(time.monotonic() - start, {"layer": "tool", "action": action})

    async def account(self, identity: Identity, request: BalanceRequest) -> Account:
        async def read(grant: Grant) -> Account:
            result = await self.adapter.account(grant)
            if (
                result.contract_account != grant.contract_account
                or not set(result.business_partners) <= grant.business_partners
            ):
                from sap_fica_mcp.domain.errors import AccountAccessDenied

                raise AccountAccessDenied()
            return result

        return await self.run(identity, request, "get_contract_account", read)

    async def balance(
        self, identity: Identity, request: BalanceRequest, due: bool = False
    ) -> Balance:
        async def read(grant: Grant) -> Balance:
            rows = await self.adapter.balance_items(request, grant)
            self.policy.validate_rows(grant, rows)
            effective = request
            if (
                request.business_partner is None
                and len(grant.business_partners) == 1
                and not self.adapter.source.startswith("SYNTHETIC")
            ):
                effective = request.model_copy(
                    update={"business_partner": next(iter(grant.business_partners))}
                )
            if request.key_date is None and self.adapter.source.startswith("SYNTHETIC"):
                effective = request.model_copy(update={"key_date": date(2026, 1, 31)})
            return calculate(effective, rows, self.adapter.source, due)

        return await self.run(
            identity, request, "get_fica_due_balance" if due else "get_fica_open_balance", read
        )

    async def breakdown(self, identity: Identity, request: BalanceRequest, limit: int) -> Breakdown:
        async def read(grant: Grant) -> Breakdown:
            rows = await self.adapter.balance_items(request, grant)
            self.policy.validate_rows(grant, rows)
            calculate(request, rows, self.adapter.source)  # validate uniqueness before truncation
            selected = [
                r
                for r in rows
                if r.clearing_status != "9" and (request.include_statistical or not r.statistical)
            ]
            return Breakdown(
                items=[
                    BreakdownItem.model_validate(
                        r.model_dump(include=set(BreakdownItem.model_fields))
                    )
                    for r in selected[:limit]
                ],
                total_item_count=len(selected),
                truncated=len(selected) > limit,
            )

        return await self.run(identity, request, "get_fica_balance_breakdown", read)

    async def live_account(self, identity: Identity, request: BalanceRequest):
        return await self.run(
            identity,
            request,
            "get_contract_account",
            lambda grant: self.adapter.account_details(request, grant),
        )

    async def open_items(
        self,
        identity: Identity,
        request: BalanceRequest,
        limit: int,
        fields: list[ItemField] | None = None,
    ):
        from sap_fica_mcp.domain.models import OpenItems

        async def read(grant: Grant):
            if fields is not None:
                from sap_fica_mcp.domain.errors import UnsupportedOperation
                from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter

                if not isinstance(self.adapter, LiveBalanceAdapter):
                    raise UnsupportedOperation()
                selected_rows = await self.adapter.selected_open_items(request, grant, fields)
                return OpenItems(
                    contract_account=request.contract_account,
                    key_date=request.key_date,
                    items=selected_rows[:limit],
                    total_item_count=len(selected_rows),
                    truncated=len(selected_rows) > limit,
                    calculation_source=self.adapter.source + "; requested SAP $select projection",
                )
            rows = await self.adapter.balance_items(request, grant)
            self.policy.validate_rows(grant, rows)
            calculate(request, rows, self.adapter.source)
            selected = [
                r
                for r in rows
                if r.clearing_status != "9" and (request.include_statistical or not r.statistical)
            ]
            return OpenItems(
                contract_account=request.contract_account,
                key_date=request.key_date,
                items=selected[:limit],
                total_item_count=len(selected),
                truncated=len(selected) > limit,
                calculation_source=self.adapter.source,
            )

        return await self.run(identity, request, "get_fica_open_items", read)

    async def aging(self, identity: Identity, request: BalanceRequest):
        from decimal import Decimal, localcontext

        from sap_fica_mcp.domain.errors import SAPDataValidationError
        from sap_fica_mcp.domain.models import Aging, AgingBucket

        async def read(grant: Grant):
            if request.key_date is None:
                raise SAPDataValidationError()
            rows = await self.adapter.balance_items(request, grant)
            self.policy.validate_rows(grant, rows)
            calculate(request, rows, self.adapter.source)
            totals = {}
            counts = {}
            order = ("not_overdue", "1_30", "31_60", "61_90", "over_90")
            with localcontext() as context:
                context.prec = 38
                for row in rows:
                    if row.clearing_status == "9" or (
                        row.statistical and not request.include_statistical
                    ):
                        continue
                    days = (request.key_date - row.due_date).days
                    bucket = order[
                        0
                        if days <= 0
                        else 1
                        if days <= 30
                        else 2
                        if days <= 60
                        else 3
                        if days <= 90
                        else 4
                    ]
                    key = (bucket, row.currency)
                    totals[key] = totals.get(key, Decimal(0)) + row.open_amount
                    counts[key] = counts.get(key, 0) + 1
            return Aging(
                contract_account=request.contract_account,
                key_date=request.key_date,
                include_statistical=request.include_statistical,
                buckets=[
                    AgingBucket(bucket=b, currency=c, amount=totals[b, c], item_count=counts[b, c])
                    for b, c in sorted(totals, key=lambda k: (order.index(k[0]), k[1]))
                ],
                record_status="records" if totals else "no_records",
                calculation_source=self.adapter.source
                + "; signed open amounts grouped by days after net due date; due today is not overdue; not SAP due-amount calculation",
            )

        return await self.run(identity, request, "get_fica_aging", read)
