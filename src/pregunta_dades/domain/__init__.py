"""Domain layer public exports."""

from __future__ import annotations

from pregunta_dades.domain.errors import (
    DomainError,
    InvalidMetricQueryError,
    MetricNotFoundError,
    MetricValueOutOfBoundsError,
    UnauthorizedMetricAccessError,
    UnauthorizedRegionAccessError,
)
from pregunta_dades.domain.models import (
    ComponentHealth,
    GovernanceBadge,
    LineageGraph,
    LineageNode,
    Locale,
    LocalizedText,
    MetricSpec,
    MetricValueBounds,
    RegionScope,
    Scope,
    SecurityPrincipal,
    SystemHealthReport,
)

__all__ = [
    "ComponentHealth",
    "DomainError",
    "GovernanceBadge",
    "InvalidMetricQueryError",
    "LineageGraph",
    "LineageNode",
    "Locale",
    "LocalizedText",
    "MetricNotFoundError",
    "MetricSpec",
    "MetricValueBounds",
    "MetricValueOutOfBoundsError",
    "RegionScope",
    "Scope",
    "SecurityPrincipal",
    "SystemHealthReport",
    "UnauthorizedMetricAccessError",
    "UnauthorizedRegionAccessError",
]
