# Live FI-CA account workspace

The local UI invokes the same `live_request` handler used by the LangGraph
`live_sap_agent` node. It shows actual validation, connection, discovery, planning,
and per-tool retrieval progress over SSE, followed by source tables and a final
summary. These are execution updates, not private model reasoning. The final
summary is deterministic and keeps financial values exactly as returned by SAP.

## Start

Use the existing live MCP server and `.env.agent` configuration described in
[the Studio runbook](langsmith-studio.md). Configure the provider key, `MCP_URL`,
current token or token file, CA bundle if required, and `MCP_APPROVED_TOOLS` there.
Credentials remain on the Python server; the browser does not receive them.

```sh
uv sync --extra agent --extra openai
uv run fica-agent-ui
```

Or, with the existing configured virtual environment:

```sh
.venv/bin/python -m sap_fica_mcp.clients.ui
```

Open **http://127.0.0.1:8080**. Use `--extra anthropic` instead if that is your
configured provider. The UI binds only to loopback; it uses the operator's configured
MCP identity and is not a shared multi-user deployment.

## Workflows and context

The starter buttons fill an editable prompt; replace bracketed account/date values.
Account overview, open/due balance comparison, open items, and aging use the shared
policy in `src/sap_fica_mcp/clients/prompts.py`. Tool discovery and the operator
allowlist determine availability. No new SAP operations or permissions are added.

Only the latest six human messages are sent as context. Account changes in the
latest user message take priority. New conversation clears the in-memory history;
refreshing also clears it. SAP data and assistant responses never enter the planner.
Stop aborts the UI request and cancels outstanding work; an already issued SAP read
may have reached the server.

The UI builds columns from the returned records, preserves leading-zero IDs and
decimal strings, shows scope and source metadata, and flags truncated lists.
Currencies are never combined. No records is not displayed as a zero balance.
Failures and clarification requests appear as a response with no fabricated values.
SAP strings render as text, never HTML. Nested values remain inspectable JSON in
cells. After the tables, “What this means” explains signed balances, due versus overdue,
aging buckets, and partial-result limitations, with suggested review steps and source
attribution. Matching open/due selections also show an exact Decimal net difference
per currency. This interpretation uses explicit FI-CA rules, not a second LLM call.
No root cause, refund entitlement, or collection decision is inferred.

## Reuse in another UI

`POST /api/chat` accepts JSON containing `messages` (1–6 user-role messages,
maximum 4000 characters each) from the same origin. The response is SSE:

```json
{"type":"step","step":"tool_0","status":"running","message":"Retrieving get_fica_open_balance"}
{"type":"result","response":"Full textual response","presentation":{"status":"PASS","summary":["..."],"sections":[{"title":"fica open balance","source":"get_fica_open_balance","status":"PASS","notes":[],"tables":[{"title":"balances","columns":["currency","amount"],"rows":[{"currency":"USD","amount":"10.00"}]}]}]}}
```

The numeric example above is illustrative, not live evidence. Update steps by `step`
ID and render the final `presentation`. The LangGraph graph also exposes
`presentation` in its output and emits the same steps with `stream_mode="custom"`;
use `stream_mode=["custom", "updates"]` to consume both progress and final output.
The existing `response`, `answer`, `audit`, and assistant message remain available
in the graph. The local UI endpoint intentionally excludes the audit object.

## Verification

```sh
.venv/bin/python -m pytest -q tests/integration/test_agent_ui.py tests/integration/test_chat.py tests/integration/test_studio.py tests/integration/test_agent_safeguards.py
node --check src/sap_fica_mcp/clients/web/app.js
```

Tests use isolated ASGI calls and mocked agent results; they do not claim fresh live
SAP verification. Browser preview requires a machine permitted to bind a local port.

## Multi-account comparison and bounded recovery

