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
uv sync --locked --python 3.13
uv run python examples/mock_client.py
uv run pytest -q
```

The offline example creates an ephemeral RSA key, mock JWKS response, synthetic entitlements and an ASGI HTTP client. It runs the real MCP initialize/list/call exchange without opening a port, contacting SAP or weakening the production verifier. It prints explicitly synthetic business data, never its token or key.

`uv.lock` is included. Use `uv sync --locked` to install the recorded dependency
versions. The Dockerfile currently resolves dependencies separately with pip; it
does not use this lockfile.

## Fresh clone and live chat setup

Install Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/),
then run:

```sh
git clone https://github.com/koushikreddyvayalpati/FICA_AGENT_AND_MCP.git
cd FICA_AGENT_AND_MCP
uv sync --locked --extra agent --extra openai --extra anthropic --extra studio
cp .env.example .env
cp .env.agent.example .env.agent
```

For a credential-free smoke test, run `uv run --locked python examples/mock_client.py`.
The web UI and Studio require a reachable SAP system and a model-provider key;
they do not substitute mock results for live SAP.

1. In `.env`, set `SAP_BASE_URL`, `SAP_CLIENT`, `SAP_CLIENT_CERT_PATH`,
   `SAP_CLIENT_KEY_PATH`, and `SAP_CA_BUNDLE_PATH` to your SAP endpoint and local
   certificate files. Obtain these from your SAP administrator. Store certificates
   in the ignored `certs/` directory or outside this repository. The local live
   launcher enables live mode itself. Keep OAuth placeholders for that launcher;
   the standalone server below requires real OAuth configuration.
2. In `.env.agent`, fill in `OPENAI_API_KEY`, or set `MCP_MODEL_PROVIDER=anthropic`
   and fill in `ANTHROPIC_API_KEY`. Set `MCP_MODEL` if you need a specific model.
   Keep the token-file path; the live launcher creates the short-lived token.
3. Start the MCP server in terminal 1, replacing the example account, business
   partner and company with your authorized values:

   ```sh
   uv run --locked fica-mcp-live --account 20000140 --business-partner 1000586 --company 1000
   ```

4. Start the chat UI in terminal 2:

   ```sh
   uv run --locked --extra agent --extra openai --extra anthropic fica-agent-ui
   ```

   Open **http://127.0.0.1:8080** and ask for a balance with an explicit account and
   key date. Restart the MCP launcher when its 15-minute token expires.

For optional Studio, keep terminal 1 running and use a third terminal:

```sh
uv run --locked --extra agent --extra studio --extra openai --extra anthropic fica-agent-server
```

Open [Studio](https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024)
and select `sap_fica_agent`. See [the Studio guide](docs/langsmith-studio.md).
All local interfaces use the operator's identity; keep them on loopback.

Additional tools require verified SAP services and explicit approvals. Configure
`SAP_READ_SERVICE_ROOTS` in `.env` as a single-line JSON object using
[the service-root example](examples/sap-read-services.json), then add only the
intended discovered tool names to `MCP_APPROVED_TOOLS` in `.env.agent`.
See [metadata read tools](docs/metadata-read-tools.md) and
[business-partner setup](docs/business-partner-tools.md) for service permissions.
Consultant-wide access is an explicit option described in those guides.

For the optional MCP Inspector, install Node.js/npm, then:

```sh
cd tools/inspector
npm ci
npm start
```

Follow [the client guide](docs/mcp-clients.md) for authentication and connection.

## Files kept local

`.env`, `.env.agent`, certificate stores, private keys, token files, local agent
state, execution artifacts, logs, virtual environments and `node_modules` are
Git-ignored. Only blank/example configuration is included. Supply your own
credentials; never paste them into source files, README examples or commits.


## Enterprise staging

For a shared workspace, use the [enterprise staging guide](docs/enterprise-staging.md).
It covers per-user SSO, SAP entitlements, model routing, and testing a burst of
employee requests with synthetic data.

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
