#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
: "${BLOG_IMAGE:?Set BLOG_IMAGE to the checked application image}"
: "${GITHUB_WORKSPACE:=$PWD}"
preview="personal-blog-browser-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-$$}"
cleanup() { docker rm -f "$preview" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker run -d --name "$preview" --no-healthcheck --read-only --tmpfs /tmp \
  -p 127.0.0.1::8787 -e BROWSER_HOST=0.0.0.0 \
  -v "$GITHUB_WORKSPACE/tests:/app/tests:ro" "$BLOG_IMAGE" \
  python tests/preview_server.py >/dev/null
address=$(docker port "$preview" 8787/tcp)
origin="http://$address"
ready=false
for attempt in $(seq 1 60); do
  if curl --connect-timeout 2 --max-time 5 -fsS -o /dev/null "$origin/health"; then ready=true; break; fi
  sleep 1
done
if [[ "$ready" != true ]]; then docker logs "$preview"; exit 1; fi
docker run --rm --network host --user "$(id -u):$(id -g)" \
  -e CI=true -e HOME=/tmp -e BLOG_TEST_BASE_URL="$origin" \
  -v "$GITHUB_WORKSPACE:$GITHUB_WORKSPACE" -w "$GITHUB_WORKSPACE" \
  mcr.microsoft.com/playwright:v1.65.0-noble \
  bash -c 'set -e; npm ci; npm run check:js; npm run test:browser'
