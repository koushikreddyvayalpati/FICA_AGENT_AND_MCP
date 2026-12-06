# Verification evidence and release status

This repository started empty and was not a Git worktree. All files in the [file inventory](inventory.md) were created. No remote repository, deployment or SAP system was modified.

## Executed successfully

* Offline pytest: **90 tests passed** after correcting issues found during implementation. The suite includes real official MCP ClientSession initialize/discovery/invocation through Streamable HTTP over ASGI, all six mock tools, denied account calls, malformed inputs and absent production tool registration.
* Ruff 0.11.12: checks and formatting passed for source, tests, examples and helper scripts.
* Mypy 1.15.0 strict: no issues in 30 source files.
* Runnable `examples/mock_client.py`: discovered six tools and returned six synthetic USD items totaling 226.00, with snapshot/source/completeness fields.

The test environment was Python 3.13.5, MCP 1.27.0, Pydantic 2.13.3, pydantic-settings 2.14.0, HTTPX 0.28.1, PyJWT 2.13.0, Uvicorn 0.46.0, OpenTelemetry API 1.42.1 and pytest 8.4.0. These are available cached versions, **not a claim that all are the latest stable release or satisfy the newer development-tool minimums in pyproject.toml**. The intended locked toolchain still needs installation and rerunning in CI.

Environment-specific reproduction used:

```sh
python3 scripts/cached_python.py -m pytest -q
python3 scripts/cached_python.py examples/mock_client.py
python3 scripts/cached_python.py -c 'import subprocess; raise SystemExit(subprocess.call(["mypy","src","--python-executable","/opt/homebrew/opt/python@3.13/bin/python3.13"]))'
/tmp/fica-uv-cache/archive-v0/AKZUIkFiJeiqna5sN-dmc/ruff-0.11.12.data/scripts/ruff check src tests examples scripts
```

The helper relies on this machine's copied local uv cache. Standard setup/run commands are in README; do not deploy using the helper.

## Attempted but blocked / not certified

* `uv sync`, `uv lock`: PyPI DNS/network unavailable; offline resolution failed for missing distribution metadata and packages. No lockfile was fabricated. Fully reproducible dependency installation and latest-compatible resolution remain incomplete.
* Bandit and pip-audit: explicitly invoked, but neither module was available; installation was blocked by the same network failure. No vulnerability or Bandit-clean claim is made.
* Docker daemon inspection: permission denied on the Docker socket. Image build, runtime smoke test and image scan were not executed.
* Coverage plugin unavailable: no measured coverage percentage is claimed.
* Live SAP: deliberately not attempted, as authorization was not given.
* Enterprise OAuth discovery/provisioning, entitlement lifecycle and proxy/TLS deployment: interfaces/local verification exist, but no real identity-provider or infrastructure rollout was tested.

## Milestones

1. Repository/configuration/models/tooling: implemented; dependency lock unresolved.
2. Async SAP HTTP/V2/V4 client: implemented and offline tested; mTLS configuration exists, live handshake untested.
3. Contract account/balances: working synthetic tools/normalizer, metadata compiler and HTTP fixture test; actual SAP contract and selection validation pending.
4. MCP/auth/policy: implemented and tested offline using official protocol client. Network production IdP integration pending.
5. Dunning: adapter and tools tested on synthetic inputs, production disabled. Payment/document: explicitly unsupported, not implemented as live adapters or registered tools.
6. Hardening: threat model, fail-closed policies and adversarial tests implemented. Automated dependency/security audit blocked.
7. Packaging/docs: files present; image build and frozen dependency release gate pending.

Production readiness is intentionally false. This is not a completed production SAP integration. No runtime flag bypasses missing metadata validation.

## Reference documentation consulted

* [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) and its [resource-server token-verifier interface](https://github.com/modelcontextprotocol/python-sdk/blob/v1.x/src/mcp/server/auth/provider.py).
* [HTTPX SSL and client certificates](https://www.python-httpx.org/advanced/ssl/).
* [Pydantic documentation](https://docs.pydantic.dev/latest/).

Source/package inspection of the installed cached MCP version was used to confirm the actual Streamable HTTP client and server APIs exercised by tests.
