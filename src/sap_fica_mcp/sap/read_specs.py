"""Reviewed read surfaces, never a generic OData query or action registry."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ReadSpec:
    service: str
    entity: str
    fields: tuple[str, ...]
    description: str
    parameterized: bool = False
    date_field: str | None = None
    scope: str = "company"


SCOPE = ("ContractAccount", "BusinessPartner", "CompanyCode")
SPECS = {
    "get_fica_payment_history": ReadSpec(
        "payments",
        "BusPartPaymentItem",
        SCOPE
        + (
            "CADocumentContainerUUID",
            "CADocumentContainerSqncNumber",
            "CAPaymentDocument",
            "CreationDate",
            "CAClearingReason",
            "CADocumentContainerInvoiceUUID",
            "CADocContainerInvoiceSqncNmbr",
            "DisplayCurrency",
            "AmountInDisplayCurrency",
        ),
        "Payment history: scoped payment item records, not a payment-header total. "
        "Requires display_currency and a creation-date range. Never performs payment actions.",
        True,
        "CreationDate",
    ),
    "get_fica_invoice_items": ReadSpec(
        "invoices",
        "BusPartInvoiceItem",
        SCOPE
        + (
            "CADocumentContainerUUID",
            "CADocumentContainerSqncNumber",
            "CADocument",
            "CreationDate",
            "CAPostingDate",
            "CANetDueDate",
            "TransactionCurrency",
            "CAAmountInTransactionCurrency",
            "CAOpenAmountInTransactionCrcy",
            "DisplayCurrency",
            "AmountInDisplayCurrency",
            "OpenAmountInDisplayCrcy",
        ),
        "Invoice items scoped to account, partner and company. Requires display_currency "
        "and a creation-date range; preserves transaction and display amounts separately.",
        True,
        "CreationDate",
    ),
    "get_fica_document_items": ReadSpec(
        "documents",
        "BPItem",
        SCOPE
        + (
            "CADocumentNumber",
            "CABPItemNumber",
            "CASubItemNumber",
            "CARepetitionItemNumber",
            "CAMainTransaction",
            "CASubTransaction",
            "CAPostingDate",
            "DocumentDate",
            "CANetDueDate",
            "TransactionCurrency",
            "CAAmountInTransactionCurrency",
            "CAClearingStatus",
            "CAClearingDocumentNumber",
        ),
        "Read authorized BP items for a specific document_number and Contract Account. "
        "Does not expose document-wide headers, other-account items, GL items or business locks.",
    ),
    "get_dunning_history": ReadSpec(
        "dunning",
        "CADunningItem",
        SCOPE
        + (
            "CAMassRunDate",
            "CAMassRunID",
            "CADunningCounter",
            "CADocumentNumber",
            "CABPItemNumber",
            "CASubItemNumber",
            "CARepetitionItemNumber",
            "CADunningLevel",
            "CADunningAmount",
            "CADunningInterestAmount",
            "TransactionCurrency",
            "CANetDueDate",
            "CAIssueDate",
            "CADunningNoticeIsReversed",
        ),
        "Item-level dunning run history scoped to account, partner and company over a run-date "
        "range. Includes reversed flags. Not notice-wide balances or totals; no header amounts.",
        date_field="CAMassRunDate",
    ),
    "get_fica_creditworthiness": ReadSpec(
        "creditworthiness",
        "CreditWorthiness",
        (
            "BusinessPartner",
            "CACreditWorthiness",
            "CAManualCreditWorthinessValue",
            "CACreditWorthinessFactorInPct",
            "CAManualCreditWorthinessDate",
            "CAFrozenCreditWorthinessValue",
            "CAFrozenCreditWorthinessDate",
            "CAUnfrozenCreditWorthinessDate",
            "CAExternalCreditWorthinessVal",
            "CAExternalCreditWorthinessDate",
            "CACreditWorthinessIsFrozen",
        ),
        "Read BP-wide SAP creditworthiness values verbatim; no generated credit assessment. "
        "Requires an explicit trusted business_partner_wide_read grant in addition to account access.",
        scope="business_partner",
    ),
    "get_fica_security_deposits": ReadSpec(
        "deposits",
        "CASecurityDeposit",
        (
            "CASecurityDeposit",
            "ContractAccount",
            "BusinessPartner",
            "CreationDate",
            "CASecurityDepositStartDate",
            "CASecurityDepositReturnDate",
            "CASecurityDepositIsReversed",
            "CASecurityDepositIsReleased",
            "TransactionCurrency",
            "PaymentCurrency",
            "RefundCurrency",
            "CASecurityDepositRequestAmount",
            "CAPaymentAmountInPaytCurrency",
            "CAReleasedAmtInPaymentCurrency",
            "AmountInRefundCurrency",
            "CAReversedAmtInTransCurrency",
        ),
        "Read account-wide security deposits within a creation-date range. Metadata has no company "
        "field; requires explicit trusted account_wide_read permission. No release/create/clear actions.",
        date_field="CreationDate",
        scope="account",
    ),
}
# Same reviewed BPItem surface, with an account-level posting-date selection.
SPECS["list_fica_documents"] = replace(
    SPECS["get_fica_document_items"],
    date_field="CAPostingDate",
    description=(
        "List all authorized document BP items for a Contract Account within an inclusive "
        "posting-date range (maximum 366 days), including open and cleared items. "
        "No document number required. Follows SAP pagination; fails if retrieval bounds "
        "prevent completeness. Rows are items, not unique documents or PDFs. "
        "Clearing status is returned as currently recorded, not reconstructed as of a past date."
    ),
)
FILES = {
    "payments": "api_cabuspartpayment.xml",
    "invoices": "api_cabuspartinvoice.xml",
    "documents": "api_cadocumentmanage.xml",
    "dunning": "api_cadunning.xml",
    "creditworthiness": "api_cacreditworthiness.xml",
    "deposits": "api_casecuritydeposit.xml",
}
