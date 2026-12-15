#!/bin/bash
# Restore the production HTTPS setup on a host already running Spredy.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ $# -lt 1 || $# -gt 2 || ($# == 2 && $2 != --check) ]]; then
  echo "usage: $0 user@host [--check]" >&2
  exit 1
fi
host=$1
mode=--apply
if [[ $# == 2 ]]; then
  mode=--check
fi
if [[ ${REMOTE_DIR:-clang-tidy-metrics} != clang-tidy-metrics ]]; then
  echo "Shared HTTPS requires the default REMOTE_DIR." >&2
  exit 1
fi

# Stage only the public configuration, never the local Grafana credentials.
# shellcheck disable=SC2029
tar -cf - grafana/docker-compose.yaml scripts/configure_https.sh \
  scripts/https/{compose.override.yaml,settings.env} \
  scripts/https/edge/{Caddyfile,metrics.caddy} \
  scripts/https/gateway/{Caddyfile,compose.yaml} |
  ssh "$host" "set -eu
    stage=\$(mktemp -d)
    trap 'rm -rf -- \"\$stage\"' EXIT
    cd \"\$stage\"
    tar -xf -
    bash scripts/configure_https.sh $mode"

if [[ $mode == --check ]]; then
  exit 0
fi

grafana/deploy.sh "$host"
# Start routing only after the internal gateway is up. Leave the web app alone.
ssh "$host" 'cd spredy && docker compose up -d --no-deps caddy'
