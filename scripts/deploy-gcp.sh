#!/usr/bin/env bash
# Invoked over SSH by deploy.yml with a short-lived GHCR read token on stdin.
set -euo pipefail
cd "$(dirname "$0")"
release=$(pwd -P)
root=$(dirname "$release")
export COMPOSE_PROJECT_NAME=team-blog

LOCK_FILE="${HOME:?HOME is required}/.vps-deploy.lock"
LOCK_TIMEOUT="${DEPLOY_LOCK_TIMEOUT:-300}"
VERIFY_TIMEOUT="${DEPLOY_VERIFY_TIMEOUT:-45}"
VERIFY_RETRIES="${DEPLOY_VERIFY_RETRIES:-5}"
VERIFY_RETRY_SLEEP="${DEPLOY_VERIFY_RETRY_SLEEP:-3}"
RESOLVE_IP="${DEPLOY_VERIFY_RESOLVE_IP:-127.0.0.1}"

acquire_deploy_lock() {
    if ! command -v flock >/dev/null 2>&1; then
        echo "flock is required to serialize deployments via $LOCK_FILE" >&2
        exit 1
    fi
    exec 9>>"$LOCK_FILE"
    if ! flock -w "$LOCK_TIMEOUT" 9; then
        echo "Failed to acquire deploy lock $LOCK_FILE within ${LOCK_TIMEOUT}s" >&2
        exit 1
    fi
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

rollback_to_previous() {
    local reason=${1:-deploy failed}
    echo "Rolling back blog service: $reason" >&2
    if [[ -n "$previous" && -d "$previous" ]]; then
        (
            cd "$previous"
            docker compose -p team-blog up -d --no-deps --wait blog
        )
    fi
}

curl_common_args() {
    printf '%s\n' --noproxy '*' --connect-timeout 5 --max-time "$VERIFY_TIMEOUT"
}

verify_public_https_once() {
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

verify_public_https() {
    local domain=$1 attempt
    for (( attempt = 1; attempt <= VERIFY_RETRIES; attempt++ )); do
        if verify_public_https_once "$domain"; then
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
    local next="$root/current.next"
    ln -sfn "$release" "$next" || return 1
    if mv -Tf "$next" "$root/current" 2>/dev/null; then
        return 0
    fi
    if mv -fh "$next" "$root/current" 2>/dev/null; then
        return 0
    fi
    echo "Failed to atomically switch $root/current to $release" >&2
    rm -f "$next" 2>/dev/null || true
    return 1
}

if ! command -v curl >/dev/null 2>&1; then
    echo "curl is required for local HTTPS verification before switching current" >&2
    exit 1
fi

acquire_deploy_lock

previous=$(readlink -f "$root/current" 2>/dev/null || true)

export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -r -- "$DOCKER_CONFIG"' EXIT

docker login ghcr.io --username "${1:?GitHub actor required}" --password-stdin

domain=$(read_env_var BLOG_DOMAIN .env || true)
if [[ -z "$domain" ]]; then
    echo "BLOG_DOMAIN missing from .env" >&2
    exit 1
fi

docker compose -p team-blog config --quiet blog
docker compose -p team-blog pull blog

if ! docker compose -p team-blog up -d --no-deps --wait blog; then
    rollback_to_previous "blog service failed to start"
    exit 1
fi
if ! verify_public_https "$domain"; then
    rollback_to_previous "local HTTPS verification failed"
    exit 1
fi

if ! switch_current_release; then
    rollback_to_previous "failed to switch current release symlink"
    exit 1
fi
