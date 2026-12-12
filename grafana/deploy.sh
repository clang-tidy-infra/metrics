#!/bin/bash
# Deploy the Grafana dashboard and the data to a server over SSH.
#
# Usage: grafana/deploy.sh user@host [--https]
#
# Copies grafana/ and the CSVs in data/git and data/prs to
# ~/clang-tidy-metrics on the server, laid out as in this repository, and
# (re)starts Grafana there with docker compose. Grafana reads the CSVs from
# that copy, so new data shows up as soon as a deploy has copied it.
#
# The server's grafana/.env is never overwritten: it is the only copy of the
# admin password and settings, so edit it on the server. The first deploy, when
# the server has no .env yet, uploads grafana/.env once. --https also starts
# Caddy with automatic TLS for GRAFANA_DOMAIN. The server needs Docker Engine
# with the compose plugin: https://docs.docker.com/engine/install/ubuntu/
set -euo pipefail
cd "$(dirname "$0")"

if [[ $# -lt 1 ]]; then
  echo "usage: $0 user@host [--https]" >&2
  exit 1
fi
HOST=$1
REMOTE_DIR=${REMOTE_DIR:-clang-tidy-metrics}
PROFILE=""
if [[ ${2:-} == --https ]]; then
  PROFILE="--profile https"
fi

if ! ssh "$HOST" 'docker compose version' >/dev/null 2>&1; then
  echo "error: 'docker compose' is not available on $HOST." >&2
  echo "Install Docker Engine: https://docs.docker.com/engine/install/ubuntu/" >&2
  echo "and add your user to the docker group: sudo usermod -aG docker \$USER" >&2
  exit 1
fi

# REMOTE_DIR and PROFILE expand locally on purpose.
# shellcheck disable=SC2029
ssh "$HOST" "mkdir -p $REMOTE_DIR/grafana $REMOTE_DIR/data"
# shellcheck disable=SC2029
if ! ssh "$HOST" "test -f $REMOTE_DIR/grafana/.env"; then
  if [[ ! -f .env ]]; then
    echo "error: $HOST has no $REMOTE_DIR/grafana/.env yet. Create grafana/.env" >&2
    echo "from grafana/.env.example and run again; the first deploy uploads it." >&2
    exit 1
  fi
  # shellcheck disable=SC2029
  ssh "$HOST" "umask 077 && cat > $REMOTE_DIR/grafana/.env" <.env
  echo "Uploaded grafana/.env to $HOST:$REMOTE_DIR/grafana/.env."
fi
# shellcheck disable=SC2029
if [[ -n $PROFILE ]] && ! ssh "$HOST" "grep -q '^GRAFANA_DOMAIN=' $REMOTE_DIR/grafana/.env"; then
  echo "error: --https needs GRAFANA_DOMAIN in $HOST:$REMOTE_DIR/grafana/.env" >&2
  exit 1
fi

# Excluded files are also safe from --delete, so the server's .env stays.
rsync -az --delete --exclude .env --exclude __pycache__ \
  --exclude make_dashboard.py --exclude deploy.sh ./ "$HOST:$REMOTE_DIR/grafana/"
# Only what the dashboard reads; data/cache and data/raw stay here.
rsync -az --delete ../data/git ../data/prs "$HOST:$REMOTE_DIR/data/"
# shellcheck disable=SC2029
ssh "$HOST" "cd $REMOTE_DIR/grafana && docker compose $PROFILE pull --quiet && docker compose $PROFILE up -d --remove-orphans"
echo "Deployed to $HOST:$REMOTE_DIR."
