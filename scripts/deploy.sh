#!/usr/bin/env bash
# Deploy Ghost on homelab1 using shared MySQL. Never delete Fieldnotes or
# leftover bundled-MySQL volumes.
set -Eeuo pipefail
cd "$(dirname "$0")/.."

if [[ "${1:-}" == *"--volumes"* ]] || [[ "$*" == *"--volumes"* ]]; then
  echo 'Refusing --volumes; Fieldnotes and Ghost data must be kept.' >&2
  exit 1
fi

GHOST_DB_ENV="${GHOST_DB_ENV:-/home/bst/infra/personal-blog/ghost-db.env}"
if [[ -f "$GHOST_DB_ENV" && -r "$GHOST_DB_ENV" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$GHOST_DB_ENV"
  set +a
else
  echo "Ghost DB env file is missing or unreadable: $GHOST_DB_ENV" >&2
  echo "uid=$(id -u) user=$(id -un) groups=$(id -Gn)" >&2
  dir=$GHOST_DB_ENV
  for _ in 1 2 3; do
    dir=$(dirname "$dir")
    ls -ld "$dir" >&2 || echo "cannot list $dir" >&2
  done
  if [[ -e "$GHOST_DB_ENV" ]]; then
    ls -l "$GHOST_DB_ENV" >&2 || echo "exists but cannot stat $GHOST_DB_ENV" >&2
  else
    echo "path does not exist, or a parent directory is not searchable by this user" >&2
  fi
  if [[ -z "${MYSQL_HOST:-}" || -z "${MYSQL_PASSWORD:-}" ]]; then
    echo 'Expected MYSQL_HOST, MYSQL_PORT, MYSQL_DATABASE, MYSQL_USER, MYSQL_PASSWORD in that file (mode 640, readable by the Deploy runner) or already exported in the runner environment.' >&2
    exit 1
  fi
  echo 'Using MYSQL_* from the process environment because the env file could not be read.' >&2
fi
: "${MYSQL_HOST:?MYSQL_HOST must be set in $GHOST_DB_ENV or the runner environment}"
: "${MYSQL_PASSWORD:?MYSQL_PASSWORD must be set in $GHOST_DB_ENV or the runner environment}"
export MYSQL_HOST
export MYSQL_PORT="${MYSQL_PORT:-3306}"
export MYSQL_DATABASE="${MYSQL_DATABASE:-ghost}"
export MYSQL_USER="${MYSQL_USER:-ghost}"
export MYSQL_PASSWORD

export GHOST_URL="${GHOST_URL:-https://blog.christiquis.pw}"
export BLOG_BIND_ADDRESS="${BLOG_BIND_ADDRESS:-0.0.0.0}"
export BLOG_PORT="${BLOG_PORT:-9106}"
export GHOST_VERIFY_URL="${GHOST_VERIFY_URL:-http://127.0.0.1:${BLOG_PORT}}"
compose=(docker compose -f compose.production.yaml)
if [[ -n "${MAIL_HOST:-}" ]]; then
  compose+=( -f compose.mail.yaml )
fi

FIELDNOTES_VOLUMES=(personal-blog-data personal-blog-config)
for volume in "${FIELDNOTES_VOLUMES[@]}"; do
  if docker volume inspect "$volume" >/dev/null 2>&1; then
    printf 'Keeping Fieldnotes backup volume %s (not mounted by Ghost).\n' "$volume"
  fi
done
if docker volume inspect personal-blog-ghost-mysql >/dev/null 2>&1; then
  echo 'Keeping unused bundled MySQL volume personal-blog-ghost-mysql (not mounted, not deleted).'
fi

"${compose[@]}" config --quiet

fieldnotes_web=$(docker ps -aq --filter name=personal-blog-web-1 || true)
fieldnotes_publisher=$(docker ps -aq --filter name=personal-blog-publisher-1 || true)
stop_fieldnotes() {
  if [[ -n "$fieldnotes_web" ]] || [[ -n "$fieldnotes_publisher" ]]; then
    echo 'Stopping Fieldnotes containers so port 9106 can serve Ghost. Volumes are left in place.'
    docker stop --time 20 personal-blog-web-1 personal-blog-publisher-1 >/dev/null 2>&1 || true
  fi
}

stop_bundled_db() {
  if docker inspect personal-blog-db-1 >/dev/null 2>&1; then
    echo 'Stopping leftover bundled personal-blog-db-1. Volume personal-blog-ghost-mysql is left in place.'
    docker stop --time 20 personal-blog-db-1 >/dev/null 2>&1 || true
    docker rm personal-blog-db-1 >/dev/null 2>&1 || true
  fi
}

rollback() {
  result=$?
  trap - ERR
  echo 'Ghost deploy failed; attempting to restart Fieldnotes containers without deleting volumes.' >&2
  echo '--- personal-blog ghost logs ---' >&2
  "${compose[@]}" logs --no-color --tail 150 ghost >&2 || true
  docker inspect --format '{{.Name}} {{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{end}}' personal-blog-ghost-1 >&2 || true
  if [[ -n "$fieldnotes_web" ]] || [[ -n "$fieldnotes_publisher" ]]; then
    docker start personal-blog-web-1 personal-blog-publisher-1 >/dev/null 2>&1 || true
  fi
  exit "$result"
}

stop_fieldnotes
stop_bundled_db
trap rollback ERR
# Shared ghost database is fresh; knex migrations_lock is not expected.
"${compose[@]}" up -d --wait --wait-timeout 480
ghost=$("${compose[@]}" ps --quiet ghost)
[[ -n "$ghost" ]]
ready=false
for attempt in $(seq 1 60); do
  if curl -fsS -o /dev/null "${GHOST_VERIFY_URL%/}/ghost/"; then ready=true; break; fi
  sleep 3
done
[[ "$ready" == true ]]
curl -fsS -o /dev/null "${GHOST_VERIFY_URL%/}/"
trap - ERR
"${compose[@]}" ps
printf 'Deployed Ghost at %s (host port %s) using shared MySQL %s:%s/%s. Fieldnotes and bundled MySQL volumes were not removed.\n' \
  "$GHOST_URL" "$BLOG_PORT" "$MYSQL_HOST" "$MYSQL_PORT" "$MYSQL_DATABASE"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '## Ghost deployment\n\n- Public URL: %s\n- Host port: %s\n- MySQL: shared `%s:%s` database `%s`\n- Fieldnotes volumes preserved: `personal-blog-data`, `personal-blog-config`\n- Unused bundled MySQL volume preserved: `personal-blog-ghost-mysql`\n- Ghost content volume: `personal-blog-ghost-content`\n' \
    "$GHOST_URL" "$BLOG_PORT" "$MYSQL_HOST" "$MYSQL_PORT" "$MYSQL_DATABASE" >> "$GITHUB_STEP_SUMMARY"
fi
