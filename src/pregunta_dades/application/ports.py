"""Application ports (hexagonal boundaries implemented by infrastructure adapters)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Protocol

from pregunta_dades.domain.models import (
    AgentAnswer,
    ComponentHealth,
    GovernanceBadge,
    LineageGraph,
    LlmUsage,
    Locale,
    MetricSpec,
    NarrativeSynthesisResult,
    QueryPlan,
    SecurityPrincipal,
)

SpanAttributeValue = str | int | float | bool | Sequence[str]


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


class NarrativeSynthesizerPort(Protocol):
    """Port for optional bilingual (ca/es/en) LLM prose reformulation prior to verification."""

    @property
    def enabled(self) -> bool: ...

    async def reformulate(
        self,
        *,
        question: str,
        locale: Locale,
        badge: GovernanceBadge,
        specs: tuple[MetricSpec, ...],
        rows: tuple[dict[str, Any], ...],
        lineage: tuple[LineageGraph, ...],
        canonical_narrative: str,
    ) -> NarrativeSynthesisResult: ...


class SpanHandle(Protocol):
    """Port handle for annotating an active telemetry span with PII-scrubbed attributes."""

    def set_attribute(self, key: str, value: SpanAttributeValue) -> None: ...

    def record_error(self, code: str, message: str) -> None: ...


class TelemetryPort(Protocol):
    """Port for OpenTelemetry GenAI distributed tracing and Prometheus LLMOps metrics."""

    def start_span(
        self,
        name: str,
        *,
        kind: str = "internal",
        attributes: Mapping[str, SpanAttributeValue] | None = None,
        traceparent: str | None = None,
    ) -> AbstractContextManager[SpanHandle]: ...

    def current_traceparent(self) -> str | None: ...

    def current_trace_id(self) -> str | None: ...

    def record_llm_call(
        self,
        usage: LlmUsage,
        *,
        operation: str,
        status: str,
        duration_seconds: float,
    ) -> None: ...

    def record_mcp_tool_call(
        self,
        *,
        tool_name: str,
        status: str,
        replica_id: str,
        duration_seconds: float,
    ) -> None: ...


class NoOpSpanHandle:
    """Zero-overhead span handle used when telemetry is not wired."""

    def set_attribute(self, key: str, value: SpanAttributeValue) -> None:
        del key, value

    def record_error(self, code: str, message: str) -> None:
        del code, message


class NoOpTelemetry:
    """Default no-op TelemetryPort implementation preserving test isolation."""

    _HANDLE = NoOpSpanHandle()

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        kind: str = "internal",
        attributes: Mapping[str, SpanAttributeValue] | None = None,
        traceparent: str | None = None,
    ) -> Iterator[SpanHandle]:
        del name, kind, attributes, traceparent
        yield self._HANDLE

    def current_traceparent(self) -> str | None:
        return None

    def current_trace_id(self) -> str | None:
        return None

    def record_llm_call(
        self,
        usage: LlmUsage,
        *,
        operation: str,
        status: str,
        duration_seconds: float,
    ) -> None:
        del usage, operation, status, duration_seconds

    def record_mcp_tool_call(
        self,
        *,
        tool_name: str,
        status: str,
        replica_id: str,
        duration_seconds: float,
    ) -> None:
        del tool_name, status, replica_id, duration_seconds
