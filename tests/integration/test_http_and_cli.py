"""Integration tests for FastAPI HTTP entrypoint, DuckDB probe, and Typer CLI."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from pregunta_dades.adapters.duckdb_probe import DuckDbEngineProbe
from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.bootstrap.container import create_app
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.domain.models import ComponentHealth
from pregunta_dades.entrypoints.cli.main import build_cli
from pregunta_dades.entrypoints.http.app import build_http_app


@pytest.mark.integration
def test_http_endpoints_security_headers_and_duckdb_modes(tmp_path: Path) -> None:
    missing_db = tmp_path / "unseeded.duckdb"
    app = create_app(Settings(app_env="ci", duckdb_path=missing_db))
    client = TestClient(app)

    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["service"] == "pregunta-dades"
    assert health_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert health_resp.headers["X-Frame-Options"] == "DENY"

    ready_resp = client.get("/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["ready"] is True
    assert "engine_ready_awaiting_seed" in ready_resp.json()["components"][0]["detail"]

    # Create a real DuckDB warehouse file and verify read-only attachment mode
    seeded_db = tmp_path / "seeded.duckdb"
    conn = duckdb.connect(str(seeded_db))
    conn.execute("CREATE TABLE gold_smoke (id INTEGER); INSERT INTO gold_smoke VALUES (1);")
    conn.close()

    seeded_app = create_app(Settings(app_env="ci", duckdb_path=seeded_db))
    seeded_client = TestClient(seeded_app)
    seeded_ready = seeded_client.get("/ready")
    assert seeded_ready.status_code == 200
    assert "gold_file_readonly" in seeded_ready.json()["components"][0]["detail"]

    # Verify trilingual UI rendering (Catalan, Spanish, English)
    for lang, marker in (
        ("ca", "Agent analític governat"),
        ("es", "Agente analítico gobernado"),
        ("en", "Governed Analytical Agent"),
    ):
        ui_resp = seeded_client.get(f"/?lang={lang}")
        assert ui_resp.status_code == 200
        assert f'<html lang="{lang}">' in ui_resp.text
        assert marker in ui_resp.text

    metrics_resp = seeded_client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert "pregunta_dades_http_requests_total" in metrics_resp.text


class _UnhealthyProbe:
    @property
    def component_name(self) -> str:
        return "broken_dep"

    async def check(self) -> ComponentHealth:
        return ComponentHealth(name="broken_dep", healthy=False, latency_ms=0.5, detail="down")


@pytest.mark.integration
def test_http_ready_returns_503_and_cli_doctor_exits_1_when_unhealthy(tmp_path: Path) -> None:
    unhealthy_service = SystemHealthService(
        service_name="pregunta-dades",
        version="0.1.0",
        environment="ci",
        phase="phase-0-foundation",
        probes=(_UnhealthyProbe(),),
    )
    app = build_http_app(unhealthy_service)
    client = TestClient(app)
    resp = client.get("/ready")
    assert resp.status_code == 503
    assert resp.json()["ready"] is False

    runner = CliRunner()
    cli_fail = build_cli(lambda: unhealthy_service)
    res_fail = runner.invoke(cli_fail, ["doctor"])
    assert res_fail.exit_code == 1

    healthy_probe = DuckDbEngineProbe(tmp_path / "ok.duckdb")
    healthy_service = SystemHealthService(
        service_name="pregunta-dades",
        version="0.1.0",
        environment="ci",
        phase="phase-0-foundation",
        probes=(healthy_probe,),
    )
    cli_ok = build_cli(lambda: healthy_service)
    res_ver = runner.invoke(cli_ok, ["version"])
    assert res_ver.exit_code == 0
    assert json.loads(res_ver.stdout)["service"] == "pregunta-dades"

    res_doc = runner.invoke(cli_ok, ["doctor"])
    assert res_doc.exit_code == 0
    assert json.loads(res_doc.stdout)["ready"] is True
