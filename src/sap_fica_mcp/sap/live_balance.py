"""Confirmed S/4HANA balance GET contract; no fixture fallback or generic SAP queries."""

import re
from xml.etree import ElementTree as ET

from sap_fica_mcp.domain.errors import AccountAccessDenied, UnsupportedOperation
from sap_fica_mcp.domain.models import (
    Account,
    AccountDetails,
    AccountPartner,
    BalanceRequest,
    Item,
    ItemField,
    SelectedItem,
)
from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.sap.normalization import balance_item
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.sap.urls import CONTRACT
from sap_fica_mcp.security.authorization import Grant

NAMESPACE = "com.sap.gateway.srvd_a2x.api_contractaccount.v0001"
DATE_FILTERS = (
    "DocumentDate",
    "PostingDate",
    "NetDueDate",
    "CashDiscountDueDate",
    "DeferralDate",
    "ClearingDate",
)
PARAMETERS = (
    ("BusinessPartner", "Edm.String"),
    ("CAContract", "Edm.String"),
    ("ClearedDocItemsAreSelected", "Edm.Boolean"),
    ("StatisticalDocItemsAreSelected", "Edm.Boolean"),
    ("DocOpenItemReconstructionDate", "Edm.Date"),
    ("InstlmntPlnOriglDocItmsAreSeld", "Edm.Boolean"),
    ("CollvBillOriglDocItmsAreSeld", "Edm.Boolean"),
    ("CAMainTransaction", "Edm.String"),
    ("CASubTransaction", "Edm.String"),
    ("CAStatisticalItemCode", "Edm.String"),
    ("CAClearingReason", "Edm.String"),
    ("CompanyCode", "Edm.String"),
) + tuple((prefix + field, "Edm.Date") for field in DATE_FILTERS for prefix in ("From", "To"))


class LiveBalanceBinding:
    def __init__(self, xml: bytes) -> None:
        metadata = inspect_metadata(xml)
        root = ET.fromstring(xml)
        schemas = [n for n in root.iter() if n.tag.endswith("}Schema")]
        functions = [
            n
            for n in root.iter()
            if n.tag.endswith("}Function") and n.get("Name") == "RetrieveAccountBalance"
        ]
        entity = NAMESPACE + ".ContractAccountType"
        if (
            len(schemas) != 1
            or schemas[0].get("Namespace") != NAMESPACE
            or schemas[0].get("Alias") != "SAP__self"
            or len(functions) != 1
            or metadata.entities.get("ContractAccount") != entity
            or metadata.keys.get("ContractAccountType") != ("ContractAccount",)
        ):
            raise UnsupportedOperation()
        function = functions[0]
        parameters = [
            (p.get("Name"), p.get("Type")) for p in function if p.tag.endswith("}Parameter")
        ]
        returns = [n for n in function if n.tag.endswith("}ReturnType")]
        if (
            function.get("IsBound") != "true"
            or parameters != [("_it", entity), *PARAMETERS]
            or len(returns) != 1
            or returns[0].get("Type")
            != f"Collection({NAMESPACE}.ContractAccountRetrieveAccountBalanceResult_Type)"
        ):
            raise UnsupportedOperation()

    def path(self, request: BalanceRequest, grant: Grant) -> str:
        if (
            request.contract_account != grant.contract_account
            or len(request.contract_account) > 12
            or request.key_date is None
            or len(grant.company_codes) != 1
        ):
            raise UnsupportedOperation()
        if request.business_partner:
            bp = request.business_partner
        elif len(grant.business_partners) == 1:
            bp = next(iter(grant.business_partners))
        else:
            raise UnsupportedOperation({"reason": "multiple_business_partners_select_one"})
        if bp not in grant.business_partners:
            raise AccountAccessDenied({"reason": "business_partner_outside_grant"})
        company = next(iter(grant.company_codes))
        if not re.fullmatch(r"[A-Z0-9]{4}", company) or not re.fullmatch(r"[0-9]{1,10}", bp):
            raise UnsupportedOperation()
        values = {
            "BusinessPartner": f"'{bp}'",
            "CAContract": "''",
            "ClearedDocItemsAreSelected": "false",
            "StatisticalDocItemsAreSelected": str(request.include_statistical).lower(),
            "DocOpenItemReconstructionDate": request.key_date.isoformat(),
            "InstlmntPlnOriglDocItmsAreSeld": "false",
            "CollvBillOriglDocItmsAreSeld": "false",
            "CAMainTransaction": "''",
            "CASubTransaction": "''",
            "CAStatisticalItemCode": "''",
            "CAClearingReason": "''",
            "CompanyCode": f"'{company}'",
        }
        for field in DATE_FILTERS:
            values["From" + field], values["To" + field] = "0001-01-01", "9999-12-31"
        return (
            CONTRACT
            + f"ContractAccount('{request.contract_account}')/SAP__self.RetrieveAccountBalance("
            + ",".join(f"{name}={values[name]}" for name, _ in PARAMETERS)
            + ")"
        )


