# SAP FI-CA MCP

[New read tools from supplied SAP metadata](docs/metadata-read-tools.md).

[Run the live SAP agent in LangSmith Studio](docs/langsmith-studio.md).

[Open the live FI-CA chat UI](docs/agent-ui.md) for streamed execution steps, adaptive tables, and grounded summaries.

Latest: [agent implementation, actual test results and Mac runbook](docs/agent-validation-2026-11-12.md).

Read-only FI-CA integration using the official MCP Python SDK and Streamable HTTP at `/mcp`. Live mode exposes six scoped tools: account details, open/due balances, breakdown, open items and aging. Balance reads use the confirmed RetrieveAccountBalance signature. User-supplied logs confirm successful open/due live MCP execution; new tools require fresh SAP verification. See [live SAP through Inspector](docs/live-mcp.md).

The mock profile exposes six typed tools with real JWT verification and account authorization: `get_contract_account`, `get_fica_open_balance`, `get_fica_due_balance`, `get_fica_balance_breakdown`, `get_dunning_history`, and `get_dunning_items`. All responses are synthetic. Payment/document tools are absent rather than backed by guessed URLs. The six balance items sum to USD 226.00; their individual amounts are synthetic and do not claim to reproduce the original SAP records.

## Local setup

For MCP Inspector, the reusable CLI, VS Code and a guarded agent example, start with
[the MCP client guide](docs/mcp-clients.md). The loopback demo reuses the existing
server and real JWT verification with synthetic data; it does not enable live tools.
Full discovered schemas are in [the schema report](docs/mcp-tool-schemas.json).

Requires Python 3.12+ and uv. The tested interpreter was Python 3.13.5. On a machine with package-index access:

```sh
uv sync --python 3.13
uv run python examples/mock_client.py
uv run pytest -q
```

The offline example creates an ephemeral RSA key, mock JWKS response, synthetic entitlements and an ASGI HTTP client. It runs the real MCP initialize/list/call exchange without opening a port, contacting SAP or weakening the production verifier. It prints explicitly synthetic business data, never its token or key.

Dependency resolution could not complete in the build environment because PyPI DNS was unavailable and the cache lacked required distributions. **No `uv.lock` is supplied or claimed.** Run `uv lock`, review/audit the result, commit the lock, and change Docker dependency installation to frozen resolution before release. The cache-only verification helper in `scripts/` is specific to the implementation environment, not an installation mechanism.

## Network server

```sh
cp .env.example .env
# Set real OAUTH_ISSUER, OAUTH_AUDIENCE, OAUTH_JWKS_URL and ENTITLEMENT_FILE.
uv run sap-fica-mcp
```

Binds `127.0.0.1:8000`. `/mcp` requires a signed RS256 access token with audience matching the configured resource URL, issuer, `sub`, `tenant_id`, `iat`, `nbf`, `exp`, and `scope` containing `fica.read`. Token lifetime must be at most 15 minutes. No client-supplied role authorizes anything. Configure an external OAuth provider; this project does not implement an authorization server.

```sh
MCP_URL=https://fica.example/mcp uv run python examples/client.py
# Set MCP_ACCESS_TOKEN securely in the environment first; do not put it in shell history.
```

`PROFILE=production` requires an HTTPS audience. `SAP_LIVE_ENABLED=true` plus configured mTLS material selects the live balance adapter; startup rejects incompatible SAP metadata. The six live tools enforce caller entitlements; dunning and payment history remain blocked pending verified service contracts. The `fica-mcp-live` loopback launcher supplies a temporary caller token and an explicit single-account grant for local integration testing.

## Checks

```sh
uv run pytest -q --cov=sap_fica_mcp --cov-report=term-missing
uv run ruff check src tests examples scripts
uv run ruff format --check src tests examples scripts
uv run mypy src
uv run bandit -r src
uv run pip-audit
```

See [verification evidence](docs/verification.md), [API validation matrix](docs/sap_api_catalog.md), [architecture](docs/architecture.md), [authorization](docs/authorization_matrix.md), [deployment](docs/deployment.md), [operations](docs/operations.md), [testing](docs/testing.md), and [threat model](docs/threat_model.md).

Customer/consultant extensions and capability status: [live tool guide](docs/customer-consultant-tools.md).

Business Partner master-data tools: see [setup and examples](docs/business-partner-tools.md).
# FICA_AGENT_AND_MCP
