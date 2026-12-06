# Threat model

Assets: SAP availability, customer balances/documents, identity tokens, certificate private keys, entitlement snapshots and audit trails. Actors: malicious authenticated customer, compromised model/tool input, untrusted upstream response, compromised network peer, misconfigured operator and privileged administrator.

| Boundary / threat | Implemented control | Residual / release gate |
|---|---|---|
| Client → MCP: token forgery/replay | RS256 issuer/audience/time/scope checks; bounded async JWKS; short lifetimes | External IdP configuration, HTTPS termination, immediate revocation integration |
| AI → business scope: IDOR/tenant or role escalation | Verified subject/tenant plus trusted exact CA/BP/company grants before reads; response checks | Authoritative grant provisioning and revocation SLA |
| Tool → SAP: injection/SSRF/write operations | Numeric identifiers; exact path inventory; GET-only client; fixed configured origin; no redirect following | Operator controls base URL; enforce egress firewall/SAP DNS and PFCG |
| SAP → pagination: scope widening/partial totals | Immutable initial query and path; opaque skiptoken only; hard page/item caps | Validate actual SAP pagination styles before enabling |
| SAP → money: rounding/mixed currencies/duplicates | Decimal, finite bounded amounts, per-currency totals, composite item identity | Confirm full SAP selection semantics, historical/due behavior |
| SAP → application: excessive body/decompression | Capped streaming; identity encoding; timeouts/pool/concurrency | Load tests and measured infrastructure limits |
| Internet → resource exhaustion | Body cap, global request budget, tool budget, limited Uvicorn connections | Distributed/per-principal quotas and proxy hardening |
| Logs → disclosure | No raw SAP/error/token logging, approved narrow audit, no sensitive metric labels | Log sink ACL/retention; object hashes remain linkable |
| Deployment → secrets | Non-root container, runtime mounts, strict TLS, deny-default live mode | Build, dependency audit, image scan and certificate lifecycle |
| Metadata → fabricated capabilities | Offline inspector, synthetic evidence labels, production registration disabled | Obtain actual XML and approve exact adapter contracts |

The technical account is a separate trust boundary; it cannot establish end-user entitlement. Admin roles are still read-only and have no wildcard access. Document reads require pre-read ownership resolution. Dunning company/date semantics remain unverified. No autonomous agents, arbitrary raw OData or ABAP execution are present.

Known limitations: no production financial capabilities; balance compiler is tested only against a synthetic signature; payment/document adapters remain unsupported; production-ready artifact reproducibility/audit are unverified; simple per-process breaker/rate limiter; no configured telemetry exporter; enterprise telemetry export configuration missing. These are explicit release gates, not implied guarantees.
