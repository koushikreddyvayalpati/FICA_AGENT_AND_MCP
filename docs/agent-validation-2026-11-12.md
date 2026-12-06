# MCP agent implementation and validation — 2026-11-12

This report supersedes historical runtime claims in the older client guide. No fresh
live SAP response or real model-provider response was observed in this run.

## Repository and phases

The supplied request did not define Phases 1–2. They were interpreted as inventory/runtime
verification followed by MCP discovery and safe client smoke testing, before agent changes.

- `src/sap_fica_mcp/mcp/`: official SDK tool registration; preserved.
- `sap/`, `domain/`, `security/`: SAP adapters, calculation and authorization; preserved.
- `clients/`: SDK CLI, synthetic server launcher, network connection and guarded agent.
- `tests/`: unit/security/integration suites plus explicitly opt-in live tests.
- `.vscode/mcp.json`: VS Code HTTP MCP connection with a secret input prompt.
- `tools/inspector/`: pinned official Inspector package and existing package lock.
- `evaluations/`: seven sample questions and explicit replay plan.

Phase 1 inventory and Phase 2 in-process protocol discovery completed. Inspector/VS Code
network testing is blocked by this session's socket restriction. Phase 6's small planner →
executor implementation runs with a mock planner; LangGraph execution and real provider
calls remain blocked. Phase 7 local evaluations and security regressions run successfully.
No autonomous loop, dashboard, SAP mutation or adapter rewrite was introduced.

## Results observed

| Check | Status | Evidence |
|---|---|---|
| Full safe suite | PASS | 158 passed, 1 skipped; cached Python 3.13 runtime |
| Seven sample questions | PASS | 7/7 orchestration assertions; explicit mock plans, not LLM interpretation |
| Discovery / schemas | PASS | Six synthetic tools; `artifacts/current-discovery.json` |
| CLI smoke and security evaluation | PASS | `artifacts/current-mcp-evaluation.json` |
| Expected access denial / invalid input | FAIL | Deliberate underlying events; negative assertions PASS |
| Writes / unavailable payment history | BLOCKED | Read-only allowlist and discovery guard |
| Ruff source/tests/examples/scripts | PASS | Cached Ruff 0.11.12 |
| LangGraph import | BLOCKED | Cached dependency cannot import native `uuid_utils` |
| Fresh dependency installation | BLOCKED | PyPI DNS lookup fails even with writable uv cache |
| Network demo | BLOCKED | OS denies bind to 127.0.0.1:8000; temporary token cleaned up |
| VS Code / Inspector UI execution | BLOCKED | Local demo cannot bind; authenticated editor session not exercised |
| OpenAI / Anthropic calls | NOT TESTED | Provider runtime incomplete; credential names absent from inspected project `.env` and process environment |
| LangSmith export | NOT TESTED | Automatic tracing intentionally disabled; local redacted audit used |
| Privileged live SAP smoke | NOT TESTED | Explicit opt-in test skipped; no live business validation claimed |

The workspace has no `.git` repository, so no commit/diff was available. Files were updated
in place. Existing package locks are not evidence that the UI or agent ran successfully.

## Run on a Mac terminal

Use a normal terminal with network access, from this directory:

```sh
uv sync --extra agent --extra openai
# Or: uv sync --extra agent --extra anthropic
uv run pytest -q
uv run python scripts/evaluate_agent.py
uv run fica-mcp-client --mock --output artifacts/discovery.json show-capabilities
uv run fica-mcp-client --mock --output artifacts/evaluation.json run-evaluation-suite
uv run fica-mcp-demo
```

The last command runs the synthetic server on port 8000. In a second terminal:

```sh
export MCP_URL=http://localhost:8000/mcp
export MCP_TOKEN_FILE=.local/mcp-demo.token
uv run fica-mcp-client list-tools
uv run fica-mcp-client --allow-calls call-tool get_contract_account --arguments '{"contract_account":"20000140"}'
npm --prefix tools/inspector ci
npm --prefix tools/inspector start
```

In Inspector select Streamable HTTP, `http://localhost:8000/mcp`, and an Authorization
header with `Bearer <short-lived MCP token>`. Keep proxy authentication enabled.
`pbcopy < .local/mcp-demo.token` copies the token without printing it. Clear the clipboard
afterwards. Tokens expire in 15 minutes; restart demo and refresh clients.

