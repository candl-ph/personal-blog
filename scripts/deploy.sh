#!/usr/bin/env bash
# Deploy Ghost+MySQL on homelab1. Never delete Fieldnotes SQLite volumes.
set -Eeuo pipefail
cd "$(dirname "$0")/.."

if [[ "${1:-}" == *"--volumes"* ]] || [[ "$*" == *"--volumes"* ]]; then
  echo 'Refusing --volumes; Fieldnotes and Ghost data must be kept.' >&2
  exit 1
fi

export GHOST_URL="${GHOST_URL:-https://blog.christiquis.pw}"
export BLOG_BIND_ADDRESS="${BLOG_BIND_ADDRESS:-0.0.0.0}"
export BLOG_PORT="${BLOG_PORT:-9106}"
export MYSQL_DATABASE="${MYSQL_DATABASE:-ghost}"
export MYSQL_USER="${MYSQL_USER:-ghost}"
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

docker volume create --label app=personal-blog --label role=ghost-secrets personal-blog-ghost-secrets >/dev/null

write_secret() {
  local name=$1
  docker run --rm --network none -v personal-blog-ghost-secrets:/secrets alpine:3.21 \
    sh -c "umask 077
      if [ ! -s /secrets/$name ]; then
        tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32 > /secrets/$name
      fi"
}

read_secret() {
  local name=$1
  docker run --rm --network none -v personal-blog-ghost-secrets:/secrets alpine:3.21 cat "/secrets/$name"
}

if [[ -z "${MYSQL_ROOT_PASSWORD:-}" ]]; then
  write_secret mysql-root-password
  MYSQL_ROOT_PASSWORD=$(read_secret mysql-root-password)
fi
if [[ -z "${MYSQL_PASSWORD:-}" ]]; then
  write_secret mysql-password
  MYSQL_PASSWORD=$(read_secret mysql-password)
fi
export MYSQL_ROOT_PASSWORD MYSQL_PASSWORD

"${compose[@]}" config --quiet

fieldnotes_web=$(docker ps -aq --filter name=personal-blog-web-1 || true)
fieldnotes_publisher=$(docker ps -aq --filter name=personal-blog-publisher-1 || true)
stop_fieldnotes() {
  if [[ -n "$fieldnotes_web" ]] || [[ -n "$fieldnotes_publisher" ]]; then
    echo 'Stopping Fieldnotes containers so port 9106 can serve Ghost. Volumes are left in place.'
    docker stop --time 20 personal-blog-web-1 personal-blog-publisher-1 >/dev/null 2>&1 || true
  fi
}

rollback() {
  result=$?
  trap - ERR
  echo 'Ghost deploy failed; attempting to restart Fieldnotes containers without deleting volumes.' >&2
  echo '--- personal-blog db logs ---' >&2
  "${compose[@]}" logs --no-color --tail 150 db >&2 || true
  echo '--- personal-blog ghost logs ---' >&2
  "${compose[@]}" logs --no-color --tail 150 ghost >&2 || true
  docker inspect --format '{{.Name}} {{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{end}}' personal-blog-db-1 personal-blog-ghost-1 >&2 || true
  if [[ -n "$fieldnotes_web" ]] || [[ -n "$fieldnotes_publisher" ]]; then
    docker start personal-blog-web-1 personal-blog-publisher-1 >/dev/null 2>&1 || true
  fi
  exit "$result"
}

stop_fieldnotes
trap rollback ERR
"${compose[@]}" up -d db --wait --wait-timeout 360
# A previous Deploy that killed Ghost mid-boot leaves knex migrations_lock held.
# Ghost is not running yet, so releasing it is safe.
set +e
"${compose[@]}" exec -T db mysql --protocol=tcp -h127.0.0.1 -uroot --silent "${MYSQL_DATABASE}" \
  -e "UPDATE migrations_lock SET locked = 0;"
unlock_status=$?
set -e
if [[ "$unlock_status" -eq 0 ]]; then
  echo 'Released leftover Ghost knex migration lock if one was held.'
else
  echo 'No migrations_lock table yet (first Ghost boot) or unlock skipped.'
fi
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
printf 'Deployed Ghost at %s (host port %s). Fieldnotes volumes were not removed.\n' "$GHOST_URL" "$BLOG_PORT"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '## Ghost deployment\n\n- Public URL: %s\n- Host port: %s\n- Fieldnotes volumes preserved: `personal-blog-data`, `personal-blog-config`\n- Ghost volumes: `personal-blog-ghost-mysql`, `personal-blog-ghost-content`\n' \
    "$GHOST_URL" "$BLOG_PORT" >> "$GITHUB_STEP_SUMMARY"
fi
