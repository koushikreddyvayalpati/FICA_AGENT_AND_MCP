"""Metadata-validated, explicitly scoped GET adapters for the supplied service contracts."""

import asyncio
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from importlib.resources import files
from typing import Annotated, Any, Literal
from uuid import UUID
from xml.etree import ElementTree as ET

from pydantic import Field

from sap_fica_mcp.domain.errors import (
    AccountAccessDenied,
    FICAError,
    SAPDataValidationError,
    UnsupportedOperation,
)
from sap_fica_mcp.domain.models import BalanceRequest, Currency, Identifier, Limit, Model
from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.sap.read_specs import SPECS
from sap_fica_mcp.security.authorization import Grant

NS = {"e": "http://docs.oasis-open.org/odata/ns/edm"}


AccountID = Annotated[str, Field(pattern=r"^[0-9]{1,12}$")]
PartnerID = Annotated[str, Field(pattern=r"^[0-9]{1,10}$")]


class ReadRequest(BalanceRequest):
    contract_account: AccountID
    business_partner: PartnerID | None = None
    display_currency: Currency | None = None
    document_number: AccountID | None = None
    from_date: date | None = None
    to_date: date | None = None
    limit: Limit = 20


class ScopedRecords(Model):
    contract_account: Identifier
    business_partner: Identifier
    source_entity: str
    calculation_source: str
    scope: str
    records: list[dict[str, str | bool | None]]
    total_record_count: int
    truncated: bool
    record_status: Literal["records", "no_records"]
    amounts_aggregated: Literal[False] = False


def validate_contract(xml: bytes, name: str, contract: dict[str, Any]) -> None:
    metadata = inspect_metadata(xml)
    spec = SPECS[name]
    root = ET.fromstring(xml)
    namespace = contract["namespace"]
    schemas = root.findall(".//e:Schema", NS)
    if len(schemas) != 1 or schemas[0].get("Namespace") != namespace:
        raise UnsupportedOperation({"reason": "service_namespace_mismatch"})
    if metadata.entities.get(spec.entity) != namespace + "." + contract["entity_type"]:
        raise UnsupportedOperation({"reason": "entity_binding_mismatch"})
    types = {t.get("Name"): t for t in schemas[0].findall("e:EntityType", NS)}
    if metadata.keys.get(contract["data_type"]) != tuple(contract["keys"]):
        raise UnsupportedOperation({"reason": "entity_keys_changed"})
    if contract["data_type"] not in types:
        raise UnsupportedOperation({"reason": "result_entity_missing"})
    properties = {
        p.get("Name"): dict(p.attrib)
        for p in types[contract["data_type"]].findall("e:Property", NS)
    }
    for key, expected in contract["properties"].items():
        actual = properties.get(key, {})
        if any(
            actual.get(field) != expected.get(field)
            for field in ("Type", "Nullable", "MaxLength", "Precision", "Scale")
        ):
            raise UnsupportedOperation({"reason": "selected_property_changed"})
    if spec.parameterized:
        parent = types[contract["entity_type"]]
        props = {p.get("Name"): dict(p.attrib) for p in parent.findall("e:Property", NS)}
        nav = {p.get("Name"): dict(p.attrib) for p in parent.findall("e:NavigationProperty", NS)}
        expected = contract["parameter"]
        if (
            metadata.keys.get(contract["entity_type"]) != ("P_DisplayCurrency",)
            or props != expected["properties"]
            or nav.get("Set") != expected["navigation"]["Set"]
        ):
            raise UnsupportedOperation({"reason": "currency_parameter_contract_changed"})
    # A parameter entity itself is non-readable; reads target its declared contained Set.
    for annotations in schemas[0].findall("e:Annotations", NS):
        target = annotations.get("Target", "")
        if not (target.endswith(("/" + spec.entity, "/" + spec.entity + "/Set"))):
            continue
        for annotation in annotations.findall("e:Annotation", NS):
            term = annotation.get("Term", "")
            if (
                term.endswith("ReadRestrictions")
                and (not spec.parameterized or target.endswith("/Set"))
                and annotation.find(".//e:PropertyValue[@Property='Readable'][@Bool='false']", NS)
                is not None
            ):
                raise UnsupportedOperation({"reason": "read_disabled_by_metadata"})
            if term.endswith("FilterRestrictions"):
                if (
                    annotation.find(".//e:PropertyValue[@Property='Filterable'][@Bool='false']", NS)
                    is not None
                ):
                    raise UnsupportedOperation({"reason": "scope_filter_disabled"})
                blocked = {
                    p.text
                    for p in annotation.findall(
                        ".//e:PropertyValue[@Property='NonFilterableProperties']/e:Collection/e:PropertyPath",
                        NS,
                    )
                }
                if blocked & {"ContractAccount", "BusinessPartner", "CompanyCode", spec.date_field}:
                    raise UnsupportedOperation({"reason": "scope_filter_disabled"})


