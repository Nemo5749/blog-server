#!/usr/bin/env bash
# Invoked over SSH by deploy.yml with a short-lived GHCR read token on stdin.
set -euo pipefail
cd "$(dirname "$0")"
release=$(pwd -P)
root=$(dirname "$release")
previous=$(readlink -f "$root/current" 2>/dev/null || true)
export COMPOSE_PROJECT_NAME=team-blog
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -r -- "$DOCKER_CONFIG"' EXIT

VERIFY_TIMEOUT="${DEPLOY_VERIFY_TIMEOUT:-45}"
VERIFY_RETRIES="${DEPLOY_VERIFY_RETRIES:-5}"
VERIFY_RETRY_SLEEP="${DEPLOY_VERIFY_RETRY_SLEEP:-3}"
RESOLVE_IP="${DEPLOY_VERIFY_RESOLVE_IP:-127.0.0.1}"

gateway_config_dest() {
    local sha=$1
    printf '%s/gateway-config/%s/Gateway.Caddyfile' "$root" "$sha"
}

install_gateway_config() {
    local src=$1
    local sha dest dir
    [[ -f "$src" ]] || { echo "Missing gateway config: $src" >&2; exit 1; }
    if command -v sha256sum >/dev/null 2>&1; then
        sha=$(sha256sum "$src" | awk '{print $1}')
    else
        sha=$(shasum -a 256 "$src" | awk '{print $1}')
    fi
    dest=$(gateway_config_dest "$sha")
    if [[ ! -f "$dest" ]]; then
        dir=$(dirname "$dest")
        mkdir -p -m 755 "$dir"
        cp -f "$src" "$dest"
        chmod 644 "$dest"
    fi
    printf '%s' "$dest"
}

update_env_gateway_config() {
    local path=$1
    local tmp
    tmp=$(mktemp)
    if [[ -f .env ]]; then
        grep -v '^GATEWAY_CONFIG=' .env > "$tmp" || true
    fi
    printf 'GATEWAY_CONFIG=%s\n' "$path" >> "$tmp"
    mv -f "$tmp" .env
}

read_env_var() {
    local name=$1
    local file=${2:-.env}
    [[ -f "$file" ]] || return 1
    local line
    line=$(grep -E "^${name}=" "$file" | tail -n 1 || true)
    [[ -n "$line" ]] || return 1
    printf '%s' "${line#*=}"
}

remove_release_gateway() {
    docker compose stop gateway 2>/dev/null || true
    docker compose rm -sf gateway 2>/dev/null || true
}

previous_is_legacy_release() {
    local prev=${1:-$previous}
    [[ -n "$prev" && -d "$prev" ]] || return 1
    [[ ! -f "$prev/Gateway.Caddyfile" ]] || return 1
    if [[ -f "$prev/docker-compose.yml" ]] && grep -Fq '  gateway:' "$prev/docker-compose.yml"; then
        return 1
    fi
    [[ -f "$prev/docker-compose.yml" ]]
}

rollback_to_previous() {
    local reason=${1:-deploy failed}
    echo "Rolling back: $reason" >&2
    if previous_is_legacy_release; then
        remove_release_gateway
    fi
    if [[ -n "$previous" && -d "$previous" ]]; then
        (
            cd "$previous"
            docker compose -p team-blog up -d --wait
        )
    fi
}

curl_common_args() {
    printf '%s\n' --noproxy '*' --connect-timeout 5 --max-time "$VERIFY_TIMEOUT"
}

verify_gateway_https_once() {
    local domain=$1
    local failures=0
    local resolve=(--resolve "$domain:443:$RESOLVE_IP")
    local curl_base=()
    while IFS= read -r arg; do curl_base+=("$arg"); done < <(curl_common_args)

    local headers
    headers=$(curl -sSI "${curl_base[@]}" "${resolve[@]}" "https://$domain/" 2>/dev/null || true)
    if [[ -z "$headers" ]]; then
        return 1
    fi
    local status
    status=$(printf '%s\n' "$headers" | awk 'NR==1 {gsub(/\r$/, "", $2); print $2}')
    if [[ "$status" != "200" && "$status" != "301" && "$status" != "308" ]]; then
        failures=$((failures + 1))
    fi
    if ! printf '%s\n' "$headers" | tr -d '\r' | awk 'tolower($0) ~ /^strict-transport-security:/ {found=1} END {exit !found}'; then
        failures=$((failures + 1))
    fi

    local home_code
    home_code=$(curl -sS -o /dev/null "${curl_base[@]}" \
        "${resolve[@]}" -w '%{http_code}' "https://$domain/" 2>/dev/null || echo '000')
    if [[ "$home_code" != "200" ]]; then
        failures=$((failures + 1))
    fi

    local rss
    rss=$(curl -fsS "${curl_base[@]}" "${resolve[@]}" "https://$domain/rss.xml" 2>/dev/null || true)
    if [[ -z "$rss" || "$rss" != *"<rss"* || "$rss" != *"https://$domain/"* ]]; then
        failures=$((failures + 1))
    fi

    (( failures == 0 ))
}

verify_gateway_https() {
    local domain=$1 attempt
    for (( attempt = 1; attempt <= VERIFY_RETRIES; attempt++ )); do
        if verify_gateway_https_once "$domain"; then
            return 0
        fi
        if (( attempt < VERIFY_RETRIES )); then
            sleep "$VERIFY_RETRY_SLEEP"
        fi
    done
    echo "Local HTTPS verification failed after ${VERIFY_RETRIES} attempt(s)" >&2
    return 1
}

switch_current_release() {
    ln -sfn "$release" "$root/current.next"
    if mv -Tf "$root/current.next" "$root/current" 2>/dev/null; then
        return 0
    fi
    mv -fh "$root/current.next" "$root/current"
}

if ! command -v curl >/dev/null 2>&1; then
    echo "curl is required for gateway HTTPS verification before switching current" >&2
    exit 1
fi

docker login ghcr.io --username "${1:?GitHub actor required}" --password-stdin

if [[ ! -f Gateway.Caddyfile ]]; then
    echo "Gateway.Caddyfile missing in release bundle" >&2
    exit 1
fi

gateway_path=$(install_gateway_config Gateway.Caddyfile)
update_env_gateway_config "$gateway_path"

docker compose config --quiet
docker compose pull

if ! docker compose run --rm --no-deps gateway \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile; then
    echo "Gateway Caddyfile preflight validation failed" >&2
    exit 1
fi

domain=$(read_env_var BLOG_DOMAIN .env || true)
if [[ -z "$domain" ]]; then
    echo "BLOG_DOMAIN missing from .env" >&2
    exit 1
fi

if ! docker compose up -d --wait blog; then
    rollback_to_previous "blog service failed to start"
    exit 1
fi
if ! docker compose up -d --wait gateway; then
    rollback_to_previous "gateway service failed to start"
    exit 1
fi
if ! verify_gateway_https "$domain"; then
    rollback_to_previous "local HTTPS verification failed"
    exit 1
fi

switch_current_release
