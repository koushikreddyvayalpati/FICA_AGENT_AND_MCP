from datetime import date
from decimal import Decimal
from sap_fica_mcp.domain.models import DunningItem, DunningNotice
from sap_fica_mcp.domain.errors import UnsupportedOperation, SAPDataValidationError
from sap_fica_mcp.security.authorization import Grant


class MockDunning:
    """Synthetic demonstration only; no claims about the known SAP account."""

    def check(self, grant: Grant) -> None:
        if (
            grant.contract_account != "20000140"
            or "1000586" not in grant.business_partners
            or "1000" not in grant.company_codes
        ):
            raise UnsupportedOperation()

    async def items(self, grant: Grant, limit: int) -> list[DunningItem]:
        self.check(grant)
        return [
            DunningItem(
                document="1000006",
                due_date=date(2026, 1, 1),
                amount=Decimal("10.00"),
                level="1",
                currency="USD",
            )
        ][:limit]

    async def history(
        self, grant: Grant, start: date, end: date, limit: int
    ) -> list[DunningNotice]:
        self.check(grant)
        if not 0 <= (end - start).days <= 366:
            raise SAPDataValidationError()
        if not start <= date(2026, 1, 31) <= end:
            return []
        return [
            DunningNotice(
                run_date=date(2026, 1, 31),
                level="1",
                amount=Decimal("10.00"),
                currency="USD",
                reversed=False,
            )
        ][:limit]
