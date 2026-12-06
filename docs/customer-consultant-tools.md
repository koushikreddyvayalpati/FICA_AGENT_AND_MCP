# Customer and consultant live tools

The live launcher exposes six read-only tools. SAP requests preserve CA/hostname
verification and client certificates; no fixture fallback exists. The same account,
business-partner and company restrictions apply to customers and consultants.

| Tool | Purpose | Evidence |
|---|---|---|
| get_contract_account | Category plus scoped BP relationship, account name and standard company | Implemented from supplied metadata; mocked transport tests pass; fresh SAP read NOT TESTED |
| get_fica_open_balance | Signed open amounts by currency | User supplied successful live MCP audit; totals still need reconciliation |
| get_fica_due_balance | SAP due amounts by currency | User supplied successful live MCP audit; totals still need reconciliation |
| get_fica_balance_breakdown | Bounded document summary | Mocked transport tests; fresh live tool result NOT TESTED |
| get_fica_open_items | Bounded items with both open and due amounts, identifiers and scope | Mocked transport tests; fresh live result NOT TESTED |
| get_fica_aging | Signed open amounts grouped by net due date and currency | Boundary and mocked MCP tests; fresh live result NOT TESTED |

## Local demonstration

Restart the live server after code changes. Customer mode:

```sh
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.live \
  --account 20000140 --business-partner 1000586 --company 1000 --role CUSTOMER
```

For a consultant demo, replace `CUSTOMER` with `FICA_CONSULTANT`. This is an
administrator/operator-selected local grant, not a caller-supplied role or a production
login. It does not expand account access. Copy `.local/mcp-live.token`, reconnect
Inspector and refresh tools. Tokens expire after 15 minutes.

For `get_contract_account`:

```json
{"contract_account":"20000140","business_partner":"1000586"}
```

For balance, open-items and aging tools:

```json
{"contract_account":"20000140","business_partner":"1000586","key_date":"2026-11-11","include_statistical":false}
```

Open-items and breakdown also accept `limit` (1–100). Open-items reports
`total_item_count` and `truncated`; a limited list must not be summed as the full balance.
Aging uses the complete bounded SAP response and rejects incomplete pagination. It
keeps currencies separate and retains signed credits. Bucket boundaries are: due today
or later, 1–30 days overdue, 31–60, 61–90, and over 90 days. Aging is calculated from net
due dates, not a replacement for SAP's due amount. Statistical items are opt-in.

Master data checks the authorized BP and standard company before fetching account
category. A response outside that scope is rejected. An empty relationship result means
no visible match; it does not prove the account does not exist. The earlier SAP
master-data provider error remains unresolved: this tool propagates failures rather
than generating a record from the balance response. Metadata missing the required
fields causes the operation to fail closed.

## Shared customer/consultant deployment

Use the existing external IdP configuration and administrator-owned ENTITLEMENT_FILE.
Each grant binds authenticated subject, tenant, account, BPs, companies and role.
In shared deployments, consultants need an explicit grant for each account they support;
there is no customer-selectable elevation. The local test mode below is an operator-enabled exception. The current live adapter accepts one
company per grant and requires a BP selector for balances when a grant contains multiple BPs.
Never deploy the loopback demo JWT issuer as shared authentication. Confirm the SAP
certificate-mapped user and its read privileges separately in SAP logs.

The CLI and agent allowlists include the new tools. Agent exposure still requires the
operator's explicit approved-tool list; natural-language or SAP text cannot grant
account access. This change adds no write tools and needs no LLM key for Inspector tests.

## Remaining service dependencies

- Dunning history and dunning items: BLOCKED pending actual published service metadata,
  scoped field mapping including company, and fresh read authorization evidence. Existing
  mock implementations remain mock-only.
- Payment history: BLOCKED pending verified OData V2 service metadata and payment semantics.
  Cleared items do not automatically establish payment history.
- Document retrieval and mutations: not exposed.

Run `scripts/validate_sap_features.py` on the connected Mac to collect actual metadata
for the configured roots. Provide the metadata files (not credentials/private keys) to
complete the remaining service adapters. Do not enable guessed entity names.

## Consultant test mode across accounts

Stop the old launcher and run:

```sh
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.live \
  --role FICA_CONSULTANT --all-accounts --company 1000
```

Do not pass `--account` or `--business-partner` to this launcher mode. Copy the new
`.local/mcp-live.token` and reconnect Inspector. Each tool call must supply `contract_account`. `business_partner` is optional: the
server resolves visible BP relationships for that account within the configured company.
Account details may return multiple BPs; balance tools automatically use a single matching
BP, but request a selection if several match. Account/BP are not remembered between calls.
For example, replace the identifiers below with each actual pair you want to test:

```json
{"contract_account":"20000140","business_partner":"1000586","key_date":"2026-11-11","include_statistical":false}
```

This mode permits arbitrary numeric CA/BP selections within the configured company;
SAP authorization and account relationships still determine whether records are returned.
The returned CA/BP/company must match the request. Empty data does not establish that a
relationship exists. Customer mode cannot enable this flag. A changed subject or tenant,
or invalid identifier is rejected before the SAP business request. Missing BP triggers a
scoped SAP relationship lookup after identity validation and rate limiting. No visible
relationship is reported as `no_visible_account_relationship`, not a fabricated zero balance.
This permission applies only to the operator's ephemeral loopback demo identity. The shared
server's file entitlements and the customer's fixed account scope are unchanged. Use a
separate launch with the desired company to test another company. No SAP roles are modified.

Account-only example: `get_contract_account({"contract_account":"20000140"})`. For an unambiguous balance, use `{"contract_account":"20000140","key_date":"2026-11-11"}`.
