# Authorization

| Role from trusted entitlement source | Current permitted scope | Broad search | Writes |
|---|---|---|---|
| CUSTOMER | Explicitly owned CA, listed BP and company codes within verified tenant | No | Never |
| FICA_CONSULTANT | Explicitly assigned CA/BP/company grants within verified tenant | No | Never |
| FICA_ADMIN | Explicit account grants; no implicit wildcard | No | Never |

Every account tool resolves `(verified subject, verified tenant, requested CA)` before invoking an adapter. Optional BP must belong to the grant. Returned rows must match CA, BP and company. Missing/ambiguous grants deny. No hardcoded test grants are wired into the application. `examples/mock_client.py` injects demonstration entitlements only inside its isolated mock process.

Trusted snapshot schema (values below are placeholders, not a production authorization list):

```json
[{"subject":"idp-subject", "tenant":"enterprise-tenant", "role":"CUSTOMER", "contract_account":"00000001", "business_partners":["00000002"], "company_codes":["1000"]}]
```

Mount read-only outside the image; restrict ownership to the deployment administrator, read access to the application UID. Provision from an approved ownership/assignment system. Reload through a controlled process restart. Do not accept this file through MCP or user upload. Enterprise rollout must define authoritative ownership reconciliation, stale-grant expiry, tenant-to-SAP mapping and grant revocation SLAs.

An authenticated tenant claim is only accepted from the configured issuer. It is paired with an exact entitlement tenant; the AI never supplies tenant or subject parameters. An external provider should bind these claims to the intended resource and prohibit tenant impersonation.

RS256 JWTs require signature, exact issuer/audience, temporal claims, subject and scope. JWKS is fetched asynchronously from one administrator-configured HTTPS URL, redirects disabled, capped at 128KB/32 keys, cached for five minutes. Unknown kids trigger at most one refresh every ten seconds. Unsupported algorithms, duplicate kids and refresh failures deny access. Short-lived JWTs expire within 15 minutes. `Revocations` is an injectable check for deployments requiring immediate revocation; a production introspection implementation is not supplied. Do not claim immediate revocation without integrating it.

Document-number reads remain disabled: a document may cross account/company boundaries. Add a trusted document-to-scope resolver that authorizes before requesting its financial header/items. Fetching the document first to discover authorization is prohibited.
