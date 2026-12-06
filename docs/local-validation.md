> Historical validation notes. For the implemented live balance adapter and current results, see [live MCP setup](live-mcp.md) and [test results](mcp-test-results.md).

# Local validation results

## Verified in this workspace

- Existing pytest suite: 90 passed. Includes all six MCP tools over a real MCP
  ClientSession and ASGI transport, with synthetic SAP data and mocked JWKS.
- Ruff checks: passed for src, tests, examples and scripts (cached Ruff 0.11.12).
- Offline example: initializes MCP, lists six tools, reads a synthetic balance.
- Actual downloaded ContractAccount metadata: two entity types/sets and one bound
  function, RetrieveAccountBalance, with 24 non-binding parameters.
- Current BalanceBinding rejects that metadata: it expects only five parameters.
- New diagnostic checked with MockTransport for successful reporting/aggregation
  and rejection of a response containing an unauthorized company code.
- Mypy was unavailable in the cached interpreter; no type-check success claimed.

## Live evidence supplied by the user

The certificate-authenticated balance request for CA 20000140, BP 1000586,
company 1000, key date 2026-11-11 returned HTTP 200 and six USD rows.
Open and due amount sums are each USD 226.00 including statistical items.
The two non-statistical rows total USD 158.27; the four rows with statistical
code R total USD 67.73. The successful request included statistical items.
The synthetic MCP fixture also totals 226.00 but uses different item values,
statistical classifications and a different key date; it is not live evidence.
No new successful account-master read or FPL9 reconciliation was supplied.

## Feature status

| Feature | Offline tests | Live MCP |
|---|---|---|
| get_contract_account | Pass | Not wired; previous direct SAP read failed |
| get_fica_open_balance | Pass | Not wired; direct SAP function succeeded |
| get_fica_due_balance | Pass | Not wired; direct response contains due amounts |
| get_fica_balance_breakdown | Pass | Not wired; direct response contains six items |
| get_dunning_history | Pass | Synthetic adapter only; live unverified |
| get_dunning_items | Pass | Synthetic adapter only; live unverified |
| Payment/document tools | Not exposed | Service roots and contracts missing |
| V2 line items | Internal adapter only | Disabled outside mock transport |

The main application selects MockContractAccounts in mock mode and
UnverifiedContractAccounts otherwise. Production registers no financial tools.
Changing SAP connection environment variables does not change that wiring.

## Collect remaining live evidence

From the project directory, after configuring .env and hostname resolution:

```sh
.venv/bin/python scripts/cached_python.py scripts/validate_sap_features.py
```

This executes GET requests only. It collects full metadata for the three known
roots (ContractAccount V4, dunning V4, business-partner line items V2), inventories
entity properties/keys/navigation and operations, and tests the specific account
and the exact successful balance selection. It checks response account/BP/company
scope and computes open/due totals with and without statistical items through
the existing normalization and aggregation code. It does not follow pagination
or report a paged balance as complete. Empty results are reported as no records.

Reports and metadata are written under artifacts/sap-validation (gitignored).
Raw financial responses, cookies and private keys are not saved. Files created
by the diagnostic use a restrictive umask. Failed requests are recorded and
cause a nonzero exit; a metadata HTTP 200 is not a business-data validation.

This environment blocked all attempted live probes. Run the diagnostic in the
Mac Terminal where curl succeeds. Payment/document roots are not inferred or
guessed; supply their published service URLs to extend metadata collection.
This is a bounded inventory of configured services, not all services in SAP.

Next implementation work: support the confirmed full balance function contract,
validate business semantics against SAP, then wire a live adapter and real
end-user entitlements. Resolve account-master retrieval and obtain actual dunning
metadata/business results before exposing those operations as live MCP tools.
