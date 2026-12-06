# Supplied SAP metadata: reviewed MCP read tools

Implemented from the six XML files in `xmlmetadat/` and the published metadata paths supplied
on 2026-11-13. Metadata evidence is not successful live business-read evidence.

| Tool | Exact entity/read path after service root | Scope / required inputs |
|---|---|---|
| `get_fica_payment_history` | `BusPartPaymentItem(P_DisplayCurrency='USD')/Set` | CA/BP/company; display currency; creation-date range |
| `get_fica_invoice_items` | `BusPartInvoiceItem(P_DisplayCurrency='USD')/Set` | CA/BP/company; display currency; creation-date range |
| `list_fica_documents` | `BPItem` with scoped filters | CA/BP/company; inclusive posting-date range, open and cleared items |
| `get_fica_document_items` | `BPItem` with scoped filters | CA/BP/company; document number |
| `get_dunning_history` | `CADunningItem` | CA/BP/company; run-date range; item-level history |
| `get_fica_creditworthiness` | `CreditWorthiness` | BP-wide; explicit BP and separate trusted permission |
| `get_fica_security_deposits` | `CASecurityDeposit` | Account-wide; creation-date range and separate trusted permission |

USD in the path illustrates the syntax; the tool requires the requested display currency.
No FX conversion or aggregation is performed by these adapters. Monetary fields remain exact
Decimal-derived strings, and transaction/display/payment/refund currencies stay separate.

All tools still require a Contract Account authorization context, inferred from chat. BP is
resolved only when the authorized account has a single matching partner; ambiguity is denied
until clarified. A BP-only request does not silently grant access across its accounts.

## What was deliberately not exposed

- Payment `PayByPaymentCard`, release/payment-provider/bank actions, and `WithdrawPayment`.
- Deposit Create, Change, Clear, Reverse, release/reset-release actions.
- Invoice/payment header totals: their header entities lack the item-level CA/BP/company scope.
- Document-wide headers, GL items, and locks: a document can contain multiple accounts; this
  version reads only authorized BP items for a document or posting-date range.
- Dunning header balances/charges: a standard company code is not proof that the whole notice
  is company-restricted. Dunning history returns scoped item records and reversal flags;
  it does not mislabel their sum as a notice total. The metadata confirms `_DunItem`, but
  this implementation reads `CADunningItem` directly with mandatory ownership filters.
- Names/addresses, payment instruments, correspondence streams and arbitrary SAP messages.
- Dispute Case: its root was supplied, but no XML exists locally. A metadata GET was attempted
  and failed with SAPConnectionError. No entity/key/navigation names were guessed.
- `API_BUSINESS_PARTNER` and `CABUSINESSTRANSACTION`: no XML or verified roots supplied.

## Start and discover

The local `.env` now has SAP_READ_SERVICE_ROOTS for the six confirmed service roots.
The host remains the existing verified SAP_BASE_URL; no host mappings, credentials or TLS
exceptions were added. `.env.agent` now approves the six reviewed read tool names.
[Example root configuration](../examples/sap-read-services.json) contains paths only.

Restart the live server:

```sh
uv run fica-mcp-live --role FICA_CONSULTANT --all-accounts --company 1000
```

Startup validates the existing balance contract first, then fetches optional service metadata
with concurrency bounded by SAP_CONCURRENCY. Each optional tool is registered only after its
namespace, entity binding, keys, selected property types/facets, parameter navigation and
relevant read/filter restrictions match the reviewed contract. A failed optional service is
reported by safe classification and not registered; existing balance service stays usable.

Restart the agent to reload its approvals:

```sh
uv run --extra agent --extra studio --extra openai --extra anthropic fica-agent-server
```

In Studio Chat, ask:

- “List the available FI-CA tools.”
- “Show payment history for CA 20000140, BP 1000586, in USD from 2026-01-01 to 2026-11-13.”
- “Show invoice items for CA 20000140, BP 1000586, in USD from 2026-01-01 to 2026-11-13.”
- “Show document 1000006 items for CA 20000140 and BP 1000586.”
- “Show dunning history for CA 20000140 and BP 1000586 from 2026-01-01 to 2026-11-13.”

