#!/bin/bash
# Deploy the Grafana dashboard to a server over SSH.
#
# Usage: grafana/deploy.sh user@host [--https]
#
# Copies grafana/ (including .env) to ~/clang-tidy-metrics-grafana on the server
# and (re)starts it with docker compose. --https also starts Caddy with automatic
# TLS for GRAFANA_DOMAIN. The server needs Docker Engine with the compose plugin:
# https://docs.docker.com/engine/install/ubuntu/
set -euo pipefail
cd "$(dirname "$0")"

if [[ $# -lt 1 ]]; then
  echo "usage: $0 user@host [--https]" >&2
  exit 1
fi
HOST=$1
REMOTE_DIR=${REMOTE_DIR:-clang-tidy-metrics-grafana}
PROFILE=""
if [[ ${2:-} == --https ]]; then
  PROFILE="--profile https"
  if ! grep -q '^GRAFANA_DOMAIN=' .env 2>/dev/null; then
    echo "error: --https needs GRAFANA_DOMAIN in grafana/.env" >&2
    exit 1
  fi
fi

if [[ ! -f .env ]]; then
  echo "error: create grafana/.env from grafana/.env.example first" >&2
  exit 1
fi

if ! ssh "$HOST" 'docker compose version' >/dev/null 2>&1; then
  echo "error: 'docker compose' is not available on $HOST." >&2
  echo "Install Docker Engine: https://docs.docker.com/engine/install/ubuntu/" >&2
  echo "and add your user to the docker group: sudo usermod -aG docker \$USER" >&2
  exit 1
fi

# REMOTE_DIR and PROFILE expand locally on purpose.
# shellcheck disable=SC2029
ssh "$HOST" "mkdir -p $REMOTE_DIR"
rsync -az --delete --exclude make_dashboard.py --exclude deploy.sh ./ "$HOST:$REMOTE_DIR/"
# shellcheck disable=SC2029
ssh "$HOST" "cd $REMOTE_DIR && chmod 600 .env && docker compose $PROFILE pull --quiet && docker compose $PROFILE up -d --remove-orphans"
echo "Deployed. Grafana listens on the server's GRAFANA_BIND:GRAFANA_PORT (127.0.0.1:3000 by default)."
echo "Without --https, open it through an SSH tunnel: ssh -L 3000:localhost:3000 $HOST"