The chat accepts up to three explicitly requested accounts, including
`compare CA 20000140 and 20000141`. A bare comparison asks which data to compare.
For example: `Compare open and due balances for CA 20000140 and 20000141 as of
2026-11-13, excluding statistical items.` The date is an explicit example, not an
implicit default. Follow-ups retain the requested account list; a new explicit
account replaces it.

The planner receives all requested accounts and a live UI budget of six distinct
reads per account (CLI defaults to two). Before executing, the guard checks that every account has the
same tool coverage and financial reads use matching dates and statistical selection.
It requests one replacement plan if account/tool coverage is incomplete; if that
still fails, it asks for clarification without running a partial plan. Each SAP read
still passes through the existing server's account/BP/company authorization.
A customer identity authorized for one account cannot gain access to the second by
asking for a comparison.

Explicit transient timeout, connection, or service-unavailable failures receive one
retry after a short delay with identical arguments. Authorization, authentication,
validation, unknown protocol failures, and rate-limit responses are not automatically
retried. Cancellation propagates. Successful and failed account results are shown
separately in a comparison table; retries appear in progress updates. The existing
90-second request deadline remains in force. This is bounded planning repair and
read recovery, not an unrestricted autonomous tool loop.

## Graph workflow and human clarification

The UI now uses a checkpointed LangGraph wrapper. `live_sap_agent` runs a bounded
workflow with these stages:

```mermaid
flowchart LR
  Plan --> Validate
  Validate -->|missing account coverage, once| Repair
  Repair --> Plan
  Validate -->|valid selection| Read
  Read -->|transient failure, once| Retry
  Retry --> Read
  Read --> Record
  Record -->|remaining reads| Read
  Record --> Evidence
  Read -->|ambiguous BP| Evidence
  Validate -->|missing required input| Clarification
  Evidence -->|needs input| Clarification
  Clarification -->|human reply, fresh authorization| Plan
  Evidence --> TablesAndInterpretation
```

The UI/Studio live handler now permits up to six reads per account (three accounts
maximum). CLI callers retain the previous default of two per account. Identical
reads are deduplicated. Requested master-data reads run before financial reads;
a unique numeric BP from validated account relationships can supply a dependent
read. Multiple visible BPs trigger a question instead of an arbitrary selection.
Live financial reads require an explicitly supplied ISO key date. Every argument
is validated against its discovered schema before any planned reads start.

The UI pauses for missing/ambiguous request details and BP selection. Answer the
question in the composer to resume. Routine authorized reads do not require approval;
a user reply cannot override failed authorization. The workflow allows at most
three clarification rounds before ending with the unresolved question. A resume
opens a fresh authenticated session and replans using human context. If earlier
reads completed before a BP clarification, they remain visible in the previous
response and may be fetched again with the clarified selection. No write operations
are exposed.

UI checkpoints are held in process memory only: at most 32 active/paused requests,
15-minute idle expiry checked on access and by a 60-second cleanup task. Completion,
cancellation, and shutdown delete local checkpoints. Restarting loses paused runs.
**New conversation** cancels a paused run. Tokens are opaque, per-run local handles;
never include MCP/provider credentials in resume requests. Shared multi-user hosting
would require authenticated thread ownership and a separately reviewed persistent
checkpointer; this launcher remains loopback-only.

