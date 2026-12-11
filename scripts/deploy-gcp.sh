#!/usr/bin/env bash
# Invoked over SSH by deploy.yml with a short-lived GHCR read token on stdin.
set -euo pipefail
cd "$(dirname "$0")"
release=$(pwd -P)
root=$(dirname "$release")
previous=$(readlink -f "$root/current" || true)
export COMPOSE_PROJECT_NAME=team-blog
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -r -- "$DOCKER_CONFIG"' EXIT

docker login ghcr.io --username "${1:?GitHub actor required}" --password-stdin
docker compose config --quiet
docker compose pull
if ! docker compose up -d --wait; then
    if [[ -f "$previous/docker-compose.yml" ]]; then
        (cd "$previous" && docker compose up -d --wait)
    fi
    exit 1
fi
ln -sfn "$release" "$root/current.next"
mv -Tf "$root/current.next" "$root/current"
docker image prune -f