Open this workspace in VS Code, use **MCP: List Servers**, start **sap-fica-local**, enter
the MCP token in its password prompt, and choose Agent mode. Enable only the FI-CA tools
for the exercise, keep tool approvals, and apply `evaluations/vscode-agent-instructions.md`.
Run `evaluations/agent-questions.json`. Record actual tool calls and answers; the replay
report does not establish that VS Code answered these questions.

## Provider configuration

Use a separate ignored file, such as `.env.agent`, with `MCP_MODEL_PROVIDER` (`openai` or
`anthropic`), `MCP_MODEL` (your available model identifier), the matching provider key,
and `MCP_APPROVED_TOOLS=get_contract_account,get_fica_open_balance,get_fica_due_balance`.
Do not paste credentials into committed examples or command history.

The new `--env-file` option loads only allowlisted agent/client names, never SAP settings.
Existing exported variables take precedence; dotenv interpolation is disabled. It accepts
`.env` too, but the existing server rejects unknown settings there. Keep provider keys in
`.env.agent` to preserve server startup; do not weaken the server's strict settings policy.

```sh
uv run fica-mcp-agent --env-file .env.agent --mock --langgraph --account 20000140 --case-id open_balance 'What is the open balance for Contract Account 20000140?'
# Connect the same agent to the running synthetic HTTP server:
uv run fica-mcp-agent --env-file .env.agent --allow-calls --langgraph --account 20000140 --case-id open_balance 'What is the open balance for Contract Account 20000140?'
```

For a fully offline demo without provider credentials:

```sh
export MCP_APPROVED_TOOLS=get_fica_open_balance
uv run fica-mcp-agent --mock --mock-plan evaluations/mock-balance-plan.json --account 20000140 --case-id open_balance 'What is the open balance for Contract Account 20000140?'
```

Do not add `--langgraph` to the offline command until its dependencies import successfully.
For this restricted machine the existing cache helper can run offline commands:
`.venv/bin/python scripts/cached_python.py -m pytest -q` and
`.venv/bin/python scripts/cached_python.py scripts/evaluate_agent.py`.

## Safeguards and audit interpretation

- Only names in the reviewed client allowlist, the operator's explicit approval list, and
  discovered read-only/non-destructive schemas reach the planner. Input/output schemas are validated.
- Account scope is explicit and enforced again by the server's JWT/entitlement policy.
  A confirmed account argument is not an authorization grant. Missing scope requests clarification.
- Calls are bounded to two by default (hard maximum three) with timeouts and no agent retries.
- SAP response text never returns to the planner. Answers display structured source results;
  no model-written financial amount is accepted as evidence.
- Discovery, conceptual explanation, unsupported history and missing error evidence have
  explicit responses. Generic SAP business errors are not interpreted as missing records.
  Empty successful collections remain distinct from denied access and validation failures.
- Audits include a safe input label, redacted arguments, tool, latency, classification,
  available SAP diagnostics, client request ID and grounding. Raw user questions are redacted.
  The replay evaluation stores only supplied synthetic question fixtures.
- Server correlation IDs remain null when not supplied. Never invent them or claim client IDs
  are server IDs. `grounded` indicates provenance, not live SAP reconciliation.
- CLI reports can contain requested business output; protect them. Trace files omit raw output
  and use mode 600. Provider SDKs receive the question and approved schemas, not SAP records.
- Automatic LangSmith tracing is disabled in the agent CLI even if credentials exist. A vetted,
  redacted export pipeline is future work; supplying a key does not make raw tracing safe.
- TLS hostname/chain verification and server account authorization remain unchanged.
- Live tests require `RUN_LIVE_MCP_TESTS=1`, an authorized token, `LIVE_MCP_TOOL`, and explicit
  `LIVE_MCP_ARGUMENTS`. Never enable these in default test runs.

Official references: [VS Code MCP configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration),
[LangChain configurable models](https://reference.langchain.com/python/langchain/chat_models/base/init_chat_model),
[Inspector](https://github.com/modelcontextprotocol/inspector).
