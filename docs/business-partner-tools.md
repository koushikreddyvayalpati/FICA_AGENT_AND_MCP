# Business Partner read tools

`get_business_partner` accepts a BP ID alone:

```json
{"business_partner":"1000586"}
```

Alternatively supply `{"contract_account":"20000140"}` to find that account's
authorized partners. CA-only calls can return multiple partners. Supplying both
requires the BP to belong to the account grant. At least one selector is required.

`list_business_partners` needs no CA. Use `top` (default 10, range 1–100):

```json
{"top":10}
```

Optionally filter by an inclusive **creation date** range:

```json
{"top":10,"created_from":"2026-11-01","created_to":"2026-11-16"}
```

Both dates are required together. The OData V2 query uses `CreationDate ge
 datetime'<start>T00:00:00'` and `CreationDate lt datetime'<day-after-end>T00:00:00'`.
Returned creation dates are validated against this range. This is not a posting-date
or last-change-date filter.

Enable `SAP_BUSINESS_PARTNER_ENABLED=true`, restart the server, reconnect Inspector
with the fresh token and refresh tools. Startup validates live `$metadata` over the
existing mTLS transport. Invalid metadata disables these tools.

BP-only reads and lists use the authenticated identity's trusted grants without
requiring an account argument. Existing `business_partner_wide_read` grants restrict
results to their explicit BP IDs. To list across the SAP client, a consultant/admin
needs `business_partner_directory_read: true` in administrator-owned entitlements.
Directory access is not company-filtered: A_BusinessPartner has no company field.

Local consultant directory launcher (stop the existing server first):

```sh
./scripts/start-consultant.sh
```

This includes both BP permission flags. Reconnect with the newly generated
`.local/mcp-live.token`. Pass `--company <code>` to override the default 1000.

Equivalent command:

```sh
.venv/bin/python -m sap_fica_mcp.clients.live \
  --role FICA_CONSULTANT --all-accounts --company 1000 \
  --allow-bp-wide-reads --allow-bp-directory-reads
```

The company continues to restrict FI-CA account tools. The explicit directory flag
allows BP lookup/listing across the SAP client, subject to SAP authorization. Customer
mode cannot enable this flag. Other subjects/tenants cannot use the local demo grant.

Results include selected names, category, grouping, customer/supplier IDs and status,
plus `CreationDate` when a date filter is used. `returned_record_count` is the returned
page size, not a total SAP count. `truncated` indicates a continuation or a potentially
partial full page. Provider continuation URLs are not followed or exposed.

The supplied XML has invalid quoting in an `Initials` description. It remains unchanged;
the offline fixture uses an excerpt with that description escaped. Live metadata is
never repaired automatically. Tests use mocked SAP responses; live reads are unverified.

For the chat UI, `.env.agent` must approve `get_business_partner` and
`list_business_partners`. Restart the agent UI after code or approval changes:
`.venv/bin/python -m sap_fica_mcp.clients.ui`. A request such as
`Get BP 1000586 info` routes directly to BP lookup without asking for a CA.
