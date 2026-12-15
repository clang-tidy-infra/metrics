#!/bin/bash
# Remote half of setup_https.sh. Run in its private staging directory.
set -euo pipefail
umask 077
stage=$PWD
edge=$HOME/spredy
metrics=$HOME/clang-tidy-metrics
env_file=$metrics/grafana/.env
config=$stage/scripts/https
mode=${1:-}

fail() {
  echo "$*" >&2
  exit 1
}

[[ $mode == --check || $mode == --apply ]] || fail "Use scripts/setup_https.sh"
[[ -s $edge/compose.yaml && -s $edge/Caddyfile ]] || fail "Deploy Spredy first."

# Never displace another service's existing override or custom routes.
files=(compose.override.yaml edge/Caddyfile edge/metrics.caddy gateway/Caddyfile gateway/compose.yaml)
destination() {
  case "$1" in
    gateway/*) echo "$metrics/https/${1#gateway/}" ;;
    *) echo "$edge/$1" ;;
  esac
}
for file in "${files[@]}"; do
  target=$(destination "$file")
  if [[ -e $target || $mode == --check ]]; then
    cmp -s "$config/$file" "$target" || fail "Missing or different configuration: $target"
  fi
done

# Keep the admin password, anonymous access policy and all unrelated settings.
if [[ -f $env_file ]]; then
  cp "$env_file" grafana/.env
elif [[ $mode == --check ]]; then
  fail "Missing $env_file"
else
  password=$(openssl rand -hex 32)
  printf 'GRAFANA_ADMIN_PASSWORD=%s\n' "$password" > grafana/.env
fi
if [[ $mode == --check ]]; then
  while IFS= read -r setting; do
    grep -Fxq "$setting" grafana/.env || fail "Unexpected ${setting%%=*} in $env_file"
  done < "$config/settings.env"
else
  # Replace only keys owned by this setup, leaving comments intact.
  awk -F= '
    NR == FNR { managed[$1] = 1; next }
    { key = $1; sub(/^[[:space:]]*(export[[:space:]]+)?/, "", key); sub(/[[:space:]]+$/, "", key) }
    !(key in managed)
  ' "$config/settings.env" grafana/.env > grafana/.env.new
  cat "$config/settings.env" >> grafana/.env.new
  mv grafana/.env.new grafana/.env
fi

# Validate the candidate files before changing either project.
ln -s "$config/gateway" https
(cd grafana && docker compose config -q)
(cd "$edge" && docker compose -f compose.yaml -f "$config/compose.override.yaml" config -q)
validate_caddy() {
  if ! docker run --rm --network none "$@" caddy:2 caddy validate \
    --config /etc/caddy/Caddyfile >validate.log 2>&1; then
    cat validate.log >&2
    fail "Caddy validation failed"
  fi
}
validate_caddy -v "$config/gateway/Caddyfile:/etc/caddy/Caddyfile:ro"
validate_caddy -v "$config/edge/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -v "$config/edge/metrics.caddy:/etc/caddy/metrics.caddy:ro" \
  -v "$edge/Caddyfile:/etc/caddy/spredy.caddy:ro"

if docker network inspect metrics-ingress >/dev/null 2>&1; then
  [[ $(docker network inspect -f '{{.Driver}} {{.Internal}}' metrics-ingress) == "bridge true" ]] ||
    fail "metrics-ingress must be an internal bridge"
elif [[ $mode == --check ]]; then
  fail "Missing metrics-ingress network"
else
  docker network create --internal metrics-ingress
fi

if [[ $mode == --check ]]; then
  (cd "$metrics/grafana" && docker compose config -q)
  (cd "$edge" && docker compose config -q)
  echo "Shared HTTPS configuration matches the repository."
  exit 0
fi

mkdir -p "$metrics/grafana" "$metrics/https" "$edge/edge"
for file in "${files[@]}"; do
  target=$(destination "$file")
  if [[ ! -e $target ]]; then
    install -m 644 "$config/$file" "$target"
  fi
done
if ! cmp -s grafana/.env "$env_file"; then
  if [[ -f $env_file ]]; then
    backup=$(mktemp "$metrics/.env.backup.XXXXXXXX")
    cp "$env_file" "$backup"
    echo "Saved previous Grafana settings to $backup"
  fi
  install -m 600 grafana/.env "$env_file"
fi
