"""Composition root wiring infrastructure adapters into application use cases."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI

from pregunta_dades import __version__
from pregunta_dades.adapters.auth_jwt import OAuthJwtService
from pregunta_dades.adapters.cube_semantic import CubeSemanticAdapter
from pregunta_dades.adapters.dbt_lineage import DbtManifestLineageAdapter
from pregunta_dades.adapters.duckdb_probe import DuckDbEngineProbe
from pregunta_dades.adapters.duckdb_sandbox import DuckDbSandboxAdapter
from pregunta_dades.adapters.duckdb_semantic import DuckDbSemanticAdapter
from pregunta_dades.adapters.llm_router import UnifiedLlmRouter
from pregunta_dades.adapters.semantic_catalog import SemanticCatalog, SemanticCatalogProbe
from pregunta_dades.adapters.telemetry import OpenTelemetryGenAiAdapter
from pregunta_dades.agent.graph import GovernedAnalyticalAgent
from pregunta_dades.agent.planner import DeterministicCatalogPlanner
from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.application.ports import SemanticLayerPort
from pregunta_dades.application.semantic import SemanticQueryService
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.entrypoints.http.app import build_http_app

CURRENT_PHASE = "phase-6-production-ready"


def _resolve_catalog_path(configured: Path) -> Path:
    if configured.exists():
        return configured
    fallback = Path(__file__).resolve().parents[3] / "semantic" / "catalog_i18n.yaml"
    if fallback.exists():
        return fallback
    return configured


@dataclass(frozen=True, slots=True)
class Container:
    """Dependency injection container for the service process."""

    settings: Settings
    health_service: SystemHealthService
    semantic_service: SemanticQueryService
    oauth_service: OAuthJwtService
    sandbox_adapter: DuckDbSandboxAdapter
    llm_router: UnifiedLlmRouter
    telemetry: OpenTelemetryGenAiAdapter
    agent_service: GovernedAnalyticalAgent


def build_container(settings: Settings | None = None) -> Container:
    cfg = settings if settings is not None else Settings()
    telemetry = OpenTelemetryGenAiAdapter(
        service_name=cfg.otel_service_name,
        environment=cfg.app_env,
        replica_id=cfg.replica_id,
        otlp_endpoint=cfg.otel_exporter_otlp_endpoint,
        otlp_headers=cfg.otel_exporter_otlp_headers,
    )
    catalog_path = _resolve_catalog_path(cfg.semantic_catalog_path)
    catalog = SemanticCatalog(catalog_path)
    duckdb_probe = DuckDbEngineProbe(cfg.duckdb_path)
    catalog_probe = SemanticCatalogProbe(catalog)

    warehouse_dir = cfg.duckdb_path.parent
    parquet_dir = warehouse_dir / "gold_parquet"
    semantic_port: SemanticLayerPort
    if cfg.semantic_backend == "cube":
        semantic_port = CubeSemanticAdapter(
            catalog,
            cube_api_url=cfg.cube_api_url,
            cube_api_secret=cfg.cube_api_secret,
            telemetry=telemetry,
        )
    else:
        semantic_port = DuckDbSemanticAdapter(catalog, parquet_dir, telemetry=telemetry)

    lineage_port = DbtManifestLineageAdapter(catalog, warehouse_dir)
    semantic_service = SemanticQueryService(semantic_port=semantic_port, lineage_port=lineage_port)

    sandbox_adapter = DuckDbSandboxAdapter(parquet_dir, duckdb_path=cfg.duckdb_path, telemetry=telemetry)
    llm_router = UnifiedLlmRouter(
        DeterministicCatalogPlanner(),
        provider=cfg.llm_provider,
        model=cfg.llm_model,
        base_url=cfg.llm_base_url,
        api_key=cfg.llm_api_key,
        timeout_seconds=cfg.llm_timeout_seconds,
        reformulate_narrative=cfg.llm_reformulate_narrative,
        telemetry=telemetry,
    )
    agent_service = GovernedAnalyticalAgent(
        semantic_service,
        sandbox_adapter,
        planner=llm_router,
        narrative_synthesizer=llm_router,
        telemetry=telemetry,
        replica_id=cfg.replica_id,
        default_locale=cfg.default_locale,
    )

    oauth_service = OAuthJwtService(
        issuer_url=cfg.effective_oauth_issuer_url,
        resource_audience=cfg.mcp_public_url,
        jwks_url=cfg.oauth_jwks_url,
        dev_issuer_enabled=cfg.effective_dev_issuer_enabled,
        dev_private_key_b64=cfg.oauth_dev_rsa_private_key_b64,
    )

    health_service = SystemHealthService(
        service_name="pregunta-dades",
        version=__version__,
        environment=cfg.app_env,
        phase=CURRENT_PHASE,
        probes=(duckdb_probe, catalog_probe),
    )
    return Container(
        settings=cfg,
        health_service=health_service,
        semantic_service=semantic_service,
        oauth_service=oauth_service,
        sandbox_adapter=sandbox_adapter,
        llm_router=llm_router,
        telemetry=telemetry,
        agent_service=agent_service,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    container = build_container(settings)
    return build_http_app(
        container.health_service,
        semantic_service=container.semantic_service,
        oauth_port=container.oauth_service,
        agent_port=container.agent_service,
        telemetry=container.telemetry,
        mcp_public_url=container.settings.mcp_public_url,
        replica_id=container.settings.replica_id,
        mcp_allowed_hosts=container.settings.mcp_allowed_hosts,
        default_locale=container.settings.default_locale,
        registry=container.telemetry.registry,
    )
