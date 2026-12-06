# Live SAP balance tools in MCP Inspector

The live launcher now connects MCP to SAP through the verified HTTPS/mTLS client.
It fetches actual metadata at startup and accepts only the confirmed full 24-parameter
RetrieveAccountBalance signature. No fixture data is used by this launcher.

## Start it on your Mac

Stop the synthetic demo or any other server using port 8000 with Ctrl+C. From the repository:

```sh
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.live \
  --account 20000140 --business-partner 1000586 --company 1000
```

After a normal installation the equivalent is:

```sh
uv run fica-mcp-live --account 20000140 --business-partner 1000586 --company 1000
```

The launcher reads the SAP base URL, client, certificate/key/CA paths and limits from the
existing `.env`. It selects a loopback-only local profile internally; you do not need to
change PROFILE or SAP_LIVE_ENABLED in `.env` for this command. Its metadata GET must
succeed before it creates the token or starts serving MCP. There is no synthetic fallback.
The usual server settings must still be valid for `.env` loading.

Keep the SAP certificate hostname as the configured SAP_BASE_URL. Python uses your approved
OS hostname mapping; curl's --resolve does not apply. No new host/IP mapping is embedded in
code. CA verification, hostname verification, client certificates and redirect restrictions
remain enabled. The launcher never changes SAP roles or identifies the mapped SAP user;
confirm the latter using SAP request/authorization logs.

In another Terminal tab:

```sh
pbcopy < .local/mcp-live.token
```

In Inspector, configure:

- Server ID: `sap-fica-live`
- Transport: Streamable HTTP
- URL: `http://localhost:8000/mcp`
- Header: `Authorization`
- Value: `Bearer ` followed by the newly copied token

The old demo token will not work. Keep Inspector's own proxy authentication enabled.
This token expires in 15 minutes. Restart the live launcher and update Inspector to renew it.
The token is stored mode 600, and removed on exit/startup failure. Keys remain server-side.
The local JWT subject `demo` is a local caller identity, not an assertion about the SAP user.
The CLI parameters explicitly grant this caller only the requested CA/BP/company for this
local process. Other accounts and BPs are denied before any business-data GET. Do not expose
this local token issuer publicly; use the external IdP server for shared deployments.

## Discover and call

These six tools are listed, with descriptions beginning **LIVE SAP**:

1. `get_fica_open_balance`
2. `get_fica_due_balance`
3. `get_fica_balance_breakdown`
4. `get_contract_account`
5. `get_fica_open_items`
6. `get_fica_aging`

For open or due balance, use:

```json
{
  "contract_account": "20000140",
  "business_partner": "1000586",
  "key_date": "2026-11-11",
  "include_statistical": true
}
```

For breakdown, use the same values plus `"limit": 20`.

All live tools require an explicit key_date. `include_statistical` defaults to false;
your earlier direct curl request used true. Its historical six rows summed to USD 226.00
including statistical items (USD 158.27 without them). This is comparison evidence, not
an expected constant or a result returned by the implementation. Fresh SAP values may differ.
Open and due tools sum their respective SAP fields by currency with Decimal precision;
returned calculation_source identifies SAP RetrieveAccountBalance. Empty results are
reported as no_records and an empty balance list. Failed SAP calls return errors, not zero.

Account-master reads now use scoped partner and account collections, with no synthetic fallback.
The earlier provider error still needs a fresh test. Dunning and payments remain blocked by
missing verified service contracts. See [customer and consultant tools](customer-consultant-tools.md).

Check the running server's mode in Chrome using:

```text
http://localhost:8000/health/live
```

It should report `"data_source": "live_sap"`. Initialization and readiness alone do not
validate a business read. Actually call a tool and reconcile its result with SAP/FPL9.

## Test without Inspector

With the live launcher running:

```sh
export MCP_URL=http://localhost:8000/mcp
export MCP_TOKEN_FILE=.local/mcp-live.token
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.runner list-tools
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.runner --allow-calls \
  call-tool get_fica_open_balance \
  --arguments '{"contract_account":"20000140","business_partner":"1000586","key_date":"2026-11-11","include_statistical":true}'
```

If MCP_ACCESS_TOKEN is exported from an older session, unset it so MCP_TOKEN_FILE is used.
The client labels network results network-unverified; inspect the returned calculation_source
and fresh status rather than assuming a successful client connection means a SAP read passed.
For live tools, avoid the built-in smoke cases, which intentionally use synthetic dates and
arguments; call tools explicitly with the inputs above or set LIVE_MCP_ARGUMENTS for opt-in tests.

## Existing shared server

The existing `sap-fica-mcp` entry point also wires LiveBalanceAdapter when SAP_LIVE_ENABLED
is true. Production keeps HTTPS audience/origin requirements and externally verified JWTs,
with a trusted ENTITLEMENT_FILE. It validates live metadata during lifespan startup and
closes the SAP and JWKS clients on shutdown/failure. No tools are exposed when live is disabled
in production. The regular mock profile still exposes all six synthetic tools.

## Verification limits

The new integration tests execute the complete signed-JWT MCP -> service -> live adapter ->
OData HTTP path with **MockTransport SAP responses**. They verify selections, balance tool
schemas/results, non-statistical/statistical totals, output scope, authorization before SAP
reads, timeouts, 403/404 diagnostic identifiers and no fallback. Certificate files are not
needed by these simulated-transport tests. The actual network transport always loads the
configured CA/client material.

A real launch was attempted here and failed with SAPConnectionError before metadata could
be fetched. There is no claim of a fresh successful live MCP response from this environment.
Run the command on the Mac Terminal where your certificate-authenticated curl succeeds.

For multiple CA/BP pairs in a single local consultant session, use `--role FICA_CONSULTANT --all-accounts --company 1000` instead of fixed account/BP flags. See [consultant test mode](customer-consultant-tools.md#consultant-test-mode-across-accounts). BP is optional and resolved from SAP; a balance call needs an explicit BP only when several relationships match.
