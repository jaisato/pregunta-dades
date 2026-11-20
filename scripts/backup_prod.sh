#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# pregunta-dades — Encrypted Production Backup & Restore Verification Script
# Archives Gold Parquet artifacts, dbt lineage manifest, semantic catalog, and
# deploy state with SHA-256 verification and optional AES-256-CBC encryption.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP_DIR="${REPO_ROOT}/backups"
WAREHOUSE_DIR="${REPO_ROOT}/warehouse"
SEMANTIC_DIR="${REPO_ROOT}/semantic"
STATE_DIR="${REPO_ROOT}/.deploy_state"
RETENTION_COUNT=7
ENCRYPT="auto"
VERIFY_RESTORE="false"

usage() {
  cat <<'EOF'
Usage: backup_prod.sh [--backup-dir DIR] [--warehouse-dir DIR] [--semantic-dir DIR] [--state-dir DIR]
                      [--retention N] [--encrypt | --no-encrypt] [--verify-restore]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backup-dir)
      BACKUP_DIR="${2:?--backup-dir requires a value}"
      shift 2
      ;;
    --warehouse-dir)
      WAREHOUSE_DIR="${2:?--warehouse-dir requires a value}"
      shift 2
      ;;
    --semantic-dir)
      SEMANTIC_DIR="${2:?--semantic-dir requires a value}"
      shift 2
      ;;
    --state-dir)
      STATE_DIR="${2:?--state-dir requires a value}"
      shift 2
      ;;
    --retention)
      RETENTION_COUNT="${2:?--retention requires a value}"
      shift 2
      ;;
    --encrypt)
      ENCRYPT="true"
      shift
      ;;
    --no-encrypt)
      ENCRYPT="false"
      shift
      ;;
    --verify-restore)
      VERIFY_RESTORE="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[backup] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

STAGING_DIR="$(mktemp -d)"
VERIFY_DIR=""
cleanup() {
  if [[ -n "${STAGING_DIR}" && -d "${STAGING_DIR}" ]]; then
    find "${STAGING_DIR}" -depth -delete
  fi
  if [[ -n "${VERIFY_DIR}" && -d "${VERIFY_DIR}" ]]; then
    find "${VERIFY_DIR}" -depth -delete
  fi
}
trap cleanup EXIT

mkdir -p "${STAGING_DIR}/payload/warehouse" "${STAGING_DIR}/payload/semantic"

copied_files=0
if [[ -d "${WAREHOUSE_DIR}/gold_parquet" ]]; then
  cp -a "${WAREHOUSE_DIR}/gold_parquet" "${STAGING_DIR}/payload/warehouse/"
  copied_files=$((copied_files + 1))
fi
for fname in manifest.json run_results.json; do
  if [[ -f "${WAREHOUSE_DIR}/${fname}" ]]; then
    cp -a "${WAREHOUSE_DIR}/${fname}" "${STAGING_DIR}/payload/warehouse/"
    copied_files=$((copied_files + 1))
  fi
done

if [[ -d "${SEMANTIC_DIR}" ]]; then
  cp -a "${SEMANTIC_DIR}/." "${STAGING_DIR}/payload/semantic/"
  copied_files=$((copied_files + 1))
fi

if [[ -d "${STATE_DIR}" ]]; then
  mkdir -p "${STAGING_DIR}/payload/deploy_state"
  cp -a "${STATE_DIR}/." "${STAGING_DIR}/payload/deploy_state/"
fi

if [[ "${copied_files}" -eq 0 ]]; then
  echo "[backup] ERROR: No warehouse or semantic artifacts found to back up." >&2
  exit 1
fi

(
  cd "${STAGING_DIR}/payload"
  find . -type f | sort | xargs sha256sum > "${STAGING_DIR}/SHA256SUMS"
)
mv "${STAGING_DIR}/SHA256SUMS" "${STAGING_DIR}/payload/SHA256SUMS"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
plain_archive="${BACKUP_DIR}/pregunta-dades-backup-${timestamp}.tar.gz"
tar -C "${STAGING_DIR}/payload" -czf "${plain_archive}" .
chmod 600 "${plain_archive}"

use_encryption="false"
if [[ "${ENCRYPT}" == "true" ]]; then
  if [[ -z "${BACKUP_PASSPHRASE:-}" ]]; then
    echo "[backup] ERROR: --encrypt requested but BACKUP_PASSPHRASE is empty." >&2
    exit 1
  fi
  use_encryption="true"
elif [[ "${ENCRYPT}" == "auto" && -n "${BACKUP_PASSPHRASE:-}" ]]; then
  use_encryption="true"
fi

final_archive="${plain_archive}"
if [[ "${use_encryption}" == "true" ]]; then
  enc_archive="${plain_archive}.enc"
  openssl enc -aes-256-cbc -pbkdf2 -iter 100000 -salt \
    -in "${plain_archive}" \
    -out "${enc_archive}" \
    -pass env:BACKUP_PASSPHRASE
  chmod 600 "${enc_archive}"
  unlink "${plain_archive}"
  final_archive="${enc_archive}"
fi

sha256sum "${final_archive}" > "${final_archive}.sha256"
chmod 600 "${final_archive}.sha256"
echo "[backup] Created archive: ${final_archive}"

if [[ "${VERIFY_RESTORE}" == "true" ]]; then
  VERIFY_DIR="$(mktemp -d)"
  sha256sum -c "${final_archive}.sha256" >/dev/null
  restore_tar="${VERIFY_DIR}/restored.tar.gz"
  if [[ "${use_encryption}" == "true" ]]; then
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 \
      -in "${final_archive}" \
      -out "${restore_tar}" \
      -pass env:BACKUP_PASSPHRASE
  else
    cp "${final_archive}" "${restore_tar}"
  fi
  mkdir -p "${VERIFY_DIR}/extracted"
  tar -C "${VERIFY_DIR}/extracted" -xzf "${restore_tar}"
  (
    cd "${VERIFY_DIR}/extracted"
    sha256sum -c SHA256SUMS >/dev/null
  )
  verified_count="$(wc -l < "${VERIFY_DIR}/extracted/SHA256SUMS")"
  echo "[backup] Restore verification PASSED (${verified_count} files verified with SHA-256)."
fi

# Apply backup retention policy (keep newest RETENTION_COUNT archives)
mapfile -t archives < <(ls -1t "${BACKUP_DIR}"/pregunta-dades-backup-*.tar.gz* 2>/dev/null | grep -v '\.sha256$' || true)
if [[ ${#archives[@]} -gt ${RETENTION_COUNT} ]]; then
  for ((idx=RETENTION_COUNT; idx<${#archives[@]}; idx++)); do
    old_file="${archives[$idx]}"
    unlink "${old_file}"
    if [[ -f "${old_file}.sha256" ]]; then
      unlink "${old_file}.sha256"
    fi
  done
fi
