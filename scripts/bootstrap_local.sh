#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_LOCAL="${REPO_ROOT}/.env.local"

mkdir -p "${REPO_ROOT}/warehouse"

if [[ ! -f "${ENV_LOCAL}" ]]; then
  umask 077
  cp "${REPO_ROOT}/.env.example" "${ENV_LOCAL}"
  chmod 600 "${ENV_LOCAL}"
  echo "[bootstrap] Created ${ENV_LOCAL} (mode 0600)."
else
  chmod 600 "${ENV_LOCAL}"
  echo "[bootstrap] Preserved existing ${ENV_LOCAL} (mode 0600)."
fi