class ScopedReadAdapters:
    def __init__(self, odata: ODataV4) -> None:
        self.odata = odata
        self.contracts = json.loads(
            files("sap_fica_mcp.sap").joinpath("read_contracts.json").read_text()
        )
        self.ready: set[str] = set()
        self.unavailable: dict[str, str] = {}
        self.registered: set[str] = set()

    async def initialize(self) -> None:
        self.ready.clear()
        self.unavailable.clear()
        self.odata.client.approved_read_paths.clear()

        async def validate_service(service: str, root: str) -> None:
            names = [name for name, spec in SPECS.items() if spec.service == service]
            try:
                xml = await self.odata.client.service_metadata(service)
                for name in names:
                    validate_contract(xml, name, self.contracts[name])
                for name in names:
                    spec = SPECS[name]
                    path = re.escape(root + spec.entity)
                    if spec.parameterized:
                        path += r"\(P_DisplayCurrency='[A-Z]{3}'\)/Set"
                    self.odata.client.approved_read_paths.append(re.compile(path))
                    self.ready.add(name)
            except FICAError as error:
                self.unavailable[service] = type(error).__name__

        await asyncio.gather(
            *(
                validate_service(service, root)
                for service, root in self.odata.client.settings.sap_read_service_roots.items()
            )
        )

    async def read(self, name: str, request: ReadRequest, grant: Grant) -> ScopedRecords:
        if name not in self.ready:
            raise UnsupportedOperation({"reason": "service_not_metadata_validated"})
        spec, contract = SPECS[name], self.contracts[name]
        if request.contract_account != grant.contract_account:
            raise AccountAccessDenied()
        bp = request.business_partner
        if bp is None and len(grant.business_partners) == 1:
            bp = next(iter(grant.business_partners))
        if bp is None:
            raise UnsupportedOperation({"reason": "multiple_business_partners_select_one"})
        if bp not in grant.business_partners:
            raise AccountAccessDenied()
        if spec.scope == "business_partner" and not grant.business_partner_wide_read:
            raise AccountAccessDenied({"reason": "business_partner_wide_read_required"})
        if spec.scope == "account" and not grant.account_wide_read:
            raise AccountAccessDenied({"reason": "account_wide_read_required"})
        if not re.fullmatch(r"[0-9]{1,20}", bp):
            raise AccountAccessDenied()
        predicates = [f"BusinessPartner eq '{bp}'"]
        if spec.scope != "business_partner":
            predicates.append(f"ContractAccount eq '{grant.contract_account}'")
        if spec.scope == "company":
            if not grant.company_codes or any(
                not re.fullmatch(r"[A-Z0-9]{4}", c) for c in grant.company_codes
            ):
                raise AccountAccessDenied()
            predicates.append(
                "("
                + " or ".join(f"CompanyCode eq '{c}'" for c in sorted(grant.company_codes))
                + ")"
            )
        if spec.date_field:
            if (
                request.from_date is None
                or request.to_date is None
                or not 0 <= (request.to_date - request.from_date).days <= 366
            ):
                raise SAPDataValidationError({"reason": "date_range_0_to_366_days_required"})
            predicates.extend(
                [
                    f"{spec.date_field} ge {request.from_date.isoformat()}",
                    f"{spec.date_field} le {request.to_date.isoformat()}",
                ]
            )
        if name == "get_fica_document_items":
            if request.document_number is None:
                raise SAPDataValidationError({"reason": "document_number_required"})
            predicates.append(f"CADocumentNumber eq '{request.document_number}'")
        path = self.odata.client.settings.sap_read_service_roots[spec.service] + spec.entity
        if spec.parameterized:
            if request.display_currency is None:
                raise SAPDataValidationError({"reason": "display_currency_required"})
            path += f"(P_DisplayCurrency='{request.display_currency}')/Set"
        properties = contract["properties"]
        rows = await self.odata.collection(
            path, {"$filter": " and ".join(predicates), "$select": ",".join(properties)}
        )
        normalized, seen = [], set()
        for row in rows:
            if (
                row.get("BusinessPartner") != bp
                or (
                    spec.scope != "business_partner"
                    and row.get("ContractAccount") != grant.contract_account
                )
                or (spec.scope == "company" and row.get("CompanyCode") not in grant.company_codes)
            ):
                raise AccountAccessDenied()
            clean = {
                key: scalar(row.get(key), metadata)
                for key, metadata in properties.items()
                if key in row
            }
            if set(clean) != set(properties):
                raise SAPDataValidationError({"reason": "missing_selected_property"})
            identity = tuple(clean[key] for key in contract["keys"])
            if any(value is None for value in identity) or identity in seen:
                raise SAPDataValidationError({"reason": "duplicate_or_null_key"})
            seen.add(identity)
            if spec.date_field:
                value = clean[spec.date_field]
                if (
                    not isinstance(value, str)
                    or request.from_date is None
                    or request.to_date is None
                    or not request.from_date <= date.fromisoformat(value) <= request.to_date
                ):
                    raise SAPDataValidationError({"reason": "date_selection_mismatch"})
            if (
                name == "get_fica_document_items"
                and clean["CADocumentNumber"] != request.document_number
            ):
                raise SAPDataValidationError({"reason": "document_selection_mismatch"})
            if spec.parameterized and clean["DisplayCurrency"] != request.display_currency:
                raise SAPDataValidationError({"reason": "display_currency_mismatch"})
            normalized.append(clean)
        selected = normalized if name == "list_fica_documents" else normalized[: request.limit]
        return ScopedRecords(
            contract_account=request.contract_account,
            business_partner=bp,
            source_entity=spec.entity,
            calculation_source=f"SAP OData V4 GET: {spec.service}/{spec.entity}; no aggregation",
            scope=spec.scope,
            records=selected,
            total_record_count=len(normalized),
            truncated=len(selected) < len(normalized),
            record_status="records" if normalized else "no_records",
        )


