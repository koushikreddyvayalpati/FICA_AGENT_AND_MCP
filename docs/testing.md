# Testing

All tests are offline and use synthetic records or httpx.MockTransport. The test suite uses pytest with small asyncio.run wrappers so it can run even in the constrained cache environment without pytest-asyncio. The development dependency group also includes pytest-asyncio for future native async fixtures.

Run `uv run pytest -q`; coverage: `uv run pytest --cov=sap_fica_mcp --cov-report=term-missing`. No coverage percentage is claimed until that command runs successfully. Tests include signed Decimal balances, credits, zero versus empty, currencies, statistics, cleared/partial-cleared records, due/open distinction, dates, duplicate identities, missing fields, authentication claims/signature, JWKS caching, tenant/account isolation, role distrust, input injection, HTTP errors, redirects, SSRF paths, continuation scope/limits, outages, circuit behavior, body/rate limits and the actual MCP Streamable HTTP client exchange.

`tests/fixtures/balance.json` and the packaged copy are synthetic six-row USD 226 fixtures. `dunning.synthetic.xml` exercises the offline inspector only; it is not an export from SAP. Dunning GET construction is tested with synthetic field values; correctness in SAP is unverified.

`examples/mock_client.py` is the equivalent-client workflow for local inspection: it initializes an official ClientSession, lists schemas and invokes the balance tool over ASGI Streamable HTTP with a signed ephemeral JWT. For a networked MCP Inspector, point it at the configured HTTPS `/mcp` and authenticate through the external IdP. Do not add an auth bypass for Inspector.

## Live validation protocol (requires explicit authorization)

1. Obtain sanitized real XML and published service URLs offline. Record hashes/version and validate scopes/parameter types.
2. Implement reviewed endpoint builders; do not simply flip the mock profile into live mode.
3. Have SAP/security administrators approve least-privilege identity, user entitlements and exact GET test cases.
4. Enable live mode only in that approved environment. Reconcile current open/due amounts with FPL9; USD 226 is a historical fixture, not a permanent live assertion.
5. Include negative tenant/CA/company and document-scope tests, pagination, zero/credit/multi-currency and reconstruction-date cases.
6. Record evidence before registering each tool in production. Never enable financial writes as a test convenience.
