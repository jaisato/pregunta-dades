"""Application ports (hexagonal boundaries implemented by infrastructure adapters)."""

from __future__ import annotations

from typing import Any, Protocol

from pregunta_dades.domain.models import (
    AgentAnswer,
    ComponentHealth,
    LineageGraph,
    Locale,
    MetricSpec,
    QueryPlan,
    SecurityPrincipal,
)


class ReadinessProbe(Protocol):
    """Port for checking readiness of an infrastructure dependency."""

    @property
    def component_name(self) -> str: ...

    async def check(self) -> ComponentHealth: ...


class OAuthTokenPort(Protocol):
    """Port for OAuth 2.1 Resource Server RS256 JWKS verification and dev/demo token issuance."""

    @property
    def issuer_url(self) -> str: ...

    @property
    def resource_audience(self) -> str: ...

    @property
    def dev_issuer_enabled(self) -> bool: ...

    def jwks_document(self) -> dict[str, Any]: ...

    def mint_token(self, principal: SecurityPrincipal, *, ttl_seconds: int = 3600) -> str: ...

    async def verify_access_token(self, token: str) -> SecurityPrincipal | None: ...


class SemanticLayerPort(Protocol):
    """Port for querying governed metrics with RLS/CLS enforcement."""

    @property
    def catalog_version(self) -> str: ...

    def list_all_catalog_metrics(self) -> tuple[MetricSpec, ...]: ...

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
        granularity: str | None = None,
        filters: dict[str, str | list[str]] | None = None,
        order_by: str | None = None,
        order_desc: bool = True,
        limit: int = 100,
    ) -> dict[str, Any]: ...

    async def preview_dimension_values(
        self,
        principal: SecurityPrincipal,
        dimension_name: str,
        *,
        search: str | None = None,
        limit: int = 25,
    ) -> tuple[str, ...]: ...


class LineagePort(Protocol):
    """Port for resolving metric-to-source lineage across Cube and dbt artifacts."""

    async def explain_lineage(
        self, principal: SecurityPrincipal, metric_name: str, locale: Locale
    ) -> LineageGraph: ...


class SandboxSqlPort(Protocol):
    """Port for AST-validated read-only exploratory SQL fallback over RLS views."""

    async def execute_readonly_select(
        self, principal: SecurityPrincipal, sql_query: str, *, limit: int = 50
    ) -> dict[str, Any]: ...


class PlannerPort(Protocol):
    """Port for routing natural-language questions into governed or exploratory plans."""

    async def plan(
        self,
        question: str,
        locale: Locale,
        principal: SecurityPrincipal,
        catalog_metrics: tuple[MetricSpec, ...],
        *,
        sandbox_sql: str | None = None,
    ) -> QueryPlan: ...


class AnalyticalAgentPort(Protocol):
    """Port for executing the governed analytical LangGraph workflow end-to-end."""

    async def ask(
        self,
        principal: SecurityPrincipal,
        question: str,
        *,
        locale: Locale | None = None,
        sandbox_sql: str | None = None,
        trace_id: str | None = None,
    ) -> AgentAnswer: ...
