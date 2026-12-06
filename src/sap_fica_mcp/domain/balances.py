from datetime import date
from decimal import Decimal, localcontext
from sap_fica_mcp.domain.errors import SAPDataValidationError
from sap_fica_mcp.domain.models import BalanceRequest, Item, Balance, CurrencyBalance


def calculate(
    request: BalanceRequest, items: list[Item], source: str, due: bool = False
) -> Balance:
    identities = [i.identity() for i in items]
    if len(set(identities)) != len(identities):
        raise SAPDataValidationError()
    if any(
        i.contract_account != request.contract_account
        or (request.business_partner and i.business_partner != request.business_partner)
        for i in items
    ):
        raise SAPDataValidationError()
    selected = [
        i
        for i in items
        if i.clearing_status != "9" and (request.include_statistical or not i.statistical)
    ]
    totals: dict[str, Decimal] = {}
    with localcontext() as ctx:
        ctx.prec = 38
        for item in selected:
            amount = item.due_amount if due else item.open_amount
            totals[item.currency] = totals.get(item.currency, Decimal(0)) + amount
    return Balance(
        contract_account=request.contract_account,
        business_partner=request.business_partner,
        key_date=request.key_date or date.today(),
        balances=[CurrencyBalance(currency=c, amount=a) for c, a in sorted(totals.items())],
        item_count=len(selected),
        include_statistical=request.include_statistical,
        calculation_source=source,
        record_status="records" if selected else "no_records",
    )
