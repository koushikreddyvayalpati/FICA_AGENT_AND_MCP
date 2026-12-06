from sap_fica_mcp.domain.models import BalanceRequest, Item
from sap_fica_mcp.domain.errors import UnsupportedOperation
from sap_fica_mcp.security.authorization import Grant
from sap_fica_mcp.sap.balance_binding import BalanceBinding
from sap_fica_mcp.sap.normalization import balance_item
from sap_fica_mcp.sap.odata import ODataV4


class BalanceFunctionAdapter:
    source = "RetrieveAccountBalance (synthetic metadata contract, unverified in SAP)"

    def __init__(self, odata: ODataV4, metadata: bytes) -> None:
        # No live calls until the actual metadata/semantics have been reviewed.
        if not odata.client.mock:
            raise UnsupportedOperation()
        self.odata = odata
        self.binding = BalanceBinding(metadata)

    async def balance_items(self, request: BalanceRequest, grant: Grant) -> list[Item]:
        path = self.binding.path(request, grant)
        rows = await self.odata.collection(path, {})
        company = next(iter(grant.company_codes))
        return [balance_item(row, company_code=company) for row in rows]