The same-origin endpoint retains its old final-response behavior unless
`interactive: true` is supplied. Interactive requests can return an SSE
`type: "interrupt"` event with `question`, `resume_token`, and any available
presentation. Resume by posting the token with `messages` whose last user message
contains the clarification. `POST /api/cancel` accepts `{"resume_token":"..."}`.
Existing final `response` and `presentation` fields are unchanged. Direct graph
clients enable `interactive: true` with a checkpointer and thread ID, then call
`Command(resume="human clarification")` using the same thread ID. This follows
[LangGraph's interrupt/resume contract](https://reference.langchain.com/python/langgraph/types/interrupt).
Legacy direct graph clients without interactive mode still receive clarification
as a normal final response.

## Cross-source analysis boundaries

When both open items and open/due balances are retrieved, a reconciliation table
compares item totals against reported amounts using exact decimal arithmetic.
Account, key date, BP, and statistical selection must match; item count and
`truncated=false` must confirm a complete list, and full compound item identifiers
must be unique. Currency totals stay separate. Missing currency, empty data,
incomplete lists, duplicate items, or unknown selection produce `NOT_COMPARABLE`
with an explanation, never an invented zero or a misleading total. Differences
are reported as evidence for investigation, not asserted SAP errors or root causes.

This supports defined FI-CA reads and financial reconciliation, not arbitrary SAP
SQL/table joins or an unrestricted agent loop. Aging remains a separate net-due-date
view. SAP text never reenters the planning model. The outer request deadline remains
90 seconds; execution reserves time to preserve completed results and mark unfinished
reads as failed. Model/planning timeout before evidence exists returns an error.

## Requested line-item fields

`get_fica_open_items` now accepts optional `fields`, an allowlisted list of canonical
item keys. Omit it for the existing full response. Example:

```json
{"contract_account":"20000140","key_date":"2026-11-11","fields":["due_date","due_amount"]}
```

The adapter maps these names to verified SAP properties and sends OData `$select`.
For this example the selection includes `CANetDueDate`, `DueAmountInTransCrcy`,
`TransactionCurrency`, plus required account/BP/company, compound item identity,
statistical and clearing fields used internally to validate the response. Unrequested
business fields such as `OpenAmountInTransCrcy` are not selected. The MCP item rows
contain only the requested fields, plus currency for amounts. The outer account,
date, item count, truncation and source metadata remain. Required validation fields
are discarded from the projected rows after scope/duplicate/type checks.

Projection uses the standard [OData $select query option](https://docs.oasis-open.org/odata/odata/v4.01/odata-v4.01-part2-url-conventions.html).
Actual SAP support must still be verified on the connected service. If SAP rejects
selection, the error is surfaced; the adapter does not silently retry a full read.
No fields means the unchanged full-read path. Pagination remains bounded and
complete before local item limiting. Projected rows cannot be used as full
reconciliation evidence; request full items for that workflow.

The planner sees only real SAP tools; the previously offered standalone formatting
action has been removed. It selects fields in the actual line-items tool call.
Precisely matched requests such as “fetch CA line items with only due date and due
amount fields only for CA 20000140 as of 2026-11-11” take a narrow deterministic
intent path and still run through the same schema, budget and authorization checks.
Complex requests remain model-planned. Empty plans get one repair attempt before
asking for more input. Date/account-only follow-ups retain the original item request.

**Restart both the live MCP server and the UI/Agent Server** to load the new tool
schema. The UI discovers tools each request. Old servers do not support `fields`.
The selected-field integration tests use simulated SAP HTTP responses and validate
outgoing `$select`, projected output, missing properties, duplicate/scope errors,
unknown field rejection and unchanged default responses. They are not fresh live
SAP verification.

Field selection is scoped to the latest data request. A fresh “fetch CA line items
for CA … as of …” request restores full default fields even in the same conversation;
the agent removes stale `fields` arguments proposed from older context. A date/BP-only
clarification retains the latest request's selection. Older selections do not return
after a newer default request. Restart the UI/Agent Server after this context-handling
update; no additional SAP tool-schema change is required.

Column directives support prefix/suffix wording and normalized whitespace, including
“with amount and document number only” across a line break. Requested order is
preserved. For open line items, bare “amount” means `open_amount`, with a visible
interpretation note; “due amount” means `due_amount`. The established “due date and
amount” shorthand means due date and due amount. Currency remains attached to money.
Default-field reset is conservative: it applies to an unqualified item request,
not simply to any wording the fallback parser fails to recognize. Model-selected
fields are preserved for other formulations. Explicit, fully recognized field
lists take precedence over stale model field selections.

## Plain-language fields, status badges and short explanations

The planner translates common business wording to tool fields: “doc number” or
“document reference” → `document`; “amount due” → `due_amount`; “outstanding/remaining
amount” → `open_amount`; “payment deadline” → `due_date`; “cleared or open” or
“settlement status” → `clearing_status`. Ambiguous meanings should trigger a focused
clarification. “Paid” is not silently equated with “cleared.” The schemas remain the
allowlist; arbitrary field names and OData expressions are not accepted.

Clearing cells retain their raw SAP values in evidence and display labeled badges:
blank = **Open** (blue), `9` = **Cleared** (green), absent/unrecognized = **Unknown**
(gray). Where the returned fields support it, a separate badge shows due-date timing
relative to the requested key date: **Overdue** (red), **Due today** (amber), or
**Not yet due** (gray). Overdue requires an open item with a positive returned amount
and a past net due date. With no amount, the label is only **Due date passed**.
Credits and zero amounts are not labeled overdue; zero does not imply cleared.
Cleared does not prove payment. Color is always accompanied by text and accessible
labels. The open-items tool still excludes cleared rows; this UI change does not
add a cleared-item history tool.

“What this means” is now a single evidence-based explanation capped at **40 words
total**, prioritizing failed reads, truncation and reconciliation issues before
routine facts. Example: “6 open items returned. 4 overdue; 2 not yet due.” There is
no generic “Suggested review” paragraph. The full structured analysis remains in
API metadata for compatibility; the UI and final textual response use `brief`.
Restart the UI/Agent Server and refresh the page for these changes.


### Follow-ups and account analysis

The UI sends at most 40 user turns (bounded to 200 KB). Account scope is recovered
from those human turns; only six recent turns enter the planner context. New
conversation clears this context. Explicit new accounts override earlier accounts.

Year-first dates accept one-digit months/days. `today`, `current date`, and
`present date` resolve using the server's local calendar date at request time.
`from Jan 2026 to today` means January 1 through that date; an end month means its
last calendar day. The selected range is shown with the results. Ambiguous numeric
dates and impossible dates are not guessed.

A general account analysis with a supplied key date uses account details, open/due
balances, open items, and aging. Document pattern analysis uses the account-level
posting-date document list. Account/date-only replies retain the preceding request;
missing dates receive a focused question. Specialized filters and payment analyses
remain schema-guided model requests. These are bounded read plans, not unrestricted
autonomous execution or proof of payment behavior.

Security deposits still require the trusted `account_wide_read` grant because the
reviewed SAP deposit entity has no company field. The UI explains that specific
permission denial when the server supplies it. No permission is elevated automatically.

## Customer behavior analysis

`Analyze the customer behavior` and `Analyze this profile` reuse explicit human
account/BP, date range and display-currency context. Missing dates/currency are
requested; no period or currency is inferred from an earlier assistant answer.
The workflow reads payment items and document BP items (open and cleared), plus
invoice items when approved and the call budget permits. Payment/invoice ranges
use CreationDate; documents use posting dates, so these are not identical cohorts.
The Summary contains at most 100 words, with the source tables beneath it. It
distinguishes item rows from payment documents, preserves currencies, and reports
partial or failed reads. CreationDate is not treated as the payment date, and
clearing is not treated as proof of payment or customer reliability.
Restart the agent UI after updating the code.

Customer analysis continues with available approved sources even when another tool
is unavailable, returns no records, or fails. It leads with observations from usable
SAP rows and briefly notes missing evidence. Partial analysis is marked
`retrieval_status=partial_data` and `analysis_complete=false`; individual source
errors remain visible. Dates and other required inputs are still validated. If a
document read can proceed without display currency, it runs without blocking on
the currency needed only by payment/invoice tools. With no usable records at all,
the summary explicitly says behavior cannot be assessed.