Date ranges are required where shown and limited to 366 days. Display currency is required
for invoices/payments; it is a metadata key parameter, not a guessed filter.

## Broader read permissions

Company-limited access does not automatically permit the two broader services:

- Creditworthiness has only a BP key and no company/account field. Its grant needs
  `business_partner_wide_read: true`.
- Deposits have CA/BP but no company field. Their grant needs `account_wide_read: true`.

Both default to false. For shared deployment, only a trusted administrator-managed entitlement
snapshot grants these flags. JWT claims and chat text never grant them.

The local consultant launcher supports explicit `--allow-bp-wide-reads` and
`--allow-account-wide-reads` switches, only in FICA_CONSULTANT mode. Use these only when your
approved scope really includes BP-wide or account-wide records. They were **not enabled**
in your default launcher command or silently added to your grants. Combining these switches
with `--all-accounts` grants broad local test reads; the dev launcher is not a multi-user service.

## Completeness, precision and audit

GET paths are an exact reviewed allowlist. Tool callers cannot submit roots, entity names,
OData filters, `$expand`, arbitrary navigation or actions. Scope filters are constructed from
trusted grants, then every returned row is checked against CA/BP/company. Document, date and
display-currency selections are checked again after retrieval.

All pages are read with the existing byte/page/item limits and same-scope nextLink checks.
Duplicate keys and inconsistent counts fail. `limit` bounds returned records (1–100); a
successful bounded list reports `total_record_count` and `truncated`. It never claims an
incomplete financial total. Empty results remain `no_records`, not a zero balance or an
authorization denial. SDK errors retain existing safe classifications and identifiers.

Variable-scale decimals are supported per the supplied CSDL; amounts are not converted to
binary floats. The existing USD 226.00 balance regression and balance adapter are unchanged.
Source: [OData CSDL](https://docs.oasis-open.org/odata/odata-csdl-xml/v4.01/odata-csdl-xml-v4.01.html).

## Evidence and regeneration

```sh
uv run python scripts/inventory_metadata.py
uv run pytest -q tests/integration/test_scoped_reads.py
uv run pytest -q
```

The inventory script is offline. It compiles only reviewed selections and emits:

- [Full supplied metadata inventory](supplied-metadata-inventory.json), including all entity keys,
  properties, navigation and excluded actions, with SHA-256 provenance.
- [MCP input/output schemas](extended-mcp-tool-schemas.json), generated by the official SDK.
- Packaged `sap/read_contracts.json`, used for runtime metadata validation.

Current verification: six XML contracts validated offline; 22 extension tests pass using
simulated SAP transport, including signed MCP tool discovery/execution, authorization,
metadata drift, exact parameter paths, precision, pagination and write rejection. Full safe suite: **203 passed, 1 live test skipped**. Changed-file lint checks passed. No new
live business response has been observed in this session. See [test results](mcp-test-results.md).

## Account document listing

`list_fica_documents(contract_account, from_date, to_date, business_partner=None)`
uses the existing configured `documents` V4 service and reviewed `BPItem` metadata.
No document number or display currency is required. Posting dates are inclusive,
with a maximum span of 366 days. Missing dates require clarification.

Example: “Show all documents for CA 20000140 from 2026-01-01 to 2026-11-11,
including open and cleared items.”

SAP next links are followed automatically. Unlike limited lookup tools, this list
returns every authorized item in the selected range, without a 20/100-row display
slice. Existing `MAX_PAGES` (default 20) and `MAX_ITEMS` (default 10000) retrieval
bounds still apply: exceeding them fails with `IncompleteResultError`, never a
successful partial list. Narrow the range if necessary. It does not cover all
historical dates, unauthorized partners/companies, document headers, GL items or PDFs.
Clearing status is the value returned by SAP now, not a reconstructed historical state.
The UI labels open/cleared values and explains the number of items and distinct documents.

Restart the MCP server and agent/UI after installing this change. Include
`list_fica_documents` in `MCP_APPROVED_TOOLS` for any separately deployed agent.
Existing `get_fica_document_items` requests retain their required document number
and existing limit behavior.
