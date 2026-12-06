# Architecture and trust boundaries

Transport → typed MCP handlers → Service authorization/audit → domain calculation → injected SAP adapter → protocol-specific OData collection reader → bounded async SAP HTTP client.

* `settings.py`: validated environment configuration. HTTPS trusted origins; no insecure TLS switch.
* `mcp/server.py`: official SDK resource-server authentication, tool schemas, registration profiles, health routes.
* `domain/`: immutable narrow Pydantic models, Decimal calculations, service orchestration and public errors.
* `security/`: signed JWT verification, asynchronous JWKS cache, injectable entitlement lookup, response-scope checks, audit and inbound limits.
* `sap/`: fixed path inventory, mTLS HTTP client, V2/V4 envelopes, conservative continuation validation, normalization, mock contract adapter, unverified dunning/V2 readers and offline CSDL inspection.
* `observability/`: JSON logging and OpenTelemetry API instruments (no exporter infrastructure required).

The LLM can select only tool names and schema-constrained business inputs. Neither tool inputs nor token role strings become URLs, tenant selection, entitlements, OData expressions or SAP operations. The technical certificate authenticates the application to SAP, never the person to an account.

There is no database or sensitive-response cache. The trusted file entitlement provider loads an administrator-owned JSON snapshot at startup. Replace it with an asynchronous enterprise entitlement provider when needed. A restart is required after snapshot changes. All roles currently require explicit account grants; expanded admin or cross-account access is deliberately absent.

The contract adapter interface is implemented by synthetic local fixtures and an explicit disabled production adapter. A fail-closed metadata-derived RetrieveAccountBalance compiler and HTTP adapter are tested against a deliberately synthetic signature only; they reject other signatures and the adapter rejects live transports. An actual-SAP-compatible binding is **not verified**: the complete EDM signature, binding key and nullable/default selections are missing. Normalization already consumes the supplied SAP result field names. Open and due amounts remain distinct. Historical reconstruction must be executed by SAP, never approximated from today's data.

## OData

V4 reads `value` and `@odata.nextLink`; V2 reads `d.results` and `d.__next`. A V2 envelope cannot be silently interpreted as empty V4. Requests use `httpx` query encoding. Numeric string identifiers preserve leading zeros and reject quote/filter/path injection.

Continuation links must retain the initial origin, path and every query parameter, including scope and client. Only `$skiptoken` may change. Missing/repeated tokens, cycles, page/item limits and changed scope fail closed. This deliberately rejects other SAP pagination styles until their safety is demonstrated. The HTTP client exposes GET only; redirects are errors. Paths are exact allowlisted entities, not arbitrary service-prefix matches.

## Extending safely

1. Obtain actual exported XML and published Service Test URL. Use `sap.metadata.inspect_metadata` offline to inspect entity sets, keys, navigation and bound function parameter types. Inspection alone does not certify semantics.
2. Implement a narrow adapter behind a Protocol. Add a reviewed exact path or typed bound-function builder to the allowlist. Never take paths, field names or filter fragments from a tool caller.
3. Scope the request by the granted CA, BP and company before retrieving financial data. Validate returned ownership as defense in depth. If company scoping cannot be proven, leave the capability disabled.
4. Return approved domain models only. Add fixture tests, scope-denial tests, complete-pagination tests and protocol tests.
5. Add a typed handler that calls `Service.run` before the adapter. Audit successes and failures. Perform explicitly authorized read-only live reconciliation before changing production registration.

Payment, document, invoice, business transactions, BP, dispute, creditworthiness and security-deposit integrations require their own verified contracts. There are no speculative endpoint classes for these future APIs. Broad reporting should use a separate bounded authorized query interface, not transactional account loops.
