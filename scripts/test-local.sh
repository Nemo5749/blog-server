#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

docker compose --project-directory "$PWD" -p team-blog-preview -f - up --build -d --wait <<'YAML'
services:
  blog:
    build: .
    image: team-blog:local
    container_name: team-blog-local
    restart: unless-stopped
    ports:
      - "127.0.0.1:8080:80"
    mem_limit: 256m
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1/rss.xml"]
      interval: 5s
      timeout: 3s
      retries: 6
YAML

printf '%s\n' '博客预览已就绪：http://localhost:8080/'
