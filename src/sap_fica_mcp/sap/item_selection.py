"""Allowlisted SAP field projection with mandatory scope and identity evidence."""

from typing import Any

from pydantic import ValidationError

from sap_fica_mcp.domain.errors import AccountAccessDenied, SAPDataValidationError
from sap_fica_mcp.domain.models import BalanceRequest, ItemField, SelectedItem
from sap_fica_mcp.security.authorization import Grant

FIELDS: dict[str, str] = {
    "contract_account": "ContractAccount",
    "business_partner": "BusinessPartner",
    "company_code": "CompanyCode",
    "document": "CADocumentNumber",
    "bp_item": "CABPItemNumber",
    "sub_item": "CASubItemNumber",
    "repetition_item": "CARepetitionItemNumber",
    "open_amount": "OpenAmountInTransCrcy",
    "due_amount": "DueAmountInTransCrcy",
    "currency": "TransactionCurrency",
    "due_date": "CANetDueDate",
    "statistical": "CAStatisticalItemCode",
    "clearing_status": "CAClearingStatus",
}
REQUIRED = (
    "contract_account",
    "business_partner",
    "company_code",
    "document",
    "bp_item",
    "sub_item",
    "repetition_item",
    "statistical",
    "clearing_status",
)


def selected_fields(fields: list[ItemField]) -> list[ItemField]:
    result = list(dict.fromkeys(fields))
    if any(f.endswith("_amount") for f in result) and "currency" not in result:
        result.append("currency")
    return result


def sap_select(fields: list[ItemField]) -> str:
    return ",".join(FIELDS[f] for f in dict.fromkeys([*REQUIRED, *selected_fields(fields)]))


def validate_selected(
    rows: list[dict[str, Any]], request: BalanceRequest, grant: Grant, fields: list[ItemField]
) -> list[SelectedItem]:
    wanted = selected_fields(fields)
    required = list(dict.fromkeys([*REQUIRED, *wanted]))
    bp = request.business_partner or next(iter(grant.business_partners))
    company = next(iter(grant.company_codes))
    seen = set()
    result = []
    for row in rows:
        if (row.get("ContractAccount"), row.get("BusinessPartner"), row.get("CompanyCode")) != (
            request.contract_account,
            bp,
            company,
        ):
            raise AccountAccessDenied({"reason": "sap_response_scope_mismatch"})
        try:
            values = {field: row[FIELDS[field]] for field in required}
            if (
                not isinstance(values["statistical"], str)
                or any(
                    isinstance(values.get(field), (float, bool))
                    for field in ("open_amount", "due_amount")
                )
                or any(value is None for value in values.values())
            ):
                raise SAPDataValidationError()
            values["statistical"] = values["statistical"] != ""
            validated = SelectedItem.model_validate(values)
        except (KeyError, ValidationError):
            raise SAPDataValidationError() from None
        identity = tuple(values[k] for k in REQUIRED[:7])
        if identity in seen:
            raise SAPDataValidationError()
        seen.add(identity)
        if validated.clearing_status == "9" or (
            validated.statistical and not request.include_statistical
        ):
            continue
        result.append(SelectedItem.model_validate({k: getattr(validated, k) for k in wanted}))
    return result
