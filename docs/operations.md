# Operations

## Certificates and SAP authorization

Mount SAP_CLIENT_CERT_PATH, SAP_CLIENT_KEY_PATH and SAP_CA_BUNDLE_PATH read-only. SSLContext uses certificate/hostname verification and loads the client chain only in explicitly enabled live mode. The CA bundle must contain the approved trust chain. There is no `verify=False`, environment-proxy inheritance, credential fallback or automatic redirect following.

SAP administrators must map the certificate to the appropriate technical identity (development Z_MCP; a separate production identity). Assign least-privilege Gateway service and FI-CA business authorizations through PFCG. Confirm exact service versions and company scopes. Do not use SAP_ALL. SAP checks remain necessary even though the application performs independent user authorization.

Rotate certificates with an overlap window: install new mounted chain/key/CA, validate permissions and expiry out of band, restart/drain the service, then revoke the old certificate. Never print certificate/key contents. Monitor expiry outside application logs. Restart after entitlement snapshot rotation too. Keep emergency read-access revocation procedures for IdP users, grants and SAP certificates.

## Signals

JSON application logs contain stable outcomes and audit events, never raw SAP bodies, tokens or keys. Audit includes subject, tenant, hashed object reference, action, scope, outcome and a generated correlation ID. Hashes of numeric account IDs are pseudonymous, not anonymous; protect logs as sensitive. A context-local correlation ID propagates from each audited service call to outbound SAP requests. Standalone client reads generate their own ID.

OpenTelemetry API instruments: `fica.request.duration`, `fica.sap.response.size`, `fica.events` and `fica.sap.inflight`. The SDK/exporter is deliberately optional and not configured; without one instruments are no-ops. The inflight measure is not a dependency uptime gauge. Configure an enterprise exporter and alerts for latency, retries, denial rates, failures, TLS expiry and unhealthy readiness. Do not label metrics with account, subject, tenant or document IDs. Use the proxy/platform for traffic/availability metrics.

No application financial cache or long-lived agent memory is used. A model client can still persist tool results; configure its own access and retention policy. Audit retention is enforced by the deployment log sink, not this stateless process. Establish retention (for example 30 days if approved), encryption, deletion and access controls with the enterprise owner. The application does not claim to implement storage retention.

Retries are limited to three safe GET attempts for transport failures/5xx with 100/200ms backoff. 429 is surfaced without retry. Five dependency failures open a simple process-local breaker for 30s. This is not a distributed breaker. Strict limits remain required at the proxy. Cancelled tasks propagate and release semaphore/stream resources.

## Troubleshooting

* 401 from MCP: check issuer, audience/resource URL, signature/kid, time, required temporal claims, tenant_id and scope. Do not log or paste tokens into tickets.
* SAPAuthenticationError / upstream 401: certificate trust/mapping/expiry. Do not retry with passwords.
* SAPAuthorizationError / upstream 403: PFCG, service and business/company authorization. Do not widen grants to make a test pass.
* SAPBusinessError / 404: service activation/version/published path; may indicate unpublished service. Public errors intentionally omit Gateway internals.
* SAPRateLimited: local tool budget or upstream 429. Reduce traffic; do not retry in an unbounded agent loop.
* IncompleteResultError: unsupported continuation, page/item limit, scope change or cycle. No balance may be returned from these partial reads.
* SAPDataValidationError: missing fields, malformed JSON, duplicates, unexpected currency/date/status. Inspect sanitized diagnostics in an approved admin environment, never raw responses in application logs.
* UnsupportedOperation: missing metadata or disabled integration. It does not mean zero balance.

SAP administrators can inspect Gateway error logs through their normal authorized tools. Correlate time and request ID; the MCP application never exposes arbitrary log/table/RFC access.