def scalar(value: Any, metadata: dict[str, Any]) -> str | bool | None:
    if value is None:
        if metadata.get("Nullable", "true") == "false":
            raise SAPDataValidationError()
        return None
    kind = metadata["Type"]
    try:
        if kind == "Edm.Decimal":
            if isinstance(value, (bool, float)) or not isinstance(value, (str, int)):
                raise ValueError()
            amount = Decimal(value)
            if not amount.is_finite() or len(str(value)) > 100:
                raise ValueError()
            precision = int(metadata.get("Precision", 38))
            scale = metadata.get("Scale", "0")
            fraction_digits = max(0, -int(amount.as_tuple().exponent))
            if (
                fraction_digits > 100
                or max(len(amount.as_tuple().digits), amount.adjusted() + 1) > precision
            ):
                raise ValueError()
            if scale != "variable" and (
                fraction_digits > int(scale)
                or max(0, amount.adjusted() + 1) > precision - int(scale)
            ):
                raise ValueError()
            return format(amount, "f")
        if kind == "Edm.Boolean":
            if not isinstance(value, bool):
                raise ValueError()
            return value
        if not isinstance(value, str) or len(value) > int(metadata.get("MaxLength", "4096")):
            raise ValueError()
        if kind == "Edm.Date" and date.fromisoformat(value).isoformat() != value:
            raise ValueError()
        if kind == "Edm.Guid":
            return str(UUID(value))
        if kind not in {"Edm.String", "Edm.Date", "Edm.Guid"}:
            raise ValueError()
        return value
    except (ValueError, TypeError, InvalidOperation):
        raise SAPDataValidationError() from None
