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

FIELDNOTES_NET="${FIELDNOTES_NET:-personal-blog_default}"
FIELDNOTES_WEB=personal-blog-web-1
FIELDNOTES_PUBLISHER=personal-blog-publisher-1

stop_fieldnotes() {
  if docker inspect "$FIELDNOTES_WEB" >/dev/null 2>&1 || docker inspect "$FIELDNOTES_PUBLISHER" >/dev/null 2>&1; then
    echo 'Stopping Fieldnotes containers so port 9106 can serve Ghost. Volumes are left in place.'
    docker stop --time 20 "$FIELDNOTES_WEB" "$FIELDNOTES_PUBLISHER" >/dev/null 2>&1 || true
  fi
}

stop_bundled_db() {
  if docker inspect personal-blog-db-1 >/dev/null 2>&1; then
    echo 'Stopping leftover bundled personal-blog-db-1. Volume personal-blog-ghost-mysql is left in place.'
    docker stop --time 20 personal-blog-db-1 >/dev/null 2>&1 || true
    docker rm personal-blog-db-1 >/dev/null 2>&1 || true
  fi
}

ensure_fieldnotes_network() {
  docker network inspect "$FIELDNOTES_NET" >/dev/null 2>&1 || docker network create "$FIELDNOTES_NET"
  local c
  for c in "$FIELDNOTES_WEB" "$FIELDNOTES_PUBLISHER"; do
    docker inspect "$c" >/dev/null 2>&1 || continue
    docker network connect "$FIELDNOTES_NET" "$c" >/dev/null 2>&1 || true
  done
}

