"""Composition root wiring infrastructure adapters into application use cases."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from pregunta_dades import __version__
from pregunta_dades.adapters.duckdb_probe import DuckDbEngineProbe
from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.entrypoints.http.app import build_http_app

CURRENT_PHASE = "phase-0-foundation"


@dataclass(frozen=True, slots=True)
class Container:
    """Dependency injection container for the service process."""

    settings: Settings
    health_service: SystemHealthService


def build_container(settings: Settings | None = None) -> Container:
    cfg = settings if settings is not None else Settings()
    duckdb_probe = DuckDbEngineProbe(cfg.duckdb_path)
    health_service = SystemHealthService(
        service_name="pregunta-dades",
        version=__version__,
        environment=cfg.app_env,
        phase=CURRENT_PHASE,
        probes=(duckdb_probe,),
    )
    return Container(settings=cfg, health_service=health_service)


def create_app(settings: Settings | None = None) -> FastAPI:
    container = build_container(settings)
    return build_http_app(
        container.health_service,
        default_locale=container.settings.default_locale,
    )
