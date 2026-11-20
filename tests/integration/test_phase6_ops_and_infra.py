"""Integration & operational tests for Phase 6: IaC Terraform, deploy/rollback/backup drills & docs."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_deploy_and_rollback_atomic_dry_run_drill(tmp_path: Path) -> None:
    """Verify strict 0600 checks, digest tracking, atomic .env.prod updates, and rollback."""
    env_file = tmp_path / ".env.prod"
    state_dir = tmp_path / ".deploy_state"
    initial_digest = (
        "ghcr.io/jaisato/pregunta-dades@sha256:"
        "1111111111111111111111111111111111111111111111111111111111111111"
    )
    next_digest = (
        "ghcr.io/jaisato/pregunta-dades@sha256:"
        "2222222222222222222222222222222222222222222222222222222222222222"
    )
    env_file.write_text(
        "\n".join(
            [
                f"IMAGE_REF={initial_digest}",
                "CLOUDFLARE_TUNNEL_TOKEN=eyJhbGciOiJ0ZXN0In0.prod_tunnel_token_value",
                "PD_CUBE_API_SECRET=super_secret_cube_key_with_at_least_32_characters",
                "",
            ]
        ),
        encoding="utf-8",
    )

    deploy_script = REPO_ROOT / "scripts" / "deploy_prod.sh"
    rollback_script = REPO_ROOT / "scripts" / "rollback_prod.sh"

    # 1. Non-0600 permissions must be rejected deterministically
    os.chmod(env_file, 0o644)
    bad_perm = subprocess.run(  # noqa: S603 - repo-owned script invoked with static argv
        [
            str(deploy_script),
            "--image-ref",
            next_digest,
            "--env-file",
            str(env_file),
            "--state-dir",
            str(state_dir),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_perm.returncode != 0
    assert "permissions 600" in bad_perm.stderr

    # 2. Enforce 0600 and execute dry-run rollout to next_digest
    os.chmod(env_file, 0o600)
    ok_deploy = subprocess.run(  # noqa: S603 - repo-owned script invoked with static argv
        [
            str(deploy_script),
            "--image-ref",
            next_digest,
            "--env-file",
            str(env_file),
            "--state-dir",
            str(state_dir),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_deploy.returncode == 0, ok_deploy.stderr
    assert f"IMAGE_REF={next_digest}" in env_file.read_text(encoding="utf-8")
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert (state_dir / "previous_image_ref").read_text(encoding="utf-8").strip() == initial_digest
    assert (state_dir / "current_image_ref").read_text(encoding="utf-8").strip() == next_digest

    # 3. Execute atomic rollback dry-run back to initial_digest
    ok_rollback = subprocess.run(  # noqa: S603 - repo-owned script invoked with static argv
        [
            str(rollback_script),
            "--env-file",
            str(env_file),
            "--state-dir",
            str(state_dir),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_rollback.returncode == 0, ok_rollback.stderr
    assert f"IMAGE_REF={initial_digest}" in env_file.read_text(encoding="utf-8")
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert (state_dir / "current_image_ref").read_text(encoding="utf-8").strip() == initial_digest
    history = (state_dir / "deploy_history.log").read_text(encoding="utf-8")
    assert " deploy " in history
    assert " rollback " in history


def test_encrypted_backup_and_restore_verification_drill(tmp_path: Path) -> None:
    """Verify AES-256-CBC encrypted backup creation, SHA-256 manifest, and restore drill."""
    backup_dir = tmp_path / "backups"
    state_dir = tmp_path / "deploy_state"
    state_dir.mkdir()
    (state_dir / "current_image_ref").write_text(
        "ghcr.io/jaisato/pregunta-dades@sha256:" + "a" * 64 + "\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["BACKUP_PASSPHRASE"] = "test-strong-passphrase-for-aes256-drill"

    backup_script = REPO_ROOT / "scripts" / "backup_prod.sh"
    res = subprocess.run(  # noqa: S603 - repo-owned script invoked with static argv
        [
            str(backup_script),
            "--backup-dir",
            str(backup_dir),
            "--warehouse-dir",
            str(REPO_ROOT / "warehouse"),
            "--semantic-dir",
            str(REPO_ROOT / "semantic"),
            "--state-dir",
            str(state_dir),
            "--encrypt",
            "--verify-restore",
            "--retention",
            "3",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "Restore verification PASSED" in res.stdout

    enc_files = list(backup_dir.glob("pregunta-dades-backup-*.tar.gz.enc"))
    sha_files = list(backup_dir.glob("pregunta-dades-backup-*.tar.gz.enc.sha256"))
    plain_files = list(backup_dir.glob("pregunta-dades-backup-*.tar.gz"))
    assert len(enc_files) == 1
    assert len(sha_files) == 1
    assert len(plain_files) == 0
    assert stat.S_IMODE(enc_files[0].stat().st_mode) == 0o600


def test_terraform_iac_and_deploy_workflow_invariants() -> None:
    """Validate Terraform IaC security invariants, deploy.yml structure, and portfolio docs."""
    tf_dir = REPO_ROOT / "infra" / "terraform"
    for fname in (
        "versions.tf",
        "variables.tf",
        "hetzner.tf",
        "cloudflare.tf",
        "outputs.tf",
        "terraform.tfvars.example",
        "README.md",
    ):
        assert (tf_dir / fname).is_file(), f"Missing Terraform artifact: {fname}"

    vars_hcl = (tf_dir / "variables.tf").read_text(encoding="utf-8")
    assert 'variable "create_hetzner_server"' in vars_hcl
    assert "default     = false" in vars_hcl

    hetzner_hcl = (tf_dir / "hetzner.tf").read_text(encoding="utf-8")
    assert 'port            = "80"' not in hetzner_hcl
    assert 'port            = "443"\n    source_ips' not in hetzner_hcl
    assert 'hcloud_firewall" "pregunta_dades_zero_web_ingress"' in hetzner_hcl

    cf_hcl = (tf_dir / "cloudflare.tf").read_text(encoding="utf-8")
    assert 'resource "cloudflare_zero_trust_tunnel_cloudflared" "pregunta_dades"' in cf_hcl
    assert 'resource "cloudflare_record" "pregunta_dades_cname"' in cf_hcl
    assert "proxied = true" in cf_hcl
    assert 'resource "cloudflare_zero_trust_access_application" "pregunta_dades"' in cf_hcl

    # Validate .github/workflows/deploy.yml YAML syntax and digest promotion
    deploy_yml_path = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
    deploy_data = yaml.safe_load(deploy_yml_path.read_text(encoding="utf-8"))
    assert isinstance(deploy_data, dict)
    assert "build-and-publish" in deploy_data["jobs"]
    assert "deploy-hetzner" in deploy_data["jobs"]
    deploy_text = deploy_yml_path.read_text(encoding="utf-8")
    assert "@${{ steps.build_push.outputs.digest }}" in deploy_text
    assert "scripts/deploy_prod.sh" in deploy_text

    # Validate Phase 6 portfolio documentation artifacts
    required_docs = (
        REPO_ROOT / "docs" / "architecture.md",
        REPO_ROOT / "docs" / "runbook.md",
        REPO_ROOT / "docs" / "walkthrough.md",
        REPO_ROOT / "docs" / "blog" / "text-to-sql-sin-alucinar-metricas.md",
        REPO_ROOT / "docs" / "adr" / "ADR-0001-semantic-layer-cube-dbt-vs-metricflow.md",
        REPO_ROOT / "docs" / "adr" / "ADR-0002-mcp-2026-07-28-stateless-vs-sse-sessions.md",
        REPO_ROOT / "docs" / "adr" / "ADR-0003-semantic-layer-sandbox-ast-vs-free-text-to-sql.md",
        REPO_ROOT / "docs" / "adr" / "ADR-0004-docker-compose-cloudflare-tunnel-vs-k3s.md",
        REPO_ROOT / ".env.prod.example",
    )
    for doc_path in required_docs:
        assert doc_path.is_file(), f"Missing doc: {doc_path}"
        assert doc_path.stat().st_size > 500, f"Empty/short doc: {doc_path}"
