#!/bin/sh
# Local consultant test server with explicitly enabled BP directory access.
set -eu
cd "$(dirname "$0")/.."
exec .venv/bin/python -m sap_fica_mcp.clients.live \
  --role FICA_CONSULTANT \
  --all-accounts \
  --company 1000 \
  --allow-bp-wide-reads \
  --allow-bp-directory-reads \
  "$@"
