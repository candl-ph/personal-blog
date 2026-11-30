#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."

: "${BLOG_IMAGE:?Set BLOG_IMAGE to personal-blog:<full validated commit SHA>}"
if [[ ! "$BLOG_IMAGE" =~ ^personal-blog:[a-f0-9]{40}$ ]]; then
  echo 'Deployment requires a commit-specific personal-blog image.' >&2
  exit 1
fi
export BLOG_IMAGE
export BLOG_BIND_ADDRESS="${BLOG_BIND_ADDRESS:-0.0.0.0}"
export BLOG_PORT="${BLOG_PORT:-9106}"
export BLOG_SITE_URL="${BLOG_SITE_URL:-http://192.168.1.99:${BLOG_PORT}}"
export BLOG_COOKIE_SECURE="${BLOG_COOKIE_SECURE:-false}"
compose=(docker compose -f compose.production.yaml)
"${compose[@]}" config --quiet
revision="${BLOG_IMAGE#personal-blog:}"
actual=$(docker image inspect "$BLOG_IMAGE" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}')
if [[ "$actual" != "$revision" ]]; then
  echo 'Image revision does not match the validated commit.' >&2
  exit 1
fi
previous=$("${compose[@]}" ps --all --quiet web)
previous_image=''
if [[ -n "$previous" ]]; then
  previous_image=$(docker inspect "$previous" --format '{{.Config.Image}}')
  if [[ $(docker inspect "$previous" --format '{{.State.Running}}') == true ]]; then
    backup="/app/var/backups/before-${revision:0:12}-$(date -u +%Y%m%dT%H%M%S)-$$.sqlite3"
    docker exec "$previous" python -m blog backup --output "$backup"
  fi
else
  docker run --rm --network host -e BLOG_BIND_ADDRESS -e BLOG_PORT "$BLOG_IMAGE" \
    python -c 'import os,socket; s=socket.socket(); s.bind((os.environ["BLOG_BIND_ADDRESS"],int(os.environ["BLOG_PORT"]))); s.close(); print("Deployment port is available.")'
fi
docker volume create --label app=personal-blog personal-blog-data >/dev/null
docker volume create --label app=personal-blog personal-blog-config >/dev/null
docker run --rm --network none --read-only --tmpfs /tmp \
  -v personal-blog-config:/run/blog-config -v personal-blog-data:/app/var \
  "$BLOG_IMAGE" python -m blog.runtime init

rollback() {
  result=$?
  trap - ERR
  if [[ -n "$previous_image" ]]; then
    echo 'Deployment failed; attempting to restart the previous image without changing data or secrets.' >&2
    BLOG_IMAGE="$previous_image" "${compose[@]}" up -d --no-build --wait --wait-timeout 180 || true
  fi
  exit "$result"
}
trap rollback ERR
"${compose[@]}" up -d --no-build --wait --wait-timeout 180 --remove-orphans
web=$("${compose[@]}" ps --quiet web)
expected=$(docker image inspect "$BLOG_IMAGE" --format '{{.Id}}')
running=$(docker inspect "$web" --format '{{.Image}}')
[[ "$running" == "$expected" ]]
heartbeat='import os,sqlite3; from datetime import datetime,timezone; db=sqlite3.connect(os.environ["DATABASE_PATH"]); row=db.execute("SELECT last_seen FROM worker_heartbeats WHERE kind=\"disabled\"").fetchone(); db.close(); assert row and (datetime.now(timezone.utc)-datetime.fromisoformat(row[0])).total_seconds()<120; print("Publisher heartbeat verified.")'
ready=false
for attempt in $(seq 1 30); do
  if "${compose[@]}" exec -T publisher python -c "$heartbeat"; then ready=true; break; fi
  sleep 2
done
[[ "$ready" == true ]]
docker run --rm --network host --read-only --tmpfs /tmp \
  -e ADMIN_USERNAME="${BLOG_ADMIN_USERNAME:-bst}" \
  -v personal-blog-config:/run/blog-config:ro "$BLOG_IMAGE" \
  python -m blog.runtime verify --url "$BLOG_SITE_URL"
trap - ERR
"${compose[@]}" ps
printf 'Deployed commit %s at %s\n' "$revision" "$BLOG_SITE_URL"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '## Blog deployment\n\n- Commit: `%s`\n- URL: %s\n- Verified: image revision, public journal, database health, private studio, and publisher heartbeat.\n' \
    "$revision" "$BLOG_SITE_URL" >> "$GITHUB_STEP_SUMMARY"
fi
