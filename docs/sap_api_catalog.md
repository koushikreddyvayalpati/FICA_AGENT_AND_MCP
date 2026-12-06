# API validation matrix — updated 2026-11-13

| Capability | Implemented MCP read surface | Evidence / live status |
|---|---|---|
| API_CONTRACTACCOUNT | Account details, open/due balances, breakdown, open items, aging | Existing validated binding; unchanged |
| API_CABUSPARTPAYMENT | `get_fica_payment_history` | Actual supplied XML; parameterized item reads; startup metadata gate |
| API_CABUSPARTINVOICE | `get_fica_invoice_items` | Actual supplied XML; parameterized item reads; startup metadata gate |
| CADOCUMENTMANAGE | `get_fica_document_items` | Actual supplied XML; scoped BPItem reads; startup metadata gate |
| CADunning | `get_dunning_history` | Actual supplied XML; live scoped CADunningItem history; startup metadata gate |
| Creditworthiness | `get_fica_creditworthiness` | Actual supplied XML; extra BP-wide read permission required |
| CASecurityDeposit | `get_fica_security_deposits` | Actual supplied XML; extra account-wide read permission required |
| CADisputeCase | None | Root supplied; XML missing; metadata GET failed with SAPConnectionError |
| API_BUSINESS_PARTNER | None | Missing XML/root |
| CABUSINESSTRANSACTION | None | Missing XML/root |

New tools are not registered until their runtime metadata validates. The supplied payment
root is api_cabuspartpayment even though a backend identifier API_CABUSPARTPAYMENT_2 was
previously observed; roots are configured from the user's published URLs, not inferred from
backend names. No new successful live business response is claimed by this implementation.

[Implementation, permissions, startup and chat examples](metadata-read-tools.md).
[Offline metadata inventory](supplied-metadata-inventory.json).
[Additional MCP schemas](extended-mcp-tool-schemas.json).

The historical verified CA 20000140 / BP 1000586 / company 1000 case totals USD 226.00 under
the supplied prior selection. The synthetic regression retains this count/total, but its
individual item values and dates are synthetic. Fresh SAP values must be retrieved, never
replaced with that constant. Signed Decimal sums by currency, selection and completeness
checks remain in the existing balance adapter.

Payment/deposit write actions and unrestricted document/header reads are not exposed.
