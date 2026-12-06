from sap_fica_mcp.domain.errors import UnsupportedOperation
from datetime import date
from pydantic import ValidationError
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.sap.urls import DUNNING
from sap_fica_mcp.security.authorization import Grant
from sap_fica_mcp.domain.models import DunningItem, DunningNotice
from sap_fica_mcp.domain.errors import SAPDataValidationError, AccountAccessDenied


class Dunning:
    """Mock-tested only: deliberately absent from production registration."""

    def __init__(self, odata: ODataV4) -> None:
        if not odata.client.mock:
            raise UnsupportedOperation()
        self.odata = odata

    async def items(self, grant: Grant, limit: int) -> list[DunningItem]:
        if not 1 <= limit <= 100:
            raise SAPDataValidationError()
        rows = await self.odata.collection(
            DUNNING + "CADunningItem",
            {
                "$filter": f"ContractAccount eq '{grant.contract_account}'",
                "$select": "ContractAccount,BusinessPartner,CADocumentNumber,CANetDueDate,CADunningAmount,CADunningLevel,TransactionCurrency",
            },
        )
        try:
            result = []
            for row in rows:
                if (
                    row["ContractAccount"] != grant.contract_account
                    or row["BusinessPartner"] not in grant.business_partners
                ):
                    raise AccountAccessDenied()
                result.append(
                    DunningItem(
                        document=row["CADocumentNumber"],
                        due_date=row["CANetDueDate"],
                        amount=row["CADunningAmount"],
                        level=row["CADunningLevel"],
                        currency=row["TransactionCurrency"],
                    )
                )
            return result[:limit]
        except (KeyError, ValidationError):
            raise SAPDataValidationError() from None

    async def history(
        self, grant: Grant, start: date, end: date, limit: int
    ) -> list[DunningNotice]:
        if not 0 <= (end - start).days <= 366 or not 1 <= limit <= 100:
            raise SAPDataValidationError()
        rows = await self.odata.collection(
            DUNNING + "CADunning",
            {
                "$filter": f"ContractAccount eq '{grant.contract_account}' and CAMassRunDate ge {start.isoformat()} and CAMassRunDate le {end.isoformat()}",
                "$select": "ContractAccount,BusinessPartner,CAMassRunDate,CADunningLevel,CADunningAmount,TransactionCurrency,CADunningNoticeIsReversed",
            },
        )
        try:
            result = []
            for row in rows:
                if (
                    row["ContractAccount"] != grant.contract_account
                    or row["BusinessPartner"] not in grant.business_partners
                ):
                    raise AccountAccessDenied()
                result.append(
                    DunningNotice(
                        run_date=row["CAMassRunDate"],
                        level=row["CADunningLevel"],
                        amount=row["CADunningAmount"],
                        currency=row["TransactionCurrency"],
                        reversed=row["CADunningNoticeIsReversed"],
                    )
                )
            return result[:limit]
        except (KeyError, ValidationError):
            raise SAPDataValidationError() from None
