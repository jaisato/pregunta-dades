#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_EXAMPLE="${REPO_ROOT}/.env.example"
ENV_LOCAL="${REPO_ROOT}/.env.local"

mkdir -p "${REPO_ROOT}/warehouse"

if [[ ! -f "${ENV_LOCAL}" ]]; then
  umask 077
  cp "${ENV_EXAMPLE}" "${ENV_LOCAL}"
  chmod 600 "${ENV_LOCAL}"
  echo "[bootstrap] Created ${ENV_LOCAL} (mode 0600)."
else
  chmod 600 "${ENV_LOCAL}"
  while IFS= read -r line; do
    [[ -z "${line}" || "${line}" =~ ^[[:space:]]*# ]] && continue
    key="${line%%=*}"
    if ! grep -qE "^${key}=" "${ENV_LOCAL}"; then
      echo "${line}" >> "${ENV_LOCAL}"
      echo "[bootstrap] Added new default key ${key} to ${ENV_LOCAL}."
    fi
  done < "${ENV_EXAMPLE}"
  echo "[bootstrap] Verified ${ENV_LOCAL} (mode 0600)."
fi

# Ensure both stateless MCP replicas (mcp-1, mcp-2) share one local RS256 keypair
if grep -qE "^PD_OAUTH_DEV_RSA_PRIVATE_KEY_B64=$" "${ENV_LOCAL}"; then
  rsa_b64="$(openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 2>/dev/null | base64 | tr -d '\n')"
  sed -i "s|^PD_OAUTH_DEV_RSA_PRIVATE_KEY_B64=$|PD_OAUTH_DEV_RSA_PRIVATE_KEY_B64=${rsa_b64}|" "${ENV_LOCAL}"
  echo "[bootstrap] Generated shared local RS256 keypair in ${ENV_LOCAL}."
fi
