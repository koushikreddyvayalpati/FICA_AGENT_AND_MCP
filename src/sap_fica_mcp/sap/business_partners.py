"""Reviewed OData V2 Business Partner master-data reads."""

import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from xml.etree import ElementTree as ET

from sap_fica_mcp.domain.errors import (
    AccountAccessDenied,
    FICAError,
    SAPDataValidationError,
    UnsupportedOperation,
)
from sap_fica_mcp.domain.models import BalanceRequest, Model
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.security.authorization import BusinessPartnerAccess, Grant

ROOT = "/sap/opu/odata/sap/API_BUSINESS_PARTNER/"
ENTITY = ROOT + "A_BusinessPartner"
NS = {"e": "http://schemas.microsoft.com/ado/2008/09/edm"}
# Selected properties from the supplied API_BUSINESS_PARTNER.A_BusinessPartnerType.
FIELDS = {
    "BusinessPartner": 10,
    "Customer": 10,
    "Supplier": 10,
    "BusinessPartnerCategory": 1,
    "BusinessPartnerFullName": 81,
    "BusinessPartnerGrouping": 4,
    "BusinessPartnerName": 81,
    "FirstName": 40,
    "LastName": 40,
    "OrganizationBPName1": 40,
    "OrganizationBPName2": 40,
    "OrganizationBPName3": 40,
    "OrganizationBPName4": 40,
    "BusinessPartnerIsBlocked": None,
    "IsMarkedForArchiving": None,
}
PATH = re.compile(re.escape(ENTITY) + r"(?:\('[0-9]{1,10}'\))?")


class BusinessPartners(Model):
    records: list[dict[str, str | bool | None]]
    returned_record_count: int
    truncated: bool
    record_status: Literal["records", "no_records"]
    scope: Literal["authorized_business_partners"] = "authorized_business_partners"
    calculation_source: str = "SAP OData V2 GET: API_BUSINESS_PARTNER/A_BusinessPartner"


def validate_metadata(xml: bytes) -> None:
    metadata = inspect_metadata(xml)
    if metadata.entities.get(
        "A_BusinessPartner"
    ) != "API_BUSINESS_PARTNER.A_BusinessPartnerType" or metadata.keys.get(
        "A_BusinessPartnerType"
    ) != ("BusinessPartner",):
        raise UnsupportedOperation({"reason": "business_partner_contract_changed"})
    root = ET.fromstring(xml)
    entity = root.find(
        ".//e:Schema[@Namespace='API_BUSINESS_PARTNER']/e:EntityType[@Name='A_BusinessPartnerType']",
        NS,
    )
    if entity is None:
        raise UnsupportedOperation()
    props = {p.get("Name"): p.attrib for p in entity.findall("e:Property", NS)}
    for field, length in FIELDS.items():
        prop = props.get(field, {})
        if (
            prop.get("Type") != ("Edm.Boolean" if length is None else "Edm.String")
            or (length is not None and prop.get("MaxLength") != str(length))
            or (field == "BusinessPartner" and prop.get("Nullable") != "false")
            or (
                field == "BusinessPartner"
                and prop.get("{http://www.sap.com/Protocols/SAPData}filterable") == "false"
            )
        ):
            raise UnsupportedOperation({"reason": "business_partner_property_changed"})
    creation = props.get("CreationDate", {})
    if (
        creation.get("Type") != "Edm.DateTime"
        or creation.get("Precision") != "0"
        or creation.get("{http://www.sap.com/Protocols/SAPData}filterable") == "false"
    ):
        raise UnsupportedOperation({"reason": "business_partner_creation_date_changed"})


