#!/bin/sh
# Sourced by deploy scripts. Uploads COMPOSE_SOURCE to
# ${DEPLOY_PATH}/docker-compose.yml, refusing to replace the current file unless
# the new one is valid and runs UPSTREAM_IMAGE_TAG. Previous copy is kept as
# docker-compose.yml.bak.
# Requires: TARGET SSH_OPTS DEPLOY_PATH COMPOSE_SOURCE UPSTREAM_IMAGE_TAG

sync_compose() {
  : "${COMPOSE_SOURCE:?COMPOSE_SOURCE is required}"
  [ -f "$COMPOSE_SOURCE" ] || { echo "ERROR: ${COMPOSE_SOURCE} not found" >&2; return 1; }

  echo "== Upload docker-compose.yml (${COMPOSE_SOURCE}) =="
  ssh $SSH_OPTS "$TARGET" "mkdir -p '${DEPLOY_PATH}'"
  scp $SSH_OPTS "$COMPOSE_SOURCE" "${TARGET}:${DEPLOY_PATH}/docker-compose.yml.new"

  echo "== Validate docker-compose.yml =="
  if ! _images="$(ssh $SSH_OPTS "$TARGET" "cd '${DEPLOY_PATH}' && APP_IMAGE='${UPSTREAM_IMAGE_TAG}' docker compose -f docker-compose.yml.new config --images")"; then
    ssh $SSH_OPTS "$TARGET" "rm -f '${DEPLOY_PATH}/docker-compose.yml.new'" || true
    echo "ERROR: ${COMPOSE_SOURCE} is not a valid compose file on the target (see output above)" >&2
    return 1
  fi
  if ! printf '%s\n' "$_images" | grep -qxF "$UPSTREAM_IMAGE_TAG"; then
    ssh $SSH_OPTS "$TARGET" "rm -f '${DEPLOY_PATH}/docker-compose.yml.new'" || true
    echo "ERROR: no service in ${COMPOSE_SOURCE} runs ${UPSTREAM_IMAGE_TAG}." >&2
    echo "HINT: set image: \${APP_IMAGE:?APP_IMAGE is required} on the app service(s). Images found:" >&2
    printf '  %s\n' $_images >&2
    return 1
  fi

  ssh $SSH_OPTS "$TARGET" "cd '${DEPLOY_PATH}' &&
    if [ -f docker-compose.yml ] && cmp -s docker-compose.yml docker-compose.yml.new; then
      rm -f docker-compose.yml.new && echo 'docker-compose.yml unchanged'
    else
      if [ -f docker-compose.yml ]; then cp -p docker-compose.yml docker-compose.yml.bak; fi
      mv docker-compose.yml.new docker-compose.yml && echo 'docker-compose.yml updated (previous copy: docker-compose.yml.bak)'
    fi"
}
