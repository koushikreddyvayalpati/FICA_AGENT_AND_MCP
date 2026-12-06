# Enterprise workspace staging guide

Use the enterprise workspace entry point to validate per-employee access and capacity in staging. The existing `fica-agent-ui`, LangSmith Studio launcher, and consultant launchers use a local operator identity and are for single-operator development.

## Trust boundaries

The browser signs in through a same-origin HTTPS gateway. The gateway removes inbound Authorization headers and injects the signed per-user access token issued for the MCP resource. The workspace validates that token and passes it only to the configured MCP resource. MCP validates the token again and authorizes every tool read using the tenant, subject, and entitlements. SAP separately authenticates the MCP service by mutual TLS. Keep both backends private and prevent direct client access around the gateway.

The reviewed entitlement file is a snapshot indexed by tenant, subject, and contract account. Conflicting duplicate entries confer no access. To remove a grant, publish the updated snapshot and restart all MCP workers. Evaluate an enterprise entitlement service with a measured revocation SLA before onboarding employees. User tokens expire within 15 minutes under the current verifier policy. Rotate trust bundles by restarting the workers that consume them.

The workspace keeps follow-up context in the browser and rechecks access on every new request. It does not persist server checkpoints or Studio traces. Complex planning sends the user question, limited user context, and approved tool schemas to the configured provider. These questions can contain account identifiers or other employee-entered data. Approve the provider and its data handling before enabling real SAP access. The application keeps SAP tool responses out of planner prompts. Keep financial responses, tokens, and raw prompts out of proxy logs and observability exports.

## Stage the services

1. Install from the lockfile using `uv sync --locked --extra agent --extra openai` or the corresponding Anthropic extra. Use separate service environments or secret mounts. A fresh checkout only contains example values.
2. Run the MCP resource server with `PROFILE=production`. For a real staging SAP endpoint, supply `SAP_LIVE_ENABLED=true`, the authorized nonproduction SAP URL and client, mTLS certificate/key/CA paths, `ENTITLEMENT_FILE`, the SSO issuer and JWKS URL, and the HTTPS MCP audience. Enable only validated SAP services. Start with the core account, balance, open item, and aging tools.
3. Run the workspace as a separate process using the same issuer, JWKS URL and MCP audience. Set `ALLOWED_HOSTS` to the workspace hostnames and `ALLOWED_ORIGINS` to the exact public HTTPS origins with no trailing slash. Set `MCP_URL` equal to the MCP audience, `MCP_APPROVED_TOOLS` to the reviewed tool list, and `MCP_MODEL_PROVIDER` and `MCP_MODEL` to an approved planning profile. Supply its service credential in the process environment. `MCP_REPAIR_MODEL` is optional and must use the same provider.
4. Start the workspace behind the HTTPS/SSO gateway:

   ```sh
   uv run --locked --no-sync uvicorn sap_fica_mcp.clients.ui:create_production_app \
     --factory --host 127.0.0.1 --port 8080 --no-proxy-headers --no-access-log
   ```

   The gateway should stream server-sent events without buffering, enforce authenticated request rates and body/header limits, and allow long enough for the workspace's 90-second workflow window. Authenticate at the gateway before passing requests through. The workspace accepts a standard RS256 access token with the configured exact issuer and audience, `sub`, `tenant_id`, time claims, and `fica.read`.

Without a staging IdP and SAP tenant, exercise the same entry point with the signed synthetic SSO and simulated SAP tests:

```sh
uv run --locked --no-sync pytest -q tests/integration/test_enterprise_workspace.py
```

## Workflow behavior

| Scenario | Behavior |
| --- | --- |
| Exact workspace starter | The selected account overview, balance comparison, open-item, or aging recipe bypasses the model. Every read still passes tool approval, input validation, and server-side entitlements. |
| Complex question | The configured planner proposes a bounded plan. A single repair attempt for missing or uneven coverage can use the optional repair model. Ambiguous financial scope prompts for clarification. |
| Comparisons and extended reads | Compare at most three named accounts with matching dates and tool coverage. Service-specific permissions and approved runtime metadata control payment, document, invoice and other extended workflows. |
| Writes or bulk account export | Common explicit requests are redirected before planning. The deployed tools remain read-only and bounded regardless of prompt wording. Use governed SAP or reporting workflows for writes and enterprise exports. |
| Large, incomplete or slow SAP result | Enforce byte, row, page and wall-clock limits and reject incomplete collections. Narrow the request or use an approved reporting workflow. The agent does not retry an entire production tool call after a transport failure. |
| SAP rate limit, timeout or outage | Return classified errors or partial evidence from successful independent reads. Timeouts, access denials, and empty reads never imply a zero balance. |

## Capacity and release checks

The default workspace admits 12 active streams per process, with at most two per employee. The MCP process defaults to four simultaneous SAP HTTP reads, 120 tool reads per minute globally, and 30 per employee. A SAP collection defaults to 8 MB across all pages and a 45-second deadline. These are starting configuration values. Registered users and concurrent expensive requests are different capacity measures.

For staging, begin with one workspace process and one MCP process. Add gateway quotas keyed by authenticated identity and tenant, and account for the sum of all worker limits before adding replicas. A synthetic burst test exercises more than 100 incoming requests and bounded admission. It does not measure SAP capacity or provider throughput.

Before enabling real employees, validate account and tenant isolation against the actual IdP and SAP roles, reconcile representative results to SAP including historical and multi-currency accounts, and run load and soak tests with representative payloads. Record p95 latency, failure and throttling rates, provider spend, worker memory, entitlement revocation time, and recovery time. Set operating thresholds with the organization. Test SSO key rotation, SAP outages, cancellation, and rollback. Keep support staff able to correlate sanitized tool events with SAP without exposing customer records. The repository does not yet include a distributed quota service, automated entitlement provisioning, production monitoring infrastructure, or approval to use a utility's data.
