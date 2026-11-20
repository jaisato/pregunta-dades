#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# pregunta-dades — Immutable Digest Production Deployment Script (Hetzner VPS)
# Supports --dry-run for deterministic CI/local verification without remote SSH.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env.prod"
STATE_DIR="${REPO_ROOT}/.deploy_state"
IMAGE_REF=""
DRY_RUN="false"
SKIP_ROLLBACK="false"
WAIT_SECONDS=60

usage() {
  cat <<'EOF'
Usage: deploy_prod.sh --image-ref <ghcr.io/...> [--env-file PATH] [--state-dir DIR] [--dry-run] [--skip-rollback]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --image-ref)
      IMAGE_REF="${2:?--image-ref requires a value}"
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
    --skip-rollback)
      SKIP_ROLLBACK="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[deploy] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "${IMAGE_REF}" ]]; then
  echo "[deploy] ERROR: --image-ref is required (e.g. ghcr.io/jaisato/pregunta-dades@sha256:...)." >&2
  exit 2
fi

if [[ ! "${IMAGE_REF}" =~ ^ghcr\.io/[a-z0-9._/-]+(@sha256:[0-9a-f]{64}|:[a-zA-Z0-9._-]+)$ ]]; then
  echo "[deploy] ERROR: IMAGE_REF must be a valid GHCR digest or tag reference: ${IMAGE_REF}" >&2
  exit 2
fi

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "[deploy] ERROR: Production env file not found: ${ENV_FILE}" >&2
  exit 1
fi

# Verify strict 0600 permissions on .env.prod
env_mode="$(stat -c '%a' "${ENV_FILE}")"
if [[ "${env_mode}" != "600" ]]; then
  echo "[deploy] ERROR: ${ENV_FILE} must have permissions 600 (found ${env_mode}). Run: chmod 600 ${ENV_FILE}" >&2
  exit 1
fi

read_env_key() {
  local key="$1"
  grep -E "^${key}=" "${ENV_FILE}" | tail -n 1 | cut -d '=' -f 2- || true
}

tunnel_token="$(read_env_key CLOUDFLARE_TUNNEL_TOKEN)"
cube_secret="$(read_env_key PD_CUBE_API_SECRET)"

if [[ -z "${tunnel_token}" || "${tunnel_token}" == REPLACE_WITH_* ]]; then
  echo "[deploy] ERROR: CLOUDFLARE_TUNNEL_TOKEN is missing or still a placeholder in ${ENV_FILE}." >&2
  exit 1
fi
if [[ -z "${cube_secret}" || "${cube_secret}" == REPLACE_WITH_* || ${#cube_secret} -lt 24 ]]; then
  echo "[deploy] ERROR: PD_CUBE_API_SECRET must be a real secret (>= 24 chars) in ${ENV_FILE}." >&2
  exit 1
fi

mkdir -p "${STATE_DIR}"
chmod 700 "${STATE_DIR}"

# Record previous image ref for atomic rollback
PREVIOUS_REF=""
if [[ -f "${STATE_DIR}/current_image_ref" ]]; then
  PREVIOUS_REF="$(cat "${STATE_DIR}/current_image_ref")"
else
  PREVIOUS_REF="$(read_env_key IMAGE_REF)"
fi

if [[ -n "${PREVIOUS_REF}" && "${PREVIOUS_REF}" != "${IMAGE_REF}" ]]; then
  printf '%s\n' "${PREVIOUS_REF}" > "${STATE_DIR}/previous_image_ref"
fi

# Atomically update IMAGE_REF inside .env.prod preserving 0600 mode
tmp_env="$(mktemp "${ENV_FILE}.tmp.XXXXXX")"
chmod 600 "${tmp_env}"
if grep -qE '^IMAGE_REF=' "${ENV_FILE}"; then
  awk -v ref="${IMAGE_REF}" 'BEGIN{FS=OFS="="} $1=="IMAGE_REF"{$0="IMAGE_REF="ref} {print}' "${ENV_FILE}" > "${tmp_env}"
else
  cat "${ENV_FILE}" > "${tmp_env}"
  printf '\nIMAGE_REF=%s\n' "${IMAGE_REF}" >> "${tmp_env}"
fi
mv "${tmp_env}" "${ENV_FILE}"
chmod 600 "${ENV_FILE}"

timestamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '%s\n' "${IMAGE_REF}" > "${STATE_DIR}/current_image_ref"
printf '%s deploy image=%s previous=%s dry_run=%s\n' "${timestamp}" "${IMAGE_REF}" "${PREVIOUS_REF:-none}" "${DRY_RUN}" >> "${STATE_DIR}/deploy_history.log"

if [[ "${DRY_RUN}" == "true" ]]; then
  echo "[deploy-dry-run] Validated ${ENV_FILE} (mode 600), recorded previous=${PREVIOUS_REF:-none}, staged image=${IMAGE_REF}."
  exit 0
fi

COMPOSE_CMD=(docker compose -f "${REPO_ROOT}/compose.yaml" -f "${REPO_ROOT}/compose.prod.yaml" --env-file "${ENV_FILE}")

echo "[deploy] Validating merged production Compose configuration..."
"${COMPOSE_CMD[@]}" config >/dev/null

echo "[deploy] Pulling immutable image ${IMAGE_REF}..."
"${COMPOSE_CMD[@]}" pull warehouse-init app app-replica

echo "[deploy] Applying hardened stack in /opt/pregunta-dades..."
"${COMPOSE_CMD[@]}" up -d --remove-orphans

smoke_ok="false"
for ((i=1; i<=WAIT_SECONDS; i++)); do
  if "${COMPOSE_CMD[@]}" exec -T caddy wget -q -O - http://127.0.0.1:8080/ready | grep -q '"ready":true'; then
    if "${COMPOSE_CMD[@]}" exec -T caddy wget -q -O - http://127.0.0.1:8080/.well-known/oauth-protected-resource | grep -q 'metrics:read'; then
      smoke_ok="true"
      break
    fi
  fi
  sleep 2
done

if [[ "${smoke_ok}" != "true" ]]; then
  echo "[deploy] ERROR: Smoke verification failed after $((WAIT_SECONDS * 2))s!" >&2
  if [[ "${SKIP_ROLLBACK}" != "true" && -n "${PREVIOUS_REF}" && "${PREVIOUS_REF}" != "${IMAGE_REF}" ]]; then
    echo "[deploy] Triggering automatic atomic rollback to ${PREVIOUS_REF}..." >&2
    "${REPO_ROOT}/scripts/rollback_prod.sh" --env-file "${ENV_FILE}" --state-dir "${STATE_DIR}"
  fi
  exit 1
fi

echo "[deploy] OK: ${IMAGE_REF} is healthy and serving https://pregunta-dades.jasato.com via Cloudflare Tunnel."
