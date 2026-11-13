"""Unit tests for SystemHealthService and FinOps/security budget gate."""

from __future__ import annotations

from pathlib import Path

import pytest

from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.domain.models import ComponentHealth
from scripts.check_budget import main as budget_main
from scripts.check_budget import parse_memory_mib, validate_production_spec


class _HealthyProbe:
    @property
    def component_name(self) -> str:
        return "mock_ok"

    async def check(self) -> ComponentHealth:
        return ComponentHealth(name="mock_ok", healthy=True, latency_ms=1.2, detail="ok")


class _ExplodingProbe:
    @property
    def component_name(self) -> str:
        return "mock_boom"

    async def check(self) -> ComponentHealth:
        raise RuntimeError("connection refused")


async def test_health_service_handles_healthy_and_exploding_probes() -> None:
    svc = SystemHealthService(
        service_name="pregunta-dades",
        version="0.1.0",
        environment="ci",
        phase="phase-0-foundation",
        probes=(_HealthyProbe(), _ExplodingProbe()),
    )
    assert svc.liveness()["status"] == "ok"
    report = await svc.readiness()
    assert not report.ready
    assert len(report.components) == 2
    assert report.components[1].detail == "probe exception: RuntimeError"


def test_budget_parser_units_and_validation(tmp_path: Path) -> None:
    assert parse_memory_mib(1048576) == 1.0
    assert parse_memory_mib("512k") == 0.5
    assert parse_memory_mib("256m") == 256.0
    assert parse_memory_mib("1.5g") == 1536.0
    with pytest.raises(ValueError, match="Unsupported mem_limit"):
        parse_memory_mib("invalid")

    repo_prod = Path(__file__).resolve().parents[2] / "compose.prod.yaml"
    assert budget_main(["--compose-file", str(repo_prod)]) == 0

    bad_compose = tmp_path / "bad.yaml"
    bad_compose.write_text(
        """
services:
  oversized:
    image: example:latest
    mem_limit: 4g
    ports:
      - "0.0.0.0:8080:8080"
""",
        encoding="utf-8",
    )
    assert budget_main(["--compose-file", str(bad_compose)]) == 1

    violations, _ = validate_production_spec({})
    assert violations == ["No services defined in compose specification."]