republish_fieldnotes_web() {
  docker inspect "$FIELDNOTES_WEB" >/dev/null 2>&1 || return 1
  local published
  published=$(docker port "$FIELDNOTES_WEB" 8080 2>/dev/null || true)
  if echo "$published" | grep -q ":${BLOG_PORT}"; then
    return 0
  fi
  echo "Fieldnotes ${FIELDNOTES_WEB} is not publishing host port ${BLOG_PORT}; recreating it with ${BLOG_BIND_ADDRESS}:${BLOG_PORT}:8080." >&2
  local old="${FIELDNOTES_WEB}-pre-rollback"
  docker rm -f "$old" >/dev/null 2>&1 || true
  docker stop --time 20 "$FIELDNOTES_WEB" >/dev/null 2>&1 || true
  docker rename "$FIELDNOTES_WEB" "$old"
  local image user
  image=$(docker inspect -f '{{.Config.Image}}' "$old")
  user=$(docker inspect -f '{{.Config.User}}' "$old")
  local env_args=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && env_args+=(-e "$line")
  done < <(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$old")
  local create=(
    docker create
    --name "$FIELDNOTES_WEB"
    --network "$FIELDNOTES_NET"
    -p "${BLOG_BIND_ADDRESS}:${BLOG_PORT}:8080"
    --restart unless-stopped
    --volumes-from "$old"
    --security-opt no-new-privileges:true
  )
  [[ -n "$user" ]] && create+=(--user "$user")
  create+=("${env_args[@]}" "$image")
  if ! "${create[@]}"; then
    docker rename "$old" "$FIELDNOTES_WEB" >/dev/null 2>&1 || true
    echo "Failed to recreate ${FIELDNOTES_WEB} with port ${BLOG_PORT}." >&2
    return 1
  fi
  docker rm "$old" >/dev/null 2>&1 || true
}

verify_fieldnotes_http() {
  local code="" attempt
  for attempt in $(seq 1 30); do
    code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:${BLOG_PORT}/" || true)
    if [[ "$code" == "200" ]]; then
      echo "Fieldnotes restored: http://127.0.0.1:${BLOG_PORT}/ returned 200." >&2
      return 0
    fi
    sleep 2
  done
  echo "Fieldnotes rollback failed: http://127.0.0.1:${BLOG_PORT}/ returned '${code:-curl-error}', not 200." >&2
  docker inspect --format '{{.Name}} status={{.State.Status}} networks={{json .NetworkSettings.Networks}}' "$FIELDNOTES_WEB" >&2 || true
  docker port "$FIELDNOTES_WEB" >&2 || true
  return 1
}

restore_fieldnotes() {
  echo 'Restoring Fieldnotes onto personal-blog_default with host port 9106.' >&2
  if docker inspect personal-blog-ghost-1 >/dev/null 2>&1; then
    docker update --restart=no personal-blog-ghost-1 >/dev/null 2>&1 || true
    docker stop --time 20 personal-blog-ghost-1 >/dev/null 2>&1 || true
  fi
  if ! docker inspect "$FIELDNOTES_WEB" >/dev/null 2>&1; then
    echo "Fieldnotes rollback failed: ${FIELDNOTES_WEB} does not exist." >&2
    return 1
  fi
  ensure_fieldnotes_network
  docker update --restart=unless-stopped "$FIELDNOTES_WEB" >/dev/null 2>&1 || true
  if docker inspect "$FIELDNOTES_PUBLISHER" >/dev/null 2>&1; then
    docker update --restart=unless-stopped "$FIELDNOTES_PUBLISHER" >/dev/null 2>&1 || true
  fi
  docker start "$FIELDNOTES_WEB"
  if docker inspect "$FIELDNOTES_PUBLISHER" >/dev/null 2>&1; then
    docker start "$FIELDNOTES_PUBLISHER" >/dev/null 2>&1 || true
  fi
  republish_fieldnotes_web
  docker start "$FIELDNOTES_WEB"
  verify_fieldnotes_http
}

rollback() {
  result=$?
  trap - ERR
  echo 'Ghost deploy failed; restoring Fieldnotes without deleting volumes.' >&2
  echo '--- personal-blog ghost logs ---' >&2
  "${compose[@]}" logs --no-color --tail 150 ghost >&2 || true
  docker inspect --format '{{.Name}} {{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{end}}' personal-blog-ghost-1 >&2 || true
  if ! restore_fieldnotes; then
    echo 'ROLLBACK FAILED: Fieldnotes is not serving HTTP 200 on 9106.' >&2
    exit 1
  fi
  exit "$result"
}

release_shared_migration_lock() {
  echo 'Releasing leftover Ghost knex migration lock on the shared ghost database if one is held.'
  set +e
  if docker inspect mysql >/dev/null 2>&1; then
    docker exec -e MYSQL_PWD="$MYSQL_PASSWORD" mysql \
      mysql --protocol=tcp -h127.0.0.1 -u"$MYSQL_USER" --silent "$MYSQL_DATABASE" \
      -e "UPDATE migrations_lock SET locked = 0;"
    status=$?
  else
    docker rm -f personal-blog-unlock >/dev/null 2>&1
    docker run --name personal-blog-unlock --network shared-db \
      -e MYSQL_PWD="$MYSQL_PASSWORD" \
      mysql:8.4 \
      mysql --protocol=tcp -h"$MYSQL_HOST" -P"$MYSQL_PORT" -u"$MYSQL_USER" --silent "$MYSQL_DATABASE" \
      -e "UPDATE migrations_lock SET locked = 0;"
    status=$?
    docker rm -f personal-blog-unlock >/dev/null 2>&1
  fi
  set -e
  if [[ "$status" -eq 0 ]]; then
    echo 'Released leftover Ghost knex migration lock if one was held.'
  else
    echo 'No migrations_lock table yet, or unlock skipped.'
  fi
}

stop_fieldnotes
stop_bundled_db
trap rollback ERR
# A previous Deploy that killed Ghost mid-init leaves knex migrations_lock held.
release_shared_migration_lock
"${compose[@]}" up -d --wait --wait-timeout 900
ghost=$("${compose[@]}" ps --quiet ghost)
[[ -n "$ghost" ]]
ready=false
for attempt in $(seq 1 90); do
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
