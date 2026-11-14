"""Application use-case service orchestrating governed semantic queries, lineage, and RBAC roles."""

from __future__ import annotations

from typing import Any

from pregunta_dades.application.ports import LineagePort, SemanticLayerPort
from pregunta_dades.domain.errors import InvalidMetricQueryError
from pregunta_dades.domain.models import (
    LineageGraph,
    Locale,
    MetricSpec,
    RegionScope,
    Scope,
    SecurityPrincipal,
)

BUILT_IN_ROLES: dict[str, SecurityPrincipal] = {
    "public_analyst": SecurityPrincipal(
        subject="role:public_analyst",
        display_name="Analista Públic / Analista Público",
        tenant_id="cat-transit-public",
        scopes=frozenset({Scope.METRICS_READ, Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.ALL}),
    ),
    "barcelona_operator": SecurityPrincipal(
        subject="role:barcelona_operator",
        display_name="Operador Territorial AMB Barcelona",
        tenant_id="cat-transit-amb",
        scopes=frozenset({Scope.METRICS_READ, Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.BARCELONA_AMB}),
    ),
    "girona_operator": SecurityPrincipal(
        subject="role:girona_operator",
        display_name="Operador Territorial Girona",
        tenant_id="cat-transit-girona",
        scopes=frozenset({Scope.METRICS_READ, Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.GIRONA}),
    ),
    "ops_admin": SecurityPrincipal(
        subject="role:ops_admin",
        display_name="Direcció d'Operacions i Finances",
        tenant_id="cat-transit-ops",
        scopes=frozenset(
            {
                Scope.METRICS_READ,
                Scope.LINEAGE_READ,
                Scope.METRICS_FINANCE,
                Scope.SQL_SANDBOX,
            }
        ),
        allowed_regions=frozenset({RegionScope.ALL}),
    ),
}


def resolve_role_principal(role_name: str) -> SecurityPrincipal:
    """Resolve one of the governed RBAC personas by name."""
    principal = BUILT_IN_ROLES.get(role_name.strip().lower())
    if principal is None:
        valid = ", ".join(sorted(BUILT_IN_ROLES))
        raise InvalidMetricQueryError(f"Unknown role '{role_name}'. Valid roles: {valid}.")
    return principal


class SemanticQueryService:
    """Application use case coordinating semantic catalog queries and dbt lineage lookups."""

    def __init__(self, semantic_port: SemanticLayerPort, lineage_port: LineagePort) -> None:
        self._semantic = semantic_port
        self._lineage = lineage_port

    @property
    def catalog_version(self) -> str:
        return self._semantic.catalog_version

    def list_all_catalog_metrics(self) -> tuple[MetricSpec, ...]:
        return self._semantic.list_all_catalog_metrics()

    async def list_metrics(
        self,
        principal: SecurityPrincipal,
        *,
        domain: str | None = None,
        search: str | None = None,
    ) -> tuple[MetricSpec, ...]:
        return await self._semantic.list_metrics(principal, domain=domain, search=search)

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
    ) -> dict[str, Any]:
        return await self._semantic.query_metric(
            principal,
            metrics=metrics,
            dimensions=dimensions,
            granularity=granularity,
            filters=filters,
            order_by=order_by,
            order_desc=order_desc,
            limit=limit,
        )

    async def preview_dimension_values(
        self,
        principal: SecurityPrincipal,
        dimension_name: str,
        *,
        search: str | None = None,
        limit: int = 25,
    ) -> tuple[str, ...]:
        return await self._semantic.preview_dimension_values(
            principal,
            dimension_name,
            search=search,
            limit=limit,
        )

    async def explain_lineage(
        self,
        principal: SecurityPrincipal,
        metric_name: str,
        locale: Locale = Locale.CA,
    ) -> LineageGraph:
        return await self._lineage.explain_lineage(principal, metric_name, locale)
