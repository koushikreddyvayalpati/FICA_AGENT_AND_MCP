# SAP FI-CA MCP clients and evaluation workflow

See [2026-11-12 validation and updated Mac commands](agent-validation-2026-11-12.md) for current results; runtime claims below are historical.

## What is running

The existing application is retained. `main.py` assembles authentication, entitlements
and the adapter; `mcp/server.py` registers tools; `domain/` handles authorization-aware
aggregation; `sap/` handles OData; `security/` contains JWT verification and access policy.
New `clients/` code consumes that server using the official MCP Python SDK.

The checked runtime has MCP 1.27.0, HTTPX 0.28.1, Pydantic 2.13.3 and Uvicorn 0.46.0.
Initialization negotiated protocol **2025-11-25**. The transport is stateless Streamable
HTTP, endpoint `/mcp`, loopback port 8000. Tools, resources and prompts capabilities
are advertised; resources, templates and prompts enumerate to empty lists.

Mock mode exposes six tools. Live-enabled mode now exposes three balance tools after
validating SAP metadata. See [the live MCP guide](live-mcp.md) for the live launcher. A successful curl SAP request is not
an end-to-end MCP business operation. This work does not change that boundary.

## Install and run on your Mac

From the repository root, with Python 3.12+ and uv:

```sh
uv sync --extra client
uv run fica-mcp-demo
```

The demo reuses `create_server`, `Service`, `JWTVerifier` and the existing mock adapters.
It binds **127.0.0.1 only**, makes no SAP/IdP calls, generates an in-memory RSA key and
writes a 15-minute signed access token to `.local/mcp-demo.token` (mode 600). Its only
entitlement is synthetic CA 20000140 / BP 1000586 / company 1000. Restart the demo to
renew the token; update clients afterward. The token file is deleted on normal exit.
The demo ignores server .env and exported server settings. No private signing key is
persisted. Never deploy this demo as a production authentication provider.

In the constrained cached environment, use these equivalents:

```sh
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.demo
.venv/bin/python scripts/cached_python.py -m sap_fica_mcp.clients.runner --mock smoke-test
```

The cache helper is specific to this machine. It is not an installer or dependency lock.
The repository still has no uv.lock: resolve, review and lock dependencies before release.

For the existing external-IdP application instead of the demo:

```sh
uv run sap-fica-mcp
```

Configure its existing `.env`: OAuth issuer/audience/JWKS URL and entitlement file.
Tokens need RS256, matching issuer/audience, subject, tenant_id, iat/nbf/exp, `fica.read`,
and lifetime <=15 minutes. The SAP certificate authenticates the backend technical
identity; it does not grant an MCP caller access to an account. Live balance tools require SAP_LIVE_ENABLED, valid metadata and caller entitlements;
initialization alone is not a business-read validation.

## Official MCP Inspector

Pinned reference package: `@modelcontextprotocol/inspector` 2.15.0, based on the official
repository manifest inspected during this work. Installation/runtime could not be verified
here because npm DNS is blocked; a package lock cannot be claimed yet.

In a second terminal:

```sh
npm --prefix tools/inspector install
npm --prefix tools/inspector start
```

Or launch the same reference version directly:

```sh
npx --yes @modelcontextprotocol/inspector@2.15.0
```

Use the local Inspector UI URL printed by its launcher. Keep its own proxy authentication
enabled and local. Select **Streamable HTTP**, URL `http://localhost:8000/mcp`, and configure
an Authorization header containing `Bearer ` followed by the short-lived MCP token.
On macOS, copy the demo token without echoing it or putting it in shell history:

```sh
pbcopy < .local/mcp-demo.token
```

Only the MCP access token goes into Inspector. Never provide SAP certificates, private
keys, SAP passwords or the server .env. Clear the clipboard afterward. Prefer the
Inspector's local proxy connection; the demo allows the standard localhost/127.0.0.1
Inspector origin on port 6274. A different Inspector port needs an explicit demo-only
origin update, not wildcard CORS or disabled host validation.

Connect, inspect the initialization result, then:

1. List tools and inspect required inputs, descriptions, output schemas and read-only hints.
2. Call `get_contract_account` with `{"contract_account":"20000140"}`.
3. Call `get_fica_open_balance` with the same input: the demo returns synthetic USD 226.00.
4. Call `get_fica_due_balance` with account and `key_date: "2026-01-31"`.
5. List resources, templates and prompts: all currently empty.
6. Try CA `999`: access must be denied, not represented as an empty result.
7. Disconnect; restart the demo and refresh the token after expiry.