class BusinessPartnerAdapter:
    def __init__(self, client: SAPClient) -> None:
        self.client = client
        self.ready = False
        self.registered = False
        self.unavailable: str | None = None

    async def initialize(self) -> None:
        self.ready = False
        self.unavailable = None
        self.client.approved_read_paths[:] = [
            p for p in self.client.approved_read_paths if p.pattern != PATH.pattern
        ]
        if not self.client.settings.sap_business_partner_enabled:
            return
        try:
            validate_metadata(await self.client.business_partner_metadata())
            self.client.approved_read_paths.append(PATH)
            self.ready = True
        except FICAError as error:
            self.unavailable = type(error).__name__

    async def read(
        self, request: BalanceRequest, grant: Grant, limit: int = 10, single: bool = False
    ) -> BusinessPartners:
        if not self.ready:
            raise UnsupportedOperation({"reason": "service_not_metadata_validated"})
        if (
            request.contract_account != grant.contract_account
            or not grant.business_partner_wide_read
        ):
            raise AccountAccessDenied({"reason": "business_partner_wide_read_required"})
        allowed = grant.business_partners
        if request.business_partner is not None:
            if request.business_partner not in allowed:
                raise AccountAccessDenied()
            allowed = frozenset({request.business_partner})
        if not allowed or any(not re.fullmatch(r"[0-9]{1,10}", bp) for bp in allowed):
            raise AccountAccessDenied()
        return await self.query(
            BusinessPartnerAccess(business_partners=allowed),
            request.business_partner if single else None,
            limit,
        )

    async def query(
        self,
        access: BusinessPartnerAccess,
        business_partner: str | None = None,
        top: int = 10,
        created_from: date | None = None,
        created_to: date | None = None,
    ) -> BusinessPartners:
        if not self.ready:
            raise UnsupportedOperation({"reason": "service_not_metadata_validated"})
        allowed = access.business_partners
        if allowed is not None and (
            not allowed or any(not re.fullmatch(r"[0-9]{1,10}", bp) for bp in allowed)
        ):
            raise AccountAccessDenied()
        if business_partner is not None and (
            not re.fullmatch(r"[0-9]{1,10}", business_partner)
            or (allowed is not None and business_partner not in allowed)
        ):
            raise AccountAccessDenied()
        if not 1 <= top <= 100 or (allowed is not None and len(allowed) > 100):
            raise UnsupportedOperation({"reason": "business_partner_scope_limit"})
        if (created_from is None) != (created_to is None) or (
            created_from is not None
            and created_to is not None
            and (created_from > created_to or created_to == date.max)
        ):
            raise SAPDataValidationError({"reason": "invalid_creation_date_range"})
        single = business_partner is not None
        limit = top
        params = {"$format": "json", "$select": ",".join(FIELDS)}
        predicates = []
        path = ENTITY
        if single:
            path += f"('{business_partner}')"
        else:
            params["$top"] = str(top)
            if allowed is not None:
                predicates.append(
                    "(" + " or ".join(f"BusinessPartner eq '{bp}'" for bp in sorted(allowed)) + ")"
                )
        if created_from is not None and created_to is not None:
            if single:
                raise SAPDataValidationError()
            params["$select"] += ",CreationDate"
            predicates.extend(
                [
                    f"CreationDate ge datetime'{created_from.isoformat()}T00:00:00'",
                    f"CreationDate lt datetime'{(created_to + timedelta(days=1)).isoformat()}T00:00:00'",
                ]
            )
        if predicates:
            params["$filter"] = " and ".join(predicates)
        payload = await self.client.get(path, params)
        data = payload.get("d")
        if not isinstance(data, dict):
            raise SAPDataValidationError()
        rows = [data] if single else data.get("results")
        if not isinstance(rows, list) or len(rows) > (1 if single else limit):
            raise SAPDataValidationError()
        clean = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise SAPDataValidationError()
            bp = row.get("BusinessPartner")
            if (
                not isinstance(bp, str)
                or not re.fullmatch(r"[0-9]{1,10}", bp)
                or (allowed is not None and bp not in allowed)
                or (business_partner is not None and bp != business_partner)
            ):
                raise AccountAccessDenied()
            if bp in seen:
                raise SAPDataValidationError()
            seen.add(bp)
            record = {}
            for field, length in FIELDS.items():
                if field not in row:
                    raise SAPDataValidationError()
                value = row[field]
                if value is not None and (
                    (length is None and not isinstance(value, bool))
                    or (length is not None and (not isinstance(value, str) or len(value) > length))
                ):
                    raise SAPDataValidationError()
                record[field] = value
            if created_from is not None and created_to is not None:
                value = row.get("CreationDate")
                match = (
                    re.fullmatch(r"/Date\((-?[0-9]{1,16})\)/", value)
                    if isinstance(value, str)
                    else None
                )
                if match is None:
                    raise SAPDataValidationError()
                epoch = datetime(1970, 1, 1, tzinfo=UTC)
                lower = (datetime.combine(created_from, time.min, UTC) - epoch) // timedelta(
                    milliseconds=1
                )
                upper = (
                    datetime.combine(created_to + timedelta(days=1), time.min, UTC) - epoch
                ) // timedelta(milliseconds=1)
                if not lower <= int(match[1]) < upper:
                    raise SAPDataValidationError({"reason": "date_selection_mismatch"})
                record["CreationDate"] = value
            clean.append(record)
        # Do not follow or expose provider continuation URLs. A full page may be partial.
        truncated = not single and (
            bool(data.get("__next"))
            or (len(rows) == limit and (allowed is None or len(allowed) > len(rows)))
        )
        return BusinessPartners(
            records=clean,
            returned_record_count=len(clean),
            truncated=truncated,
            record_status="records" if clean else "no_records",
        )
