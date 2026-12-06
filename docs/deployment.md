# Deployment

For a shared chat workspace behind enterprise SSO, see the [enterprise staging guide](enterprise-staging.md). This document covers the MCP resource server.

The Dockerfile is a candidate image definition, **not build-verified here**. The sandbox denied access to the Docker daemon. The image uses official Python slim, a wheel build stage and non-root UID/GID 10001. Certificates, environment files and entitlements are excluded. No TLS keys are embedded.

A `uv.lock` is checked in for local and staging installs. The current Docker build resolves dependency ranges independently of that lockfile. Replace that with reviewed frozen dependencies, pin the base-image digest in the release pipeline, generate an SBOM and scan the resulting image. Do not promote this candidate as a reproducible release artifact.

```sh
uv sync --locked
uv run pytest -q
uv run bandit -r src
uv run pip-audit
docker build -t sap-fica-mcp:review .
docker run --rm --name sap-fica-mcp \
  --read-only --tmpfs /tmp:rw,noexec,nosuid,size=32m \
  --cap-drop ALL --security-opt no-new-privileges \
  --memory 256m --cpus 1 --pids-limit 64 \
  -p 127.0.0.1:8000:8000 \
  --env-file .env.production \
  --mount type=bind,src=/absolute/runtime-secrets,dst=/run/secrets,readonly \
  sap-fica-mcp:review
```

Create `.env.production` outside version control with `PROFILE=production`, HTTPS OAuth audience, trusted external issuer/JWKS URL, entitlement mount, public allowed hostname and origin, plus `127.0.0.1` for container health checks. Keep `SAP_LIVE_ENABLED=false` until authorized live GET testing. The readiness endpoint returns 503 when the live adapter is disabled.

Place behind an HTTPS reverse proxy. Restrict direct container access to that proxy. Preserve Host, set exact public ALLOWED_HOSTS/ALLOWED_ORIGINS, cap requests at 64KB, limit connections and request rate, use short header/body timeouts, and disable access logs containing tokens, bodies or query strings. Do not use wildcard CORS. The application does not trust forwarded headers; keep `--no-proxy-headers`. If future proxy-aware URL handling is needed, allow only the actual proxy addresses. There is no cleartext public deployment mode.

Use one worker initially. HTTP and SAP concurrency/rate budgets are per process; multiply them explicitly when scaling. Start with one CPU/256MB and measure under realistic item/page sizes. No Redis, DB, Celery or Kubernetes is needed.

Liveness `/health/live` only checks the process. Readiness `/health/ready` reports capability configuration, not a SAP probe; it must not trigger SAP financial reads. Uvicorn allows 20 seconds for graceful shutdown. Lifespan closes the JWKS client; any future wired SAP client must also be closed on shutdown. Restrict health endpoints at the proxy if public status is undesirable.
