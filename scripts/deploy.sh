#!/usr/bin/env bash
# Deploy Ghost on homelab1 using shared MySQL. Never delete Fieldnotes or
# leftover bundled-MySQL volumes.
set -Eeuo pipefail
cd "$(dirname "$0")/.."

if [[ "${1:-}" == *"--volumes"* ]] || [[ "$*" == *"--volumes"* ]]; then
  echo 'Refusing --volumes; Fieldnotes and Ghost data must be kept.' >&2
  exit 1
fi

# DB settings should come from GitHub Actions secrets/variables (passed in the
# Deploy step env). Remember any non-empty MYSQL_* values from the environment
# before loading the host env file, so those values win over the file.
db_env_keys=(MYSQL_HOST MYSQL_PORT MYSQL_DATABASE MYSQL_USER MYSQL_PASSWORD)
declare -A github_db_env=()
for key in "${db_env_keys[@]}"; do
  if [[ -n "${!key:-}" ]]; then
    github_db_env[$key]=${!key}
  fi
done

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
# Temporary fallback: the host env file above filled in any MYSQL_* key that was
# empty or unset in the environment. Re-apply the GitHub-provided values so they
# take precedence. Remove this fallback (and the host env file loading) once the
# MYSQL_* repo secrets and variables exist.
for key in "${!github_db_env[@]}"; do
  printf -v "$key" '%s' "${github_db_env[$key]}"
