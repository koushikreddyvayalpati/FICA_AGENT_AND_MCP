# Chat with live SAP in LangSmith Studio

The `sap_fica_agent` graph now supports Studio **Chat mode**. Type your question directly;
there is no separate required account or provider field. The default provider is OpenAI
unless MCP_MODEL_PROVIDER is set to anthropic in `.env.agent` before starting the agent server.

## Start the two servers

Terminal 1, from the repository root:

```sh
uv run fica-mcp-live --role FICA_CONSULTANT --all-accounts --company 1000
```

Terminal 2:

```sh
uv run --extra agent --extra studio --extra openai --extra anthropic fica-agent-server
```

Open https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024,
select **sap_fica_agent**, create a **new thread**, and switch to **Chat mode**.
After upgrading from the previous form-based version, restart the agent server and refresh
Studio so it loads the new messages schema.

Type, for example:

> What is the open balance for CA 20000140, BP 1000586, as of 2026-11-12, excluding statistical items?

Or:

> Retrieve Contract Account 20000140.

> What SAP FI-CA tools are available?

The agent extracts an account identifier from your text; the model selects tools and other
arguments from the discovered descriptions and schemas. Human-only recent context supports
follow-ups such as providing a missing date. Explicit new account identifiers replace the
previous account. Multiple possible accounts require clarification; BP numbers are not
silently used as account numbers. Current proof of concept handles one account per request.
An account inferred from chat is a selection, not a new authorization grant.

Replies display exact tool amounts and currencies, dates, source tool and retrieval status.
Financial values come from validated tool responses, not model-generated prose. No synthetic
fallback is available. Payment history and item-level dunning are available when their configured runtime metadata validates; see [additional read tools](metadata-read-tools.md).

## Authentication: where the bearer token comes from

The local live MCP launcher creates a signed 15-minute token at `.local/mcp-live.token`.
The agent reads MCP_TOKEN_FILE from `.env.agent`, rereads the file for each request, and
sends `Authorization: Bearer <token>` to MCP. The token never enters chat, model context,
LangGraph state, or audit files. MCP verifies its signature, expiry, audience and scopes,
then applies the launcher's configured company/account permissions. SAP separately checks
its certificate-authenticated backend identity.

Restart MCP when the token expires. No agent restart is needed for token-file refresh.
An exported MCP_ACCESS_TOKEN overrides the file; unset it if stale.
This local development server shares your caller identity across Studio threads. It is not
a multi-user deployment. Keep both servers bound to loopback; do not enable a public tunnel.

## Configuration and traces

`.env.agent` contains provider keys, LANGSMITH_API_KEY, MCP_URL=http://localhost:8000/mcp,
MCP_TOKEN_FILE=.local/mcp-live.token and the explicit MCP_APPROVED_TOOLS allowlist.
The launcher loads those settings without displaying secrets. SAP settings stay in `.env`.

Studio shows local state. Automatic cloud tracing remains disabled: this setup does not
populate cloud Tracing Projects. Model providers receive only the question, bounded human
context and approved tool schemas; prior assistant/SAP messages are excluded.

The official development server persists thread/checkpoint state locally in `.langgraph_api/`,
which is Git-ignored and may contain real SAP records. Local redacted execution traces are
in `artifacts/studio/<evaluation-id>.json` (0600). Treat local state as financial data.

For API callers the preferred input is:

```json
{"messages": [{"role": "user", "content": "Retrieve CA 20000140"}]}
```

The legacy question/account/provider input remains supported, with account now optional.
A provider field can also be set for an API run; it is not required in chat.

## Troubleshooting

- **Studio cannot connect:** inspect Terminal 2 startup and http://127.0.0.1:2024/docs.
- **mcp_connection:** confirm the live MCP server is running and its token has not expired.
- **invalid_studio_input:** correct the field named by the error, or use Chat mode.
- **live_tools_required:** endpoint or approval list does not expose approved LIVE SAP tools.
- **missing_agent_dependency:** use the complete four-extra startup command above.
- **AccountAccessDenied / SAPAuthorizationError:** permissions failed, not proof of missing records.
- **Clarification:** reply with the requested account/date/BP; it uses recent human context.

Chat/authorization regressions use isolated test responses; they are not live SAP evidence.
Official references: [Agent Server](https://docs.langchain.com/langsmith/local-dev-testing)
and [Studio Chat mode](https://docs.langchain.com/langsmith/studio).