Inspector is an official external client, not a custom frontend in this repository.
Sources: [Inspector](https://github.com/modelcontextprotocol/inspector),
[reference manifest](https://raw.githubusercontent.com/modelcontextprotocol/inspector/main/package.json).

## CLI commands

For offline testing, `--mock` creates an isolated ASGI server with real JWT verification.
It opens no listening socket and does not use SAP. All flags precede the subcommand.

```sh
uv run fica-mcp-client --mock show-capabilities
uv run fica-mcp-client --mock list-tools
uv run fica-mcp-client --mock describe-tool get_fica_open_balance
uv run fica-mcp-client --mock list-resources
uv run fica-mcp-client --mock call-tool get_fica_open_balance --arguments '{"contract_account":"20000140"}'
uv run fica-mcp-client --mock --output artifacts/mcp-smoke.json smoke-test
uv run fica-mcp-client --mock --output artifacts/mcp-evaluation.json run-evaluation-suite
```

`show-capabilities` includes schemas, resources, templates, prompts and negotiated protocol.
The evaluation suite adds invalid input, unauthorized account, write-tool rejection,
empty results and concurrent precision checks. Expected denials pass the evaluation check,
even though the underlying tool-call event records a failure. Timeout, error translation,
JWT negatives, output validation and cleanup are covered by pytest.

Connect to the running loopback demo:

```sh
export MCP_URL=http://localhost:8000/mcp
export MCP_TOKEN_FILE=.local/mcp-demo.token
uv run fica-mcp-client list-tools
uv run fica-mcp-client --allow-calls call-tool get_contract_account --arguments '{"contract_account":"20000140"}'
```

Network calls require `--allow-calls`; discovery does not. Network results are marked
`network-unverified`, never automatically `live SAP validated`. Smoke cases use the known
mock account/date; for live endpoints choose a specific tool and approved arguments instead.
Only the six reviewed tool names with explicit read-only and non-destructive annotations
may execute through this runner; unrecognized tools can be inspected but not called.

JSON stdout contains requested results. `--output` writes mode-600 reports. `--debug`
prints only mode/exit status to stderr. Input arguments in execution events are redacted;
raw successful output is present only in the requested result/report. Protect those reports
as business data. No raw exception text, tokens, HTTP headers or keys are logged.
Exit codes: **0** completed, **1** failed call/check, **2** configuration/connection/JSON
problem, **3** blocked or not tested. Server SAP codes/transaction IDs are preserved when
available; the client's request ID is distinct from the server correlation ID. A null
server ID means the server did not return it; do not invent a relationship.

Client configuration is separate from the strict server `.env`. Export variables in the
shell; see `examples/mcp-client.env.example`. `MCP_ACCESS_TOKEN` takes precedence over
`MCP_TOKEN_FILE`. `MCP_CA_BUNDLE` is the MCP HTTPS server CA, not automatically the SAP CA.
`MCP_TIMEOUT` defaults to 30 seconds and must be >0 and <=120. HTTPS is required except on
loopback. Redirects and environment proxy inheritance are disabled.

## VS Code Agent connection

VS Code is installed on this Mac. `.vscode/mcp.json` contains an editor-managed HTTP
connection with a password input prompt; no token is committed. Start the demo, open the
workspace, use **MCP: List Servers**, start `sap-fica-local`, and enter the demo token.
Use the supported editor-managed/Local agent mode, inspect the tool list, keep tool approvals
on, and follow `evaluations/vscode-agent-instructions.md`. Run the seven questions in
`evaluations/agent-questions.json`; record actual results, not expected answers as successes.

Recent VS Code Copilot harnesses do not forward `${input:...}` secrets from the editor's
configuration. For that harness, use the portable template
`examples/vscode-copilot.mcp.json` in the supported user/workspace MCP configuration location
and supply MCP_ACCESS_TOKEN in the host process environment through your secret-management
workflow. The template explicitly lists the six tools. Do not replace variables with
literal secrets in committed files. Auth/UI details depend on the installed VS Code version.
See [VS Code configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration).

VS Code natural-language execution is **BLOCKED in this environment**: loopback binding is
prohibited, and no authenticated Copilot session has been tested. Configuration is provided,
not a claim that VS Code answered these questions successfully.

## Minimal agent proof of concept

`clients/agent.py` separates model planning from guarded MCP execution. It supports a small
LangChain-compatible planner directly, or the same two stages in LangGraph via `--langgraph`.
No autonomous loop, filesystem tools, SAP adapter access or model-generated URLs are used.

```sh
uv sync --extra agent
# Install your chosen provider's LangChain integration in this environment.
# Export that provider's credential through your secret manager.
export MCP_MODEL_PROVIDER=your-provider
export MCP_MODEL=your-model
export MCP_APPROVED_TOOLS=get_contract_account,get_fica_open_balance,get_fica_due_balance,get_fica_balance_breakdown,get_dunning_history,get_dunning_items
uv run fica-mcp-agent --mock --account 20000140 'What is the open balance for CA 20000140?'
# Add --langgraph to use StateGraph after the agent extra is fully installed.
```

The model is configurable via `init_chat_model`. Only explicitly approved, discovered,
read-only schemas are sent to it. The confirmed account scope is mandatory, still enforced
by the server's JWT and entitlement policy. A maximum of two calls is allowed (internal
hard limit three). Missing/ambiguous/unsupported selections return a clarification status.
The provider receives the question and schemas, not tokens or SAP-returned records.

Tool output is returned deterministically with source tool, status and exact structured
values. SAP text is never fed back into the planner, so it cannot trigger a follow-up tool
call through prompt injection. No unverified model prose is used as a financial answer.
The `grounded` flag means direct tool-output provenance, not SAP business reconciliation.
A mode-600 redacted audit is written to `artifacts/agent-trace.json`.

Mock planner tests pass against the real in-process MCP server. Actual model-provider calls
and LangGraph runtime are **BLOCKED**: the cached installation has incompatible/missing
native `uuid_utils` support for Python 3.13; no provider credentials were used. Complete
`uv sync --extra agent` and install the provider package on a networked Mac to test them.

## Tests and live opt-in

```sh
uv run pytest -q
uv run pytest -q tests/integration/test_clients.py
```

Use the cached helper with `-m pytest` on this machine if the normal venv is incomplete.
Default tests are offline. To exercise a future properly wired live MCP operation:

```sh
export RUN_LIVE_MCP_TESTS=1
export LIVE_MCP_TOOL=get_contract_account
export LIVE_MCP_ARGUMENTS='{"contract_account":"20000140"}'
uv run pytest -q tests/live
```

This requires MCP_URL and an authorized MCP token. It skips if the tool is missing or is
advertised as synthetic. A successful read still does not certify business reconciliation.
Production with live disabled exposes no tools. Live-enabled mode exposes only the three
balance tools; use explicit key_date and approved account inputs for opt-in tests.

Direct SAP connectivity remains separately testable:

```sh
uv run python scripts/check_sap_connection.py
uv run python scripts/validate_sap_features.py
```

These direct SAP scripts perform live reads when explicitly launched. Do not put them in the
default test job. SAP CA verification, hostname verification and mTLS remain enabled. Python
uses the existing OS hostname resolution; there is no new hardcoded IP mapping in client code.
The previous curl `--resolve` does not configure Python. Use the approved hostname mapping
already managed on your Mac. The public hostname's certificate mismatch is not bypassed.

The certificate-mapped SAP user cannot be inferred from the certificate CN. Confirm it in
SAP's request/error log or authorization trace for the exact request. No access to those logs
was available here. Account provider errors and category Display 403s have explicit regression
coverage for error classification/identifier retention, not fresh live success claims.

## Security checks for a demonstration

- Keep SAP keys server-side and excluded from Git, Docker build context and browser clients.
- Use short-lived caller tokens; protect local token/report files and delete them after use.
- Keep TLS verification and exact hosts/origins; do not enable Inspector auth bypasses.
- Retain server-side account/BP/company authorization; model selection grants no authority.
- Use only reviewed read-only tools; annotations alone are not an authorization policy.
- Preserve synthetic/live labels, errors and safe correlation IDs; do not treat errors as zero.
- Keep VS Code per-tool approval and disable unrelated tools during the exercise.
- Never broaden SAP roles to SAP_ALL for tests. Trace the actual request user and grant only
  the necessary display access. Reconcile live balances separately before production use.

For a completely offline agent demonstration without a model provider, replay the supplied
explicit mock plan (this tests execution and grounding, not natural-language understanding):

```sh
export MCP_APPROVED_TOOLS=get_fica_open_balance
uv run fica-mcp-agent --mock --mock-plan evaluations/mock-balance-plan.json --account 20000140 'What is the open balance for CA 20000140?'
```

The output labels its planner `mock-replay`. Use the cached Python helper and
`-m sap_fica_mcp.clients.agent` in place of `uv run fica-mcp-agent` on this machine.

Full repository type checking was attempted with cached mypy 1.16.0, but it hit an internal
error while inspecting langsmith and lacked jsonschema stubs. A narrower client-only check
with dependency imports skipped passed. This is not a full strict type-check pass; install
the declared dev dependencies and run `uv run mypy src` in a resolved environment.
