import re
from urllib.parse import urlsplit, parse_qsl, unquote
from sap_fica_mcp.domain.errors import UnsupportedOperation, IncompleteResultError

CONTRACT = "/sap/opu/odata4/sap/api_contractaccount/srvd_a2x/sap/api_contractaccount/0001/"
DUNNING = "/sap/opu/odata4/sap/api_cadunning/srvd_a2x/sap/api_cadunning/0001/"
LINE_ITEMS = "/sap/opu/odata/sap/O2C_FICA_BPLINEITEMS_SRV/"
READ_PATHS = {
    CONTRACT + "ContractAccount",
    CONTRACT + "ContractAccountPartner",
    DUNNING + "CADunning",
    DUNNING + "CADunningItem",
    LINE_ITEMS + "C_CABusinessPartnerLineItem",
}


BALANCE_PATH = re.compile(
    re.escape(CONTRACT) + r"ContractAccount\(ContractAccount='[0-9]{1,20}'\)/"
    r"SAP__self\.RetrieveAccountBalance\(BusinessPartner='[0-9]{1,20}',"
    r"CompanyCode='[A-Z0-9]{4}',ClearedDocItemsAreSelected=false,"
    r"StatisticalDocItemsAreSelected=(?:true|false),"
    r"DocOpenItemReconstructionDate=[0-9]{4}-[0-9]{2}-[0-9]{2}\)"
)

LIVE_BALANCE_PATH = re.compile(
    re.escape(CONTRACT) + r"ContractAccount\('[0-9]{1,12}'\)/SAP__self\.RetrieveAccountBalance\("
    r"BusinessPartner='[0-9]{1,10}',CAContract='',ClearedDocItemsAreSelected=false,"
    r"StatisticalDocItemsAreSelected=(?:true|false),DocOpenItemReconstructionDate=[0-9]{4}-[0-9]{2}-[0-9]{2},"
    r"InstlmntPlnOriglDocItmsAreSeld=false,CollvBillOriglDocItmsAreSeld=false,"
    r"CAMainTransaction='',CASubTransaction='',CAStatisticalItemCode='',CAClearingReason='',CompanyCode='[A-Z0-9]{4}',"
    + ",".join(
        f"From{field}=0001-01-01,To{field}=9999-12-31"
        for field in (
            "DocumentDate",
            "PostingDate",
            "NetDueDate",
            "CashDiscountDueDate",
            "DeferralDate",
            "ClearingDate",
        )
    )
    + r"\)"
)


def validate_path(path: str) -> None:
    if (
        path not in READ_PATHS
        and BALANCE_PATH.fullmatch(path) is None
        and LIVE_BALANCE_PATH.fullmatch(path) is None
    ):
        raise UnsupportedOperation()


def continuation(link: str, initial: str) -> str:
    """Only opaque skip tokens may vary; never follow changed scope or entity."""
    a, b = urlsplit(initial), urlsplit(link)
    if (a.scheme, a.netloc, a.path) != (b.scheme, b.netloc, b.path) or b.fragment:
        raise IncompleteResultError()
    if unquote(b.path) != b.path or b.username or b.password:
        raise IncompleteResultError()
    aq, bq = parse_qsl(a.query, keep_blank_values=True), parse_qsl(b.query, keep_blank_values=True)
    if len(bq) != len(dict(bq)) or any(k not in dict(aq) and k != "$skiptoken" for k, _ in bq):
        raise IncompleteResultError()
    if [(k, v) for k, v in aq if k != "$skiptoken"] != [(k, v) for k, v in bq if k != "$skiptoken"]:
        # Order is irrelevant, duplicates are not.
        if {k: v for k, v in aq if k != "$skiptoken"} != {k: v for k, v in bq if k != "$skiptoken"}:
            raise IncompleteResultError()
    if not dict(bq).get("$skiptoken"):
        raise IncompleteResultError()
    return link
