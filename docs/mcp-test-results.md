# MCP client validation results

## 2026-11-13 supplied XML extension validation

- PASS: 203 safe tests; 22 extension tests use the actual supplied XML and synthetic SAP responses.
- PASS: changed-file Ruff checks; six generated SDK tool schemas; configured roots and agent approvals.
- PASS: payment/invoice parameter paths, signed MCP discovery/calls, CA/BP/company denial,
  broader-scope grants, metadata drift, variable-scale decimals, pagination/truncation and write rejection.
- BLOCKED: Dispute Case metadata GET returned SAPConnectionError; no adapter was guessed.
- NOT TESTED: new live SAP business reads; opt-in live test remained skipped.

[Tool coverage, startup and permissions](metadata-read-tools.md).


Machine-readable summary: [evaluations/results.json](../evaluations/results.json).
Complete schemas: [mcp-tool-schemas.json](mcp-tool-schemas.json).
Raw local JUnit evidence: `artifacts/mcp-tests.xml` (not committed).

**153 passed, 1 skipped, 0 failures.** The skipped test is the explicit live-MCP opt-in.
MCP SDK 1.27.0 negotiated protocol 2025-11-25. Node is v23.9.0 and npm 10.9.2.

| Tool | Mock MCP | Fresh live MCP |
|---|---|---|
| get_contract_account | PASS | NOT TESTED: scoped live master adapter added |
| get_fica_open_balance | PASS | BLOCKED: live adapter wired; SAP connection unavailable |
| get_fica_due_balance | PASS | BLOCKED: live adapter wired; SAP connection unavailable |
| get_fica_balance_breakdown | PASS | BLOCKED: live adapter wired; SAP connection unavailable |
| get_dunning_history | PASS | BLOCKED: synthetic only |
| get_dunning_items | PASS | BLOCKED: synthetic only |

Payment history is not an exposed tool. No fabricated payment response is provided.
Resources, resource templates and prompts list successfully with no entries.

| Check | Result | Evidence/limitation |
|---|---|---|
| Initialize, capabilities, schemas, tools/list/call | PASS | Official Python ClientSession over ASGI Streamable HTTP |
| Valid/invalid identifiers and account/BP authorization | PASS | Client schema checks plus server validation and real signed JWT |
| Missing/invalid JWT | PASS | HTTP 401; existing claim/signature tests also pass |
| Empty results vs denied requests | PASS | Empty dunning result separate from AccountAccessDenied |
| Amount precision and concurrent calls | PASS | Decimal/string amounts; three concurrent synthetic reads |
| Timeout/cancellation and session cleanup | PASS | Slow adapter and repeated context-managed sessions |
| Invalid output schema | PASS | Malformed structured response rejected |
| Read-only allowlist | PASS | Unsupported write blocked locally and by server |
| OData 401/403/404/429/5xx and network failures | PASS | MockTransport regression tests |
| SAP code/transaction/correlation retention | PASS | Bounded identifiers; raw messages withheld |
| CLI JSON, exit codes, private reports | PASS | Actual subprocess runs; symlink output refused |
| Agent scope/budget/grounding | PASS | Fake planner and explicit offline replay; no LLM claim |
| Ruff lint and formatting | PASS | cached Ruff 0.11.12 |
| Limited client type check | PASS | Historical five-file check; new live launcher not included |
| Full strict type check | BLOCKED | Cached mypy 1.16.0 crashes in langsmith; missing jsonschema stubs |
| Inspector installation/UI | BLOCKED | npm ENOTFOUND/ENOTCACHED; package reference pinned, no lock generated |
| Network demo startup | BLOCKED | Sandbox denies binding 127.0.0.1:8000; token cleaned up |
| VS Code agent natural-language exercises | BLOCKED | Config/templates supplied; no network demo or authenticated agent session |
| LangGraph runtime | BLOCKED | Missing compatible uuid_utils dependency in cached Python 3.13 environment |
| Real model-provider calls | NOT TESTED | No model-provider credentials used |
| Fresh live SAP reads/reconciliation | BLOCKED | Real live launcher attempted; SAPConnectionError before metadata; no fresh business success |
| Live adapter integration and cleanup | PASS | 20 tests with simulated SAP transport; three balance tools, metadata drift, scope, failures, timeouts, startup cleanup |
| Actual certificate-mapped SAP user | BLOCKED | Requires SAP-side log evidence |

Expected negative tool events are recorded as FAIL (invalid input/access denied) or BLOCKED
(unapproved operation); their corresponding evaluation assertions PASS. There are no
unexpected pytest failures in the final run. The earlier user-supplied successful curl
balance is historical direct-SAP evidence, not validation of these MCP clients.

The existing server is preserved and now selects LiveBalanceAdapter when explicitly enabled.
Live mode registers six scoped read tools, validates SAP metadata at startup and
retains verified TLS, scoped authorization and GET-only requests. Account-master is now implemented from metadata but awaits a fresh live read;
dunning remains synthetic-only. See [live setup](live-mcp.md).

See [the Mac runbook](mcp-clients.md) for Inspector, CLI, VS Code, agent and live-test commands.

Latest extension: seven customer/consultant tests cover scoped master reads, provider errors, empty results, cross-account denial, open-item truncation and aging boundaries/credits/currencies. All use simulated SAP HTTP responses. Eight Decimal schema tests also pass. User-supplied logs show successful live open/due execution, but do not contain amounts for reconciliation.

Current live schemas: [mcp-live-tool-schemas.json](mcp-live-tool-schemas.json). Capability status and role setup: [customer-consultant-tools.md](customer-consultant-tools.md).

Consultant all-account opt-in: seven additional tests pass, including two CA/BP pairs through one signed MCP session, missing BP denial before SAP, subject/tenant rejection, customer flag rejection, and cross-company response rejection. SAP transport is simulated for these tests.

BP-optional consultant requests: scoped SAP relationship resolution is tested with zero, one and multiple BPs. Account-only details list matching relationships; ambiguous balances request a BP selection. Identity and rate checks precede discovery. Current suite also includes safe denial-reason tests. These new paths use simulated SAP responses in tests.
