#!/bin/sh
# Sourced by deploy_compose. Treats every trigger variable as untrusted:
# anyone holding the trigger token can set arbitrary pipeline variables.
# Host, user, path and allowed image path come only from central data
# (inventory/apps.tsv + <APP_KEY>_<ENV>_HOST/_USER project variables).
#
# Exports: APP_KEY DEPLOY_HOST DEPLOY_USER DEPLOY_PATH DEPLOY_BRANCH
#          REGISTRY_HOST UPSTREAM_IMAGE_TAG UPSTREAM_SHA DEPLOY_SCRIPT_PATH
#          COMPOSE_SOURCE (compose/<app>.yml)
set -eu

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

REGISTRY_HOST="<YOUR_REGISTRY_HOST>"
unset DEPLOY_HOST DEPLOY_USER DEPLOY_PATH DEPLOY_BRANCH APP_KEY COMPOSE_FILES DEPLOY_SCRIPT || true

APP="${UPSTREAM_APP_NAME:-}"
echo "Trigger context: source=${CI_PIPELINE_SOURCE:-} project=${UPSTREAM_PROJECT_PATH:-} sha=${UPSTREAM_SHA:-} env=${DEPLOY_ENV:-} app='${APP}'"
case "$APP" in
  '' | -* | *[!a-z0-9-]*) fail "invalid UPSTREAM_APP_NAME '${APP}'" ;;
esac

case "${DEPLOY_ENV:-}" in
  staging) DEPLOY_BRANCH="staging" ;;
  production) DEPLOY_BRANCH="main" ;;
  *) fail "DEPLOY_ENV must be 'staging' or 'production'" ;;
esac

ROW="$(awk -F '\t' -v app="$APP" '$1 == app { print; exit }' inventory/apps.tsv)"
[ -n "$ROW" ] || fail "app '${APP}' is not registered in inventory/apps.tsv"

MODE="$(printf '%s\n' "$ROW" | cut -f2)"
APP_KEY="$(printf '%s\n' "$ROW" | cut -f3)"
REGISTRY_PATH="$(printf '%s\n' "$ROW" | cut -f4)"
DEPLOY_PATH="$(printf '%s\n' "$ROW" | cut -f5)"

[ "$MODE" = "compose" ] || fail "app '${APP}' is registered as '${MODE}', not compose"
case "$APP_KEY" in
  '' | *[!A-Z0-9_]*) fail "invalid app_key for '${APP}' in inventory/apps.tsv" ;;
esac
case "$DEPLOY_PATH" in
  /srv/*) ;;
  *) fail "deploy_path for '${APP}' must be under /srv" ;;
esac
case "$DEPLOY_PATH" in
  *[!A-Za-z0-9_./-]* | *..*) fail "invalid deploy_path for '${APP}'" ;;
esac

IMAGE="${UPSTREAM_IMAGE_TAG:-}"
IMAGE_PREFIX="${REGISTRY_HOST}/${REGISTRY_PATH}:"
case "$IMAGE" in
  "$IMAGE_PREFIX"*) ;;
  *) fail "image must be ${IMAGE_PREFIX}<tag>, got '${IMAGE}'" ;;
esac
IMAGE_TAG_ONLY="${IMAGE#"$IMAGE_PREFIX"}"
case "$IMAGE_TAG_ONLY" in
  '' | *[!A-Za-z0-9._-]*) fail "invalid image tag '${IMAGE_TAG_ONLY}'" ;;
esac

SHA="${UPSTREAM_SHA:-}"
case "$SHA" in
  '' | *[!0-9a-f]*) fail "UPSTREAM_SHA must be a full lowercase commit SHA" ;;
esac
[ "${#SHA}" -eq 40 ] || fail "UPSTREAM_SHA must be 40 characters"

ENV_UPPER="$(printf '%s' "$DEPLOY_ENV" | tr '[:lower:]' '[:upper:]')"
eval "DEPLOY_HOST=\${${APP_KEY}_${ENV_UPPER}_HOST:-}"
eval "DEPLOY_USER=\${${APP_KEY}_${ENV_UPPER}_USER:-}"
case "$DEPLOY_HOST" in
  '' | -* | *[!A-Za-z0-9.-]*) fail "${APP_KEY}_${ENV_UPPER}_HOST is missing or invalid in central-deploy variables" ;;
esac
case "$DEPLOY_USER" in
  '' | -* | *[!a-z0-9_-]*) fail "${APP_KEY}_${ENV_UPPER}_USER is missing or invalid in central-deploy variables" ;;
esac

DEPLOY_SCRIPT_PATH="scripts/deploy.sh"
if [ -f "scripts/apps/${APP}.sh" ]; then
  DEPLOY_SCRIPT_PATH="scripts/apps/${APP}.sh"
fi
COMPOSE_SOURCE="compose/${APP}.yml"
[ -f "$COMPOSE_SOURCE" ] || fail "${COMPOSE_SOURCE} is missing in central-deploy (seed it with: python3 scripts/generate-compose.py ${APP})"
grep -q 'APP_IMAGE' "$COMPOSE_SOURCE" || fail "${COMPOSE_SOURCE} must use image: \${APP_IMAGE:?APP_IMAGE is required} for the app service"

UPSTREAM_IMAGE_TAG="$IMAGE"
UPSTREAM_SHA="$SHA"
export APP_KEY DEPLOY_HOST DEPLOY_USER DEPLOY_PATH DEPLOY_BRANCH REGISTRY_HOST \
  UPSTREAM_IMAGE_TAG UPSTREAM_SHA DEPLOY_SCRIPT_PATH COMPOSE_SOURCE

echo "Deploying ${APP} [${UPSTREAM_IMAGE_TAG}] to ${DEPLOY_ENV} (${DEPLOY_USER}@${DEPLOY_HOST}:${DEPLOY_PATH})"