class LiveBalanceAdapter:
    source = "SAP S/4HANA RetrieveAccountBalance (authenticated OData V4 GET)"

    def __init__(self, odata: ODataV4) -> None:
        self.odata = odata
        self.binding: LiveBalanceBinding | None = None
        self.master_supported = False
        self.result_properties: set[str] = set()
        from sap_fica_mcp.sap.scoped_reads import ScopedReadAdapters

        self.read_services = ScopedReadAdapters(odata)
        from sap_fica_mcp.sap.business_partners import BusinessPartnerAdapter

        self.business_partners = BusinessPartnerAdapter(odata.client)

    async def initialize(self) -> None:
        xml = await self.odata.client.contract_metadata()
        self.binding = LiveBalanceBinding(xml)
        metadata = inspect_metadata(xml)
        root = ET.fromstring(xml)
        self.result_properties = {
            child.attrib["Name"]
            for node in root.iter()
            if node.get("Name") == "ContractAccountRetrieveAccountBalanceResult_Type"
            for child in node
            if child.tag.endswith("}Property")
        }
        required = {
            "ContractAccountType": {"ContractAccount", "ContractAccountCategory"},
            "ContractAccountPartnerType": {
                "ContractAccount",
                "BusinessPartner",
                "CAStandardCompanyCode",
                "ContractAccountName",
            },
        }
        fields = {
            n.get("Name"): {
                p.get("Name")
                for p in n
                if p.tag.endswith("}Property") and p.get("Type") == "Edm.String"
            }
            for n in root.iter()
            if n.tag.endswith("}EntityType")
        }
        self.master_supported = (
            metadata.entities.get("ContractAccountPartner")
            == NAMESPACE + ".ContractAccountPartnerType"
            and metadata.keys.get("ContractAccountPartnerType")
            == ("ContractAccount", "BusinessPartner")
            and all(names <= fields.get(entity, set()) for entity, names in required.items())
        )

        await self.read_services.initialize()
        await self.business_partners.initialize()

    async def account(self, grant: Grant) -> Account:
        # Master-data provider read remains unverified and is not registered as a live tool.
        raise UnsupportedOperation()

    async def resolve_business_partners(self, account: str, company: str) -> frozenset[str]:
        """Called only after broad consultant identity/company permission is established."""
        from sap_fica_mcp.domain.errors import SAPBusinessError, SAPDataValidationError

        if (
            not self.master_supported
            or not re.fullmatch(r"[0-9]{1,12}", account)
            or not re.fullmatch(r"[A-Z0-9]{4}", company)
        ):
            raise UnsupportedOperation()
        rows = await self.odata.collection(
            CONTRACT + "ContractAccountPartner",
            {
                "$filter": f"ContractAccount eq '{account}' and CAStandardCompanyCode eq '{company}'",
                "$select": "ContractAccount,BusinessPartner,CAStandardCompanyCode",
            },
        )
        if any(
            r.get("ContractAccount") != account or r.get("CAStandardCompanyCode") != company
            for r in rows
        ):
            raise AccountAccessDenied({"reason": "sap_response_scope_mismatch"})
        if any(
            not isinstance(r.get("BusinessPartner"), str)
            or not re.fullmatch(r"[0-9]{1,10}", r["BusinessPartner"])
            for r in rows
        ):
            raise SAPDataValidationError()
        partners = frozenset(r["BusinessPartner"] for r in rows)
        if len(partners) != len(rows):
            raise SAPDataValidationError()
        if not partners:
            raise SAPBusinessError({"reason": "no_visible_account_relationship"})
        return partners

    async def account_details(self, request: BalanceRequest, grant: Grant) -> AccountDetails:
        if not self.master_supported or self.binding is None:
            raise UnsupportedOperation()
        # Reuse strict scope and identifier checks, without using the date in a master read.
        from datetime import date

        company = next(iter(grant.company_codes))
        bps = (
            {request.business_partner} if request.business_partner else set(grant.business_partners)
        )
        for bp in sorted(bps):
            scoped = request.model_copy(
                update={"key_date": date(2000, 1, 1), "business_partner": bp}
            )
            self.binding.path(scoped, grant)
        bp_filter = " or ".join(f"BusinessPartner eq '{bp}'" for bp in sorted(bps))
        if len(bps) > 1:
            bp_filter = "(" + bp_filter + ")"
        rows = await self.odata.collection(
            CONTRACT + "ContractAccountPartner",
            {
                "$filter": f"ContractAccount eq '{request.contract_account}' and {bp_filter} and CAStandardCompanyCode eq '{company}'",
                "$select": "ContractAccount,BusinessPartner,CAStandardCompanyCode,ContractAccountName",
            },
        )
        if any(
            r.get("ContractAccount") != request.contract_account
            or r.get("BusinessPartner") not in bps
            or r.get("CAStandardCompanyCode") != company
            for r in rows
        ):
            raise AccountAccessDenied({"reason": "sap_response_scope_mismatch"})
        if len({r["BusinessPartner"] for r in rows}) != len(rows):
            from sap_fica_mcp.domain.errors import SAPDataValidationError

            raise SAPDataValidationError()
        partners = [
            AccountPartner(
                contract_account=r["ContractAccount"],
                business_partner=r["BusinessPartner"],
                company_code=r["CAStandardCompanyCode"],
                account_name=r["ContractAccountName"],
            )
            for r in rows
        ]
        category = None
        if partners:
            headers = await self.odata.collection(
                CONTRACT + "ContractAccount",
                {
                    "$filter": f"ContractAccount eq '{request.contract_account}'",
                    "$select": "ContractAccount,ContractAccountCategory",
                },
            )
            if any(r.get("ContractAccount") != request.contract_account for r in headers):
                raise AccountAccessDenied({"reason": "sap_response_scope_mismatch"})
            if len(headers) != 1 or not isinstance(headers[0].get("ContractAccountCategory"), str):
                from sap_fica_mcp.domain.errors import SAPDataValidationError

                raise SAPDataValidationError()
            category = headers[0]["ContractAccountCategory"]
        return AccountDetails(
            contract_account=request.contract_account,
            category=category,
            partners=partners,
            record_status="records" if partners else "no_records",
            calculation_source="SAP S/4HANA ContractAccount and scoped ContractAccountPartner GET; no_records means no visible matching relationship",
        )

    async def selected_open_items(
        self, request: BalanceRequest, grant: Grant, fields: list[ItemField]
    ) -> list[SelectedItem]:
        from sap_fica_mcp.sap.item_selection import sap_select, validate_selected

        if self.binding is None:
            raise UnsupportedOperation()
        selection = sap_select(fields)
        if not set(selection.split(",")) <= self.result_properties:
            raise UnsupportedOperation({"reason": "requested_fields_missing_from_metadata"})
        # Fixed mapped properties only; no caller-supplied OData expressions.
        path = self.binding.path(request, grant)
        rows = await self.odata.collection(path, {"$select": selection})
        return validate_selected(rows, request, grant, fields)

    async def balance_items(self, request: BalanceRequest, grant: Grant) -> list[Item]:
        if self.binding is None:
            raise UnsupportedOperation()
        rows = await self.odata.collection(self.binding.path(request, grant), {})
        company = next(iter(grant.company_codes))
        bp = request.business_partner or next(iter(grant.business_partners))
        if any(
            (r.get("ContractAccount"), r.get("BusinessPartner"), r.get("CompanyCode"))
            != (request.contract_account, bp, company)
            for r in rows
        ):
            raise AccountAccessDenied({"reason": "sap_response_scope_mismatch"})
        return [balance_item(row, company_code=company) for row in rows]
