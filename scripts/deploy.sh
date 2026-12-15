#!/bin/sh
# Central deploy script.
# Runs with SSH_PRIVATE_KEY loaded. Inputs via environment:
#   DEPLOY_USER, DEPLOY_HOST, DEPLOY_PATH, UPSTREAM_IMAGE_TAG
#   COMPOSE_SOURCE (compose/<app>.yml, uploaded as <DEPLOY_PATH>/docker-compose.yml)
#   REGISTRY_HOST, REGISTRY_PULL_USER, REGISTRY_PULL_PASSWORD (optional)
set -eu

: "${DEPLOY_USER:?DEPLOY_USER is required}"
: "${DEPLOY_HOST:?DEPLOY_HOST is required}"
: "${DEPLOY_PATH:?DEPLOY_PATH is required}"
: "${UPSTREAM_IMAGE_TAG:?UPSTREAM_IMAGE_TAG is required}"
: "${COMPOSE_SOURCE:?COMPOSE_SOURCE is required}"

. scripts/lib/compose-sync.sh

TARGET="${DEPLOY_USER}@${DEPLOY_HOST}"
SSH_OPTS="-o BatchMode=yes -o ConnectTimeout=10"
# Explicit -f so a stray compose.yaml / docker-compose.override.yml on the host is never picked up.
COMPOSE="docker compose -f docker-compose.yml"
IN_DEPLOY_DIR="cd '${DEPLOY_PATH}' && export APP_IMAGE='${UPSTREAM_IMAGE_TAG}' IMAGE_NAME='${UPSTREAM_IMAGE_TAG}'"

# Retry commands that often fail due to intermittent DNS on target hosts.
retry() {
  label="$1"
  shift
  attempt=1
  max=5
  while [ "$attempt" -le "$max" ]; do
    echo "Attempt ${attempt}/${max}: ${label}"
    if "$@"; then
      return 0
    fi
    if [ "$attempt" -eq "$max" ]; then
      echo "ERROR: ${label} failed after ${max} attempts" >&2
      return 1
    fi
    sleep $((attempt * 3))
    attempt=$((attempt + 1))
  done
}

do_registry_login() {
  printf '%s' "$REGISTRY_PULL_PASSWORD" | ssh $SSH_OPTS "$TARGET" \
    "docker login -u '$REGISTRY_PULL_USER' --password-stdin '${REGISTRY_HOST:-<YOUR_REGISTRY_HOST>}'"
}

echo "Target:  ${TARGET}:${DEPLOY_PATH}"
echo "Image:   ${UPSTREAM_IMAGE_TAG}"
echo "Compose: ${COMPOSE_SOURCE}"

if [ -n "${REGISTRY_PULL_USER:-}" ] && [ -n "${REGISTRY_PULL_PASSWORD:-}" ]; then
  echo "== Registry login on target =="
  retry "docker login" do_registry_login
else
  echo "== Registry login skipped (no credentials provided) =="
fi

echo "== Pull image on target =="
retry "docker pull" ssh $SSH_OPTS "$TARGET" "docker pull '${UPSTREAM_IMAGE_TAG}'"

ssh $SSH_OPTS "$TARGET" "mkdir -p '${DEPLOY_PATH}'"

if [ -f .env ]; then
  echo "== Upload .env =="
  scp $SSH_OPTS .env "${TARGET}:${DEPLOY_PATH}/.env"
else
  echo "== No .env to upload =="
fi

sync_compose

echo "== Restart stack =="
ssh $SSH_OPTS "$TARGET" \
  "${IN_DEPLOY_DIR} && ${COMPOSE} up -d --force-recreate --remove-orphans --no-build && ${COMPOSE} ps"

echo "== Health check =="
ssh $SSH_OPTS "$TARGET" \
  "${IN_DEPLOY_DIR} && sh -c '
    for i in \$(seq 1 12); do
      if ${COMPOSE} ps | grep -qE \"Up.*healthy|Up \"; then
        echo \"healthy after \$i checks\"
        ${COMPOSE} ps
        exit 0
      fi
      sleep 5
    done
    ${COMPOSE} ps
    ${COMPOSE} logs --tail=100 || true
    exit 1
  '"

echo "Deploy succeeded: ${UPSTREAM_IMAGE_TAG} -> ${TARGET}:${DEPLOY_PATH}"