done
if (( ${#github_db_env[@]} > 0 )); then
  echo "Using GitHub-provided DB settings for: ${!github_db_env[*]}"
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
# First-boot CREATE TABLE on a loaded homelab can take ~1–10s each.
export GHOST_BOOT_TIMEOUT="${GHOST_BOOT_TIMEOUT:-1200}"
export GHOST_BOOT_START_PERIOD="${GHOST_BOOT_START_PERIOD:-${GHOST_BOOT_TIMEOUT}s}"
compose=(docker compose -f compose.production.yaml)
if [[ -n "${MAIL_HOST:-}" ]]; then
  compose+=( -f compose.mail.yaml )
  # Presence only; never print credential values.
  for mail_var in MAIL_USER MAIL_PASS; do
    if [[ -z "${!mail_var:-}" ]]; then
      echo "Warning: MAIL_HOST is set but ${mail_var} is empty; Ghost SMTP authentication will fail." >&2
    fi
  done
else
  echo 'MAIL_HOST is not set; deploying without the SMTP overlay.'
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

ghost_db_query() {
  local sql=$1
  if docker inspect mysql >/dev/null 2>&1; then
    docker exec -e MYSQL_PWD="$MYSQL_PASSWORD" mysql \
      mysql --protocol=tcp -h127.0.0.1 -N --silent -u"$MYSQL_USER" "$MYSQL_DATABASE" -e "$sql"
  else
    docker rm -f personal-blog-db-query >/dev/null 2>&1 || true
    docker run --name personal-blog-db-query --network shared-db \
      -e MYSQL_PWD="$MYSQL_PASSWORD" \
      mysql:8.4 \
      mysql --protocol=tcp -h"$MYSQL_HOST" -P"$MYSQL_PORT" -N --silent -u"$MYSQL_USER" "$MYSQL_DATABASE" -e "$sql"
    local st=$?
    docker rm -f personal-blog-db-query >/dev/null 2>&1 || true
    return "$st"
  fi
}

trim_int() {
  local v=$1
  v=${v//$'\r'/}
  v=${v//$'\n'/}
  v=${v// /}
  printf '%s' "${v:-0}"
}

refuse_half_initialized_ghost_db() {
  echo "Checking shared MySQL database ${MYSQL_DATABASE} on ${MYSQL_HOST} before starting Ghost."
  set +e
  local n_tables has_lock has_mig has_redirects locked
  n_tables=$(ghost_db_query "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'")
  local qst=$?
  set -e
  if [[ "$qst" -ne 0 ]]; then
    echo "Could not query shared MySQL database ${MYSQL_DATABASE} on ${MYSQL_HOST}. Reset is not attempted." >&2
    return 1
  fi
  n_tables=$(trim_int "$n_tables")
  if [[ "$n_tables" -eq 0 ]]; then
    echo 'Shared ghost database is empty; Ghost may run first-boot migrations.'
    return 0
  fi
  set +e
  has_lock=$(ghost_db_query "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'migrations_lock'")
  has_mig=$(ghost_db_query "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'migrations'")
  has_redirects=$(ghost_db_query "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'redirects'")
  locked=0
  has_lock=$(trim_int "$has_lock")
  has_mig=$(trim_int "$has_mig")
  has_redirects=$(trim_int "$has_redirects")
  if [[ "$has_lock" -eq 1 ]]; then
    locked=$(ghost_db_query "SELECT IFNULL(MAX(locked), 0) FROM migrations_lock")
    locked=$(trim_int "$locked")
  fi
  set -e
  local reason=""
  if [[ "$locked" != "0" ]]; then
    reason="knex migrations_lock is held (locked=${locked})"
  elif [[ "$has_lock" -ne 1 || "$has_mig" -ne 1 ]]; then
    reason="tables exist but knex migrations tables are missing"
  elif [[ "$has_redirects" -ne 1 ]]; then
    reason="tables exist but first-boot schema is incomplete (missing redirects)"
  fi
  if [[ -n "$reason" ]]; then
    echo "Shared Ghost database '${MYSQL_DATABASE}' looks half-initialized: ${reason}." >&2
    echo "Found ${n_tables} tables. Deploy will not start Ghost (Ghost would hit MigrationsAreLockedError or fail mid-schema)." >&2
    echo "Reset the '${MYSQL_DATABASE}' database on shared MySQL, then re-run Deploy. This script will not DROP the database." >&2
    return 1
  fi
  echo "Shared ghost database already has a finished schema (${n_tables} tables); starting Ghost."
}

wait_for_ghost_boot() {
  local deadline=$((SECONDS + GHOST_BOOT_TIMEOUT))
  local cid status exit_code oom logs
  echo "Waiting up to ${GHOST_BOOT_TIMEOUT}s for Ghost first-boot (migrations may be slow on this host)."
  while (( SECONDS < deadline )); do
    cid=$("${compose[@]}" ps --quiet ghost || true)
    if [[ -n "$cid" ]]; then
      status=$(docker inspect -f '{{.State.Status}}' "$cid")
      exit_code=$(docker inspect -f '{{.State.ExitCode}}' "$cid")
      oom=$(docker inspect -f '{{.State.OOMKilled}}' "$cid")
      if [[ "$oom" == "true" ]]; then
        echo 'Ghost container was OOM-killed.' >&2
        return 1
      fi
      if [[ "$status" == "exited" || "$status" == "dead" ]]; then
        echo "Ghost container ${status} with exit code ${exit_code}." >&2
        return 1
      fi
      if curl -fsS -o /dev/null --max-time 5 "${GHOST_VERIFY_URL%/}/ghost/"; then
        echo 'Ghost admin URL is responding.'
        return 0
      fi
      logs=$("${compose[@]}" logs --no-color --tail 40 ghost 2>/dev/null || true)
      if echo "$logs" | grep -Eiq 'Creating table|requires initialisation|Running migration|Migrating'; then
        echo "Ghost still migrating (elapsed ${SECONDS}s)..."
      elif [[ "$status" == "running" || "$status" == "created" ]]; then
        echo "Ghost container ${status} (elapsed ${SECONDS}s)..."
      fi
    fi
    sleep 5
  done
  echo "Ghost did not become ready within ${GHOST_BOOT_TIMEOUT}s." >&2
  return 1
}

stop_fieldnotes
stop_bundled_db
trap rollback ERR
refuse_half_initialized_ghost_db
"${compose[@]}" up -d
ghost=$("${compose[@]}" ps --quiet ghost)
[[ -n "$ghost" ]]
wait_for_ghost_boot
curl -fsS -o /dev/null "${GHOST_VERIFY_URL%/}/"
trap - ERR
"${compose[@]}" ps
printf 'Deployed Ghost at %s (host port %s) using shared MySQL %s:%s/%s. Fieldnotes and bundled MySQL volumes were not removed.\n' \
  "$GHOST_URL" "$BLOG_PORT" "$MYSQL_HOST" "$MYSQL_PORT" "$MYSQL_DATABASE"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '## Ghost deployment\n\n- Public URL: %s\n- Host port: %s\n- MySQL: shared `%s:%s` database `%s`\n- Fieldnotes volumes preserved: `personal-blog-data`, `personal-blog-config`\n- Unused bundled MySQL volume preserved: `personal-blog-ghost-mysql`\n- Ghost content volume: `personal-blog-ghost-content`\n' \
    "$GHOST_URL" "$BLOG_PORT" "$MYSQL_HOST" "$MYSQL_PORT" "$MYSQL_DATABASE" >> "$GITHUB_STEP_SUMMARY"
fi
