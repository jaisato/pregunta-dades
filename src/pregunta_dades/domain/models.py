"""Pure domain entities and governance invariants (CLS, RLS, numeric bounds, i18n, health)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pregunta_dades.domain.errors import (
    MetricValueOutOfBoundsError,
    UnauthorizedMetricAccessError,
    UnauthorizedRegionAccessError,
)


class Locale(StrEnum):
    """Supported interaction and catalog locales."""

    CA = "ca"
    ES = "es"
    EN = "en"

    @classmethod
    def from_raw(cls, raw: str | None, default: Locale | None = None) -> Locale:
        fallback = default if default is not None else cls.CA
        if not raw:
            return fallback
        normalized = raw.strip().lower().split(",")[0].split("-")[0].split("_")[0]
        for candidate in cls:
            if candidate.value == normalized:
                return candidate
        return fallback


class GovernanceBadge(StrEnum):
    """Explicit epistemic classification attached to every analytical answer."""

    GOVERNED_METRIC = "GOVERNED_METRIC"
    SANDBOX_EXPLORATORY = "SANDBOX_EXPLORATORY"
    ABSTAINED = "ABSTAINED"


class Scope(StrEnum):
    """OAuth 2.1 / RBAC capability scopes enforced identically across MCP and REST."""

    METRICS_READ = "metrics:read"
    LINEAGE_READ = "lineage:read"
    METRICS_FINANCE = "metrics:finance"
    SQL_SANDBOX = "sql:sandbox"


class RegionScope(StrEnum):
    """Catalan territorial Row-Level Security (RLS) scopes."""

    ALL = "all"
    BARCELONA_AMB = "barcelona_amb"
    GIRONA = "girona"
    TARRAGONA = "tarragona"
    LLEIDA = "lleida"


@dataclass(frozen=True, slots=True)
class LocalizedText:
    """Trilingual text bundle for governed catalog definitions and UI copy."""

    ca: str
    es: str
    en: str

    def for_locale(self, locale: Locale) -> str:
        if locale is Locale.CA:
            return self.ca
        if locale is Locale.ES:
            return self.es
        return self.en


@dataclass(frozen=True, slots=True)
class MetricValueBounds:
    """Plausibility bounds checked by the deterministic post-query verifier."""

    min_value: float | None = None
    max_value: float | None = None

    def __post_init__(self) -> None:
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError("min_value cannot exceed max_value")

    def ensure_valid(self, metric_name: str, value: float) -> None:
        if math.isnan(value) or math.isinf(value):
            raise MetricValueOutOfBoundsError(metric_name, value, "value is NaN or infinite")
        if self.min_value is not None and value < self.min_value:
            raise MetricValueOutOfBoundsError(metric_name, value, f"below minimum {self.min_value}")
        if self.max_value is not None and value > self.max_value:
            raise MetricValueOutOfBoundsError(metric_name, value, f"above maximum {self.max_value}")


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """Canonical specification of a governed KPI in the semantic layer."""

    name: str
    domain: str
    title: LocalizedText
    description: LocalizedText
    unit: str
    allowed_dimensions: tuple[str, ...]
    allowed_granularities: tuple[str, ...]
    required_scopes: frozenset[Scope]
    bounds: MetricValueBounds
    synonyms: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SecurityPrincipal:
    """Authenticated caller identity with CLS scopes and RLS territorial claims."""

    subject: str
    display_name: str
    tenant_id: str
    scopes: frozenset[Scope]
    allowed_regions: frozenset[RegionScope]

    def has_scope(self, scope: Scope) -> bool:
        return scope in self.scopes

    def can_access_metric(self, metric: MetricSpec) -> bool:
        return metric.required_scopes.issubset(self.scopes)

    def ensure_metric_access(self, metric: MetricSpec) -> None:
        missing = tuple(sorted(scope.value for scope in (metric.required_scopes - self.scopes)))
        if missing:
            raise UnauthorizedMetricAccessError(metric.name, missing)

    def effective_regions(self) -> tuple[RegionScope, ...]:
        if RegionScope.ALL in self.allowed_regions:
            return (
                RegionScope.BARCELONA_AMB,
                RegionScope.GIRONA,
                RegionScope.TARRAGONA,
                RegionScope.LLEIDA,
            )
        return tuple(sorted(self.allowed_regions, key=lambda r: r.value))

    def ensure_region_access(self, region: RegionScope) -> None:
        if RegionScope.ALL in self.allowed_regions:
            return
        if region not in self.allowed_regions:
            raise UnauthorizedRegionAccessError(region.value)


@dataclass(frozen=True, slots=True)
class LineageNode:
    """Single node in the metric-to-source data lineage graph."""

    node_id: str
    kind: str  # "metric" | "cube" | "dbt_model" | "source"
    name: str
    description: str
    license_name: str | None = None


@dataclass(frozen=True, slots=True)
class LineageGraph:
    """End-to-end lineage for a governed metric from Cube through dbt to public sources."""

    metric_name: str
    nodes: tuple[LineageNode, ...]
    dbt_tests_passed: int


@dataclass(frozen=True, slots=True)
class ComponentHealth:
    """Health check verdict of a single runtime dependency."""

    name: str
    healthy: bool
    latency_ms: float
    detail: str


@dataclass(frozen=True, slots=True)
class SystemHealthReport:
    """Aggregated readiness report across runtime probes."""

    service: str
    version: str
    environment: str
    phase: str
    components: tuple[ComponentHealth, ...]

    @property
    def ready(self) -> bool:
        return all(component.healthy for component in self.components)


class QueryRoute(StrEnum):
    """Execution route selected by the governed analytical planner."""

    GOVERNED_METRIC = "GOVERNED_METRIC"
    SANDBOX_EXPLORATORY = "SANDBOX_EXPLORATORY"
    ABSTAIN = "ABSTAIN"


@dataclass(frozen=True, slots=True)
class LlmUsage:
    """Token, FinOps EUR cost, cache, and fallback metadata of a single LLM invocation."""

    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_eur: float = 0.0
    cache_status: str = "bypass"
    fallback_used: bool = False


@dataclass(frozen=True, slots=True)
class NarrativeSynthesisResult:
    """Draft analytical prose produced by an LLM reformulator before deterministic verification."""

    text: str
    usage: LlmUsage


@dataclass(frozen=True, slots=True)
class QueryPlan:
    """Structured execution plan produced by the planner node."""

    route: QueryRoute
    locale: Locale
    metrics: tuple[str, ...] = ()
    dimensions: tuple[str, ...] = ()
    granularity: str | None = None
    filters: dict[str, str | list[str]] | None = None
    order_by: str | None = None
    order_desc: bool = True
    limit: int = 10
    sandbox_sql: str | None = None
    abstention_code: str | None = None
    abstention_reason: str | None = None
    http_status: int = 200
    llm_usage: LlmUsage | None = None


@dataclass(frozen=True, slots=True)
class AgentStepTrace:
    """Latency and status trace of a single LangGraph workflow node."""

    node: str
    status: str
    latency_ms: float
    detail: str


@dataclass(frozen=True, slots=True)
class VerificationVerdict:
    """Deterministic post-execution verification result attached to every answer."""

    passed: bool
    badge: GovernanceBadge
    checked_numbers: tuple[float, ...]
    bounds_verified: bool
    sql_attached: bool
    lineage_attached: bool
    prompt_injection_neutralized: bool
    issues: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AgentAnswer:
    """Final governed analytical response with audit trail, SQL, and dbt lineage."""

    question: str
    locale: Locale
    answer_text: str
    badge: GovernanceBadge
    metrics_used: tuple[str, ...]
    compiled_sql: str | None
    rows: tuple[dict[str, Any], ...]
    lineage: tuple[LineageGraph, ...]
    verification: VerificationVerdict
    steps: tuple[AgentStepTrace, ...]
    total_latency_ms: float
    estimated_cost_eur: float
    trace_id: str
    error_code: str | None = None
    http_status: int = 200
