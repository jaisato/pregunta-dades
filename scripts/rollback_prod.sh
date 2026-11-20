#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# pregunta-dades — Atomic Production Rollback Script (Hetzner VPS)
# Restores the previous verified GHCR digest recorded in .deploy_state/.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env.prod"
STATE_DIR="${REPO_ROOT}/.deploy_state"
TARGET_IMAGE_REF=""
DRY_RUN="false"
WAIT_SECONDS=45

usage() {
  cat <<'EOF'
Usage: rollback_prod.sh [--target-image-ref <ghcr.io/...>] [--env-file PATH] [--state-dir DIR] [--dry-run]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target-image-ref)
      TARGET_IMAGE_REF="${2:?--target-image-ref requires a value}"
      shift 2
      ;;
    --env-file)
      ENV_FILE="${2:?--env-file requires a value}"
      shift 2
      ;;
    --state-dir)
      STATE_DIR="${2:?--state-dir requires a value}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[rollback] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "[rollback] ERROR: Production env file not found: ${ENV_FILE}" >&2
  exit 1
fi

env_mode="$(stat -c '%a' "${ENV_FILE}")"
if [[ "${env_mode}" != "600" ]]; then
  echo "[rollback] ERROR: ${ENV_FILE} must have permissions 600 (found ${env_mode})." >&2
  exit 1
fi

if [[ -z "${TARGET_IMAGE_REF}" ]]; then
  if [[ ! -f "${STATE_DIR}/previous_image_ref" ]]; then
    echo "[rollback] ERROR: No previous_image_ref found in ${STATE_DIR}. Pass --target-image-ref explicitly." >&2
    exit 1
  fi
  TARGET_IMAGE_REF="$(cat "${STATE_DIR}/previous_image_ref")"
fi

if [[ ! "${TARGET_IMAGE_REF}" =~ ^ghcr\.io/[a-z0-9._/-]+(@sha256:[0-9a-f]{64}|:[a-zA-Z0-9._-]+)$ ]]; then
  echo "[rollback] ERROR: Invalid target image reference: ${TARGET_IMAGE_REF}" >&2
  exit 2
fi

FAILED_REF=""
if [[ -f "${STATE_DIR}/current_image_ref" ]]; then
  FAILED_REF="$(cat "${STATE_DIR}/current_image_ref")"
fi

# Atomically restore IMAGE_REF in .env.prod preserving mode 0600
tmp_env="$(mktemp "${ENV_FILE}.tmp.XXXXXX")"
chmod 600 "${tmp_env}"
if grep -qE '^IMAGE_REF=' "${ENV_FILE}"; then
  awk -v ref="${TARGET_IMAGE_REF}" 'BEGIN{FS=OFS="="} $1=="IMAGE_REF"{$0="IMAGE_REF="ref} {print}' "${ENV_FILE}" > "${tmp_env}"
else
  cat "${ENV_FILE}" > "${tmp_env}"
  printf '\nIMAGE_REF=%s\n' "${TARGET_IMAGE_REF}" >> "${tmp_env}"
fi
mv "${tmp_env}" "${ENV_FILE}"
chmod 600 "${ENV_FILE}"

mkdir -p "${STATE_DIR}"
chmod 700 "${STATE_DIR}"
timestamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '%s\n' "${TARGET_IMAGE_REF}" > "${STATE_DIR}/current_image_ref"
printf '%s rollback restored=%s from=%s dry_run=%s\n' "${timestamp}" "${TARGET_IMAGE_REF}" "${FAILED_REF:-unknown}" "${DRY_RUN}" >> "${STATE_DIR}/deploy_history.log"

if [[ "${DRY_RUN}" == "true" ]]; then
  echo "[rollback-dry-run] Atomically restored IMAGE_REF=${TARGET_IMAGE_REF} (previous failed=${FAILED_REF:-unknown})."
  exit 0
fi

COMPOSE_CMD=(docker compose -f "${REPO_ROOT}/compose.yaml" -f "${REPO_ROOT}/compose.prod.yaml" --env-file "${ENV_FILE}")
"${COMPOSE_CMD[@]}" pull warehouse-init app app-replica
"${COMPOSE_CMD[@]}" up -d --remove-orphans

for ((i=1; i<=WAIT_SECONDS; i++)); do
  if "${COMPOSE_CMD[@]}" exec -T caddy wget -q -O - http://127.0.0.1:8080/ready | grep -q '"ready":true'; then
    echo "[rollback] OK: Restored ${TARGET_IMAGE_REF} and verified /ready."
    exit 0
  fi
  sleep 2
done

echo "[rollback] ERROR: Stack did not become ready after rollback to ${TARGET_IMAGE_REF}." >&2
exit 1
