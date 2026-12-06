"""Fail-closed binding compiler, currently supported only by a synthetic CSDL contract.

Actual SAP metadata may have additional parameters/composite keys. Those contracts
must fail rather than inherit invented defaults. Production registration stays off.
"""

from datetime import date
from xml.etree import ElementTree as ET
from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.sap.urls import CONTRACT
from sap_fica_mcp.domain.models import BalanceRequest
from sap_fica_mcp.domain.errors import UnsupportedOperation
from sap_fica_mcp.security.authorization import Grant

PARAMETERS = (
    ("BusinessPartner", "Edm.String"),
    ("CompanyCode", "Edm.String"),
    ("ClearedDocItemsAreSelected", "Edm.Boolean"),
    ("StatisticalDocItemsAreSelected", "Edm.Boolean"),
    ("DocOpenItemReconstructionDate", "Edm.Date"),
)


class BalanceBinding:
    def __init__(self, xml: bytes) -> None:
        metadata = inspect_metadata(xml)
        root = ET.fromstring(xml)  # already rejects declarations/entities and excessive size
        schemas = [node for node in root.iter() if node.tag.endswith("}Schema")]
        functions = [
            node
            for node in root.iter()
            if node.tag.endswith("}Function")
            and node.attrib.get("Name") == "RetrieveAccountBalance"
        ]
        if (
            len(functions) != 1
            or len(schemas) != 1
            or schemas[0].attrib.get("Alias") != "SAP__self"
        ):
            raise UnsupportedOperation()
        namespace = schemas[0].attrib.get("Namespace", "")
        function = functions[0]
        params = tuple(
            (p.attrib.get("Name"), p.attrib.get("Type"))
            for p in function
            if p.tag.endswith("}Parameter")
        )
        entity_type = metadata.entities.get("ContractAccount", "")
        if (
            function.attrib.get("IsBound") != "true"
            or not params
            or params[0][1] != entity_type
            or not entity_type.startswith(namespace + ".")
            or metadata.keys.get(entity_type.rsplit(".", 1)[-1]) != ("ContractAccount",)
            or params[1:] != PARAMETERS
        ):
            raise UnsupportedOperation()

    def path(self, request: BalanceRequest, grant: Grant) -> str:
        # Single scope per request. Do not implement unbounded BP/company fan-out.
        if len(grant.company_codes) != 1 or len(grant.business_partners) != 1:
            raise UnsupportedOperation()
        bp = request.business_partner or next(iter(grant.business_partners))
        if request.contract_account != grant.contract_account or bp not in grant.business_partners:
            raise UnsupportedOperation()
        company = next(iter(grant.company_codes))
        key_date = request.key_date or date.today()
        selected = "true" if request.include_statistical else "false"
        return (
            CONTRACT
            + f"ContractAccount(ContractAccount='{request.contract_account}')/"
            + "SAP__self.RetrieveAccountBalance("
            + f"BusinessPartner='{bp}',CompanyCode='{company}',"
            + "ClearedDocItemsAreSelected=false,"
            + f"StatisticalDocItemsAreSelected={selected},"
            + f"DocOpenItemReconstructionDate={key_date.isoformat()})"
        )
