"""Application ports (hexagonal boundaries implemented by infrastructure adapters)."""

from __future__ import annotations

from typing import Any, Protocol

from pregunta_dades.domain.models import (
    ComponentHealth,
    LineageGraph,
    Locale,
    MetricSpec,
    SecurityPrincipal,
)


class ReadinessProbe(Protocol):
    """Port for checking readiness of an infrastructure dependency."""

    @property
    def component_name(self) -> str: ...

    async def check(self) -> ComponentHealth: ...


class SemanticLayerPort(Protocol):
    """Port for querying governed metrics with RLS/CLS enforcement (implemented in Phase 1)."""

    async def list_metrics(
        self,
        principal: SecurityPrincipal,
        *,
        domain: str | None = None,
        search: str | None = None,
    ) -> tuple[MetricSpec, ...]: ...

    async def query_metric(
        self,
        principal: SecurityPrincipal,
        *,
        metrics: tuple[str, ...],
        dimensions: tuple[str, ...] = (),
        filters: dict[str, Any] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]: ...


class LineagePort(Protocol):
    """Port for resolving metric-to-source lineage across Cube and dbt artifacts."""

    async def explain_lineage(
        self, principal: SecurityPrincipal, metric_name: str, locale: Locale
    ) -> LineageGraph: ...


class SandboxSqlPort(Protocol):
    """Port for AST-validated read-only exploratory SQL fallback over RLS views."""

    async def execute_readonly_select(
        self, principal: SecurityPrincipal, sql_query: str, *, limit: int = 50
    ) -> list[dict[str, Any]]: ...
