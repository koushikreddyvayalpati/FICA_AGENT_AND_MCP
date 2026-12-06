"""Normalize only approved RetrieveAccountBalance fields, never arbitrary records."""

from typing import Any
from pydantic import ValidationError
from sap_fica_mcp.domain.models import Item
from sap_fica_mcp.domain.errors import SAPDataValidationError


def balance_item(row: dict[str, Any], *, company_code: str) -> Item:
    """Company code must come from a validated single-company SAP selection.

    The provided result-field inventory does not confirm CompanyCode in the
    function response. A future adapter must scope the request by an authorized
    company and pass that scope here; never infer it from a customer argument.
    """
    try:
        if not isinstance(row["CAStatisticalItemCode"], str):
            raise SAPDataValidationError()
        if any(
            isinstance(row[name], (float, bool))
            for name in ("OpenAmountInTransCrcy", "DueAmountInTransCrcy")
        ):
            raise SAPDataValidationError()
        return Item.model_validate(
            {
                "contract_account": row["ContractAccount"],
                "business_partner": row["BusinessPartner"],
                "company_code": company_code,
                "document": row["CADocumentNumber"],
                "bp_item": row["CABPItemNumber"],
                "sub_item": row["CASubItemNumber"],
                "repetition_item": row["CARepetitionItemNumber"],
                "open_amount": row["OpenAmountInTransCrcy"],
                "due_amount": row["DueAmountInTransCrcy"],
                "currency": row["TransactionCurrency"],
                "due_date": row["CANetDueDate"],
                "statistical": row["CAStatisticalItemCode"] != "",
                "clearing_status": row["CAClearingStatus"],
            }
        )
    except (KeyError, ValidationError):
        raise SAPDataValidationError() from None
