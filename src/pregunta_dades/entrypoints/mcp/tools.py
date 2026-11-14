"""Governed MCP 2026-07-28 tools (`x-mcp-header` schemas), resources, and bilingual prompts."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from typing import Any

from mcp.shared.exceptions import MCPError
from mcp.types import (
    INVALID_PARAMS,
    CallToolResult,
    GetPromptResult,
    ListPromptsResult,
    ListResourcesResult,
    ListResourceTemplatesResult,
    Prompt,
    PromptArgument,
    PromptMessage,
    ReadResourceResult,
    Resource,
    ResourceTemplate,
    TextContent,
    TextResourceContents,
    Tool,
    ToolAnnotations,
)

from pregunta_dades.application.ports import NoOpTelemetry, TelemetryPort
from pregunta_dades.application.semantic import SemanticQueryService
from pregunta_dades.domain.errors import (
    DomainError,
    MetricNotFoundError,
    UnauthorizedMetricAccessError,
    UnauthorizedRegionAccessError,
)
from pregunta_dades.domain.models import GovernanceBadge, Locale
from pregunta_dades.entrypoints.mcp.auth import McpCallContext

_LINEAGE_URI_RE = re.compile(r"^semantic://metrics/(?P<metric_name>[a-z0-9_]+)/lineage$")
CATALOG_RESOURCE_URI = "semantic://catalog/metrics"

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "list_metrics": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "domain": {
                "type": "string",
                "description": "Optional semantic domain filter (e.g. punctuality, weather_impact).",
                "x-mcp-header": "Domain",
            },
            "search": {
                "type": "string",
                "description": "Accent-insensitive trilingual search query (ca/es/en).",
            },
            "locale": {
                "type": "string",
                "enum": ["ca", "es", "en"],
                "description": "Catalog localization language (defaults to X-Locale header or ca).",
                "x-mcp-header": "Locale",
            },
        },
    },
    "query_metric": {
        "type": "object",
        "additionalProperties": False,
        "required": ["metrics"],
        "properties": {
            "metrics": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 6,
                "description": "Governed KPI names belonging to the same semantic cube.",
            },
            "dimensions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional grouping dimensions allowed by the metric catalog.",
            },
            "granularity": {
                "type": "string",
                "description": "Optional time bucket (e.g. day, month).",
                "x-mcp-header": "Granularity",
            },
            "filters": {
                "type": "object",
                "additionalProperties": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
                "description": "Equality filters over allowed dimensions (e.g. {'line_id': 'R2'}).",
            },
            "order_by": {
                "type": "string",
                "description": "Metric or selected dimension to sort by.",
            },
            "order_desc": {
                "type": "boolean",
                "description": "Sort descending when true (default).",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 500,
                "description": "Maximum rows returned (1..500).",
            },
        },
    },
    "explain_lineage": {
        "type": "object",
        "additionalProperties": False,
        "required": ["metric_name"],
        "properties": {
            "metric_name": {
                "type": "string",
                "description": "Governed metric identifier to inspect end-to-end lineage.",
                "x-mcp-header": "Metric-Name",
            },
            "locale": {
                "type": "string",
                "enum": ["ca", "es", "en"],
                "description": "Localization language for metric descriptions.",
                "x-mcp-header": "Locale",
            },
        },
    },
    "preview_dimension_values": {
        "type": "object",
        "additionalProperties": False,
        "required": ["dimension_name"],
        "properties": {
            "dimension_name": {
                "type": "string",
                "description": "Governed dimension name (e.g. line_id, stop_name, comarca).",
                "x-mcp-header": "Dimension-Name",
            },
            "search": {
                "type": "string",
                "description": "Optional case-insensitive substring filter.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "description": "Maximum distinct values returned (1..100).",
            },
        },
    },
}

_READONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def get_governed_tool_schema(tool_name: str) -> Mapping[str, Any] | None:
    """Return the JSON Schema 2020-12 input definition for MCP `x-mcp-header` validation."""
    return TOOL_SCHEMAS.get(tool_name)


def build_tool_definitions() -> list[Tool]:
    """Return the 4 governed semantic MCP tools."""
    return [
        Tool(
            name="list_metrics",
            title="List Governed Metrics",
            description=(
                "List KPIs in the governed Semantic Layer visible to the caller's OAuth 2.1 scopes "
                "(CLS-filtered), localized in Catalan, Spanish, or English."
            ),
            input_schema=TOOL_SCHEMAS["list_metrics"],
            annotations=_READONLY_ANNOTATIONS,
        ),
        Tool(
            name="query_metric",
            title="Query Governed Metric",
            description=(
                "Execute a deterministic KPI query against the governed Semantic Layer (Cube/DuckDB) "
                "with automatic Row-Level Security (RLS), Column-Level Security (CLS), "
                "and range verification."
            ),
            input_schema=TOOL_SCHEMAS["query_metric"],
            annotations=_READONLY_ANNOTATIONS,
        ),
        Tool(
            name="explain_lineage",
            title="Explain Metric Lineage",
            description=(
                "Trace a governed metric from Cube Core through dbt Gold/Staging models back to "
                "public open-data sources (CC BY 4.0) and passed dbt data quality tests."
            ),
            input_schema=TOOL_SCHEMAS["explain_lineage"],
            annotations=_READONLY_ANNOTATIONS,
        ),
        Tool(
            name="preview_dimension_values",
            title="Preview Dimension Values",
            description=(
                "Preview valid dimension members filtered by the caller's territorial RLS claims "
                "before constructing a governed metric query."
            ),
            input_schema=TOOL_SCHEMAS["preview_dimension_values"],
            annotations=_READONLY_ANNOTATIONS,
        ),
    ]


def _status_for_domain_error(exc: DomainError) -> int:
    if isinstance(exc, UnauthorizedMetricAccessError | UnauthorizedRegionAccessError):
        return 403
    if isinstance(exc, MetricNotFoundError):
        return 404
    return 400


def _ok_tool_result(payload: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structured_content=payload,
        is_error=False,
    )


def _err_tool_result(exc: DomainError, call_ctx: McpCallContext) -> CallToolResult:
    payload: dict[str, Any] = {
        "error": exc.code,
        "status": _status_for_domain_error(exc),
        "message": exc.message,
        "trace_id": call_ctx.trace_id,
    }
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structured_content=payload,
        is_error=True,
    )


def _parse_filters(raw: Any) -> dict[str, str | list[str]] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise DomainError("invalid_metric_query", "'filters' must be a JSON object.")
    parsed: dict[str, str | list[str]] = {}
    for key, val in raw.items():
        if isinstance(val, str):
            parsed[str(key)] = val
        elif isinstance(val, list) and all(isinstance(x, str) for x in val):
            parsed[str(key)] = [str(x) for x in val]
        else:
            raise DomainError(
                "invalid_metric_query",
                f"Filter '{key}' value must be a string or list of strings.",
            )
    return parsed


async def dispatch_governed_tool(
    semantic_service: SemanticQueryService,
    call_ctx: McpCallContext,
    tool_name: str,
    raw_arguments: Mapping[str, Any] | None,
    *,
    telemetry: TelemetryPort | None = None,
    replica_id: str = "mcp-1",
) -> CallToolResult:
    """Execute one of the 4 governed tools propagating OAuth RLS/CLS, locale, and trace ID."""
    started = time.perf_counter()
    tel: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()
    args = dict(raw_arguments) if raw_arguments is not None else {}
    loc_arg = args.get("locale")
    locale = (
        Locale.from_raw(str(loc_arg), default=call_ctx.locale)
        if isinstance(loc_arg, str)
        else call_ctx.locale
    )
    rls_regions = tuple(r.value for r in call_ctx.principal.effective_regions())

    with tel.start_span(
        f"mcp.tool.{tool_name}",
        kind="server",
        attributes={
            "mcp.tool.name": tool_name,
            "mcp.replica.id": replica_id,
            "semantic.locale": locale.value,
            "semantic.rls.regions": rls_regions,
        },
    ) as span:
        try:
            if tool_name == "list_metrics":
                domain = str(args["domain"]) if args.get("domain") is not None else None
                search = str(args["search"]) if args.get("search") is not None else None
                specs = await semantic_service.list_metrics(
                    call_ctx.principal, domain=domain, search=search
                )
                span.set_attribute("semantic.metric.count", len(specs))
                tel.record_mcp_tool_call(
                    tool_name=tool_name,
                    status="ok",
                    replica_id=replica_id,
                    duration_seconds=time.perf_counter() - started,
                )
                return _ok_tool_result(
                    {
                        "catalog_version": semantic_service.catalog_version,
                        "locale": locale.value,
                        "tenant_id": call_ctx.principal.tenant_id,
                        "trace_id": call_ctx.trace_id,
                        "count": len(specs),
                        "metrics": [
                            {
                                "name": s.name,
                                "domain": s.domain,
                                "title": s.title.for_locale(locale),
                                "description": s.description.for_locale(locale),
                                "unit": s.unit,
                                "allowed_dimensions": list(s.allowed_dimensions),
                                "allowed_granularities": list(s.allowed_granularities),
                                "bounds": {
                                    "min_value": s.bounds.min_value,
                                    "max_value": s.bounds.max_value,
                                },
                            }
                            for s in specs
                        ],
                    }
                )

            if tool_name == "query_metric":
                raw_metrics = args.get("metrics")
                if not isinstance(raw_metrics, list) or not raw_metrics:
                    raise DomainError("invalid_metric_query", "'metrics' must be a non-empty list.")
                raw_dims = args.get("dimensions") or []
                if not isinstance(raw_dims, list):
                    raise DomainError("invalid_metric_query", "'dimensions' must be a list of strings.")
                gran = str(args["granularity"]) if args.get("granularity") is not None else None
                order_by = str(args["order_by"]) if args.get("order_by") is not None else None
                order_desc = bool(args.get("order_desc", True))
                limit = int(args.get("limit", 100))
                filters = _parse_filters(args.get("filters"))
                metric_tuple = tuple(str(m) for m in raw_metrics)
                span.set_attribute("semantic.metric.names", metric_tuple)
                span.set_attribute("semantic.governance.badge", GovernanceBadge.GOVERNED_METRIC.value)

                result = await semantic_service.query_metric(
                    call_ctx.principal,
                    metrics=metric_tuple,
                    dimensions=tuple(str(d) for d in raw_dims),
                    granularity=gran,
                    filters=filters,
                    order_by=order_by,
                    order_desc=order_desc,
                    limit=limit,
                )
                tel.record_mcp_tool_call(
                    tool_name=tool_name,
                    status="ok",
                    replica_id=replica_id,
                    duration_seconds=time.perf_counter() - started,
                )
                return _ok_tool_result(
                    {
                        **result,
                        "governance_badge": GovernanceBadge.GOVERNED_METRIC.value,
                        "tenant_id": call_ctx.principal.tenant_id,
                        "locale": locale.value,
                        "trace_id": call_ctx.trace_id,
                    }
                )

            if tool_name == "explain_lineage":
                metric_name = str(args.get("metric_name") or "").strip()
                if not metric_name:
                    raise DomainError("invalid_metric_query", "'metric_name' is required.")
                span.set_attribute("semantic.metric.names", (metric_name,))
                graph = await semantic_service.explain_lineage(call_ctx.principal, metric_name, locale)
                tel.record_mcp_tool_call(
                    tool_name=tool_name,
                    status="ok",
                    replica_id=replica_id,
                    duration_seconds=time.perf_counter() - started,
                )
                return _ok_tool_result(
                    {
                        "metric_name": graph.metric_name,
                        "locale": locale.value,
                        "dbt_tests_passed": graph.dbt_tests_passed,
                        "trace_id": call_ctx.trace_id,
                        "nodes": [
                            {
                                "node_id": n.node_id,
                                "kind": n.kind,
                                "name": n.name,
                                "description": n.description,
                                "license": n.license_name,
                            }
                            for n in graph.nodes
                        ],
                    }
                )

            if tool_name == "preview_dimension_values":
                dim_name = str(args.get("dimension_name") or "").strip()
                if not dim_name:
                    raise DomainError("invalid_metric_query", "'dimension_name' is required.")
                search = str(args["search"]) if args.get("search") is not None else None
                limit = int(args.get("limit", 25))
                values = await semantic_service.preview_dimension_values(
                    call_ctx.principal, dim_name, search=search, limit=limit
                )
                tel.record_mcp_tool_call(
                    tool_name=tool_name,
                    status="ok",
                    replica_id=replica_id,
                    duration_seconds=time.perf_counter() - started,
                )
                return _ok_tool_result(
                    {
                        "dimension_name": dim_name,
                        "tenant_id": call_ctx.principal.tenant_id,
                        "trace_id": call_ctx.trace_id,
                        "count": len(values),
                        "values": list(values),
                    }
                )

            tel.record_mcp_tool_call(
                tool_name=tool_name,
                status="error",
                replica_id=replica_id,
                duration_seconds=time.perf_counter() - started,
            )
            raise MCPError(INVALID_PARAMS, f"Unknown governed tool '{tool_name}'.")
        except DomainError as exc:
            span.record_error(exc.code, exc.message)
            tel.record_mcp_tool_call(
                tool_name=tool_name,
                status=f"err_{_status_for_domain_error(exc)}",
                replica_id=replica_id,
                duration_seconds=time.perf_counter() - started,
            )
            return _err_tool_result(exc, call_ctx)


async def list_governed_resources(
    semantic_service: SemanticQueryService, call_ctx: McpCallContext
) -> ListResourcesResult:
    specs = await semantic_service.list_metrics(call_ctx.principal)
    return ListResourcesResult(
        resources=[
            Resource(
                uri=CATALOG_RESOURCE_URI,
                name="semantic_catalog",
                title="Governed Semantic Catalog",
                description=(
                    f"{len(specs)} governed KPIs visible to {call_ctx.principal.subject} "
                    f"(v={semantic_service.catalog_version})"
                ),
                mime_type="application/json",
            )
        ]
    )


def list_governed_resource_templates() -> ListResourceTemplatesResult:
    return ListResourceTemplatesResult(
        resource_templates=[
            ResourceTemplate(
                uri_template="semantic://metrics/{metric_name}/lineage",
                name="metric_lineage",
                title="Governed Metric Lineage",
                description="End-to-end Cube + dbt Gold + public open-data lineage for a metric.",
                mime_type="application/json",
            )
        ]
    )


async def read_governed_resource(
    semantic_service: SemanticQueryService, call_ctx: McpCallContext, uri: str
) -> ReadResourceResult:
    if uri == CATALOG_RESOURCE_URI:
        specs = await semantic_service.list_metrics(call_ctx.principal)
        catalog_payload: dict[str, Any] = {
            "catalog_version": semantic_service.catalog_version,
            "locale": call_ctx.locale.value,
            "metrics": [
                {
                    "name": s.name,
                    "domain": s.domain,
                    "title": s.title.for_locale(call_ctx.locale),
                    "unit": s.unit,
                }
                for s in specs
            ],
        }
        return ReadResourceResult(
            contents=[
                TextResourceContents(
                    uri=uri,
                    mime_type="application/json",
                    text=json.dumps(catalog_payload, ensure_ascii=False),
                )
            ]
        )

    match = _LINEAGE_URI_RE.match(uri)
    if match:
        metric_name = match.group("metric_name")
        try:
            graph = await semantic_service.explain_lineage(call_ctx.principal, metric_name, call_ctx.locale)
        except DomainError as exc:
            raise MCPError(INVALID_PARAMS, exc.message, {"code": exc.code}) from exc
        lineage_payload: dict[str, Any] = {
            "metric_name": graph.metric_name,
            "dbt_tests_passed": graph.dbt_tests_passed,
            "nodes": [
                {
                    "node_id": n.node_id,
                    "kind": n.kind,
                    "name": n.name,
                    "license": n.license_name,
                }
                for n in graph.nodes
            ],
        }
        return ReadResourceResult(
            contents=[
                TextResourceContents(
                    uri=uri,
                    mime_type="application/json",
                    text=json.dumps(lineage_payload, ensure_ascii=False),
                )
            ]
        )

    raise MCPError(INVALID_PARAMS, f"Unsupported governed resource URI '{uri}'.")


def list_governed_prompts() -> ListPromptsResult:
    return ListPromptsResult(
        prompts=[
            Prompt(
                name="governed_kpi_analysis",
                title="Governed Bilingual KPI Analysis",
                description="Structured prompt enforcing Semantic Layer tool usage without free SQL.",
                arguments=[
                    PromptArgument(
                        name="question",
                        description="Analytical question in Catalan, Spanish, or English.",
                        required=True,
                    ),
                    PromptArgument(
                        name="locale",
                        description="Target response language (ca, es, en).",
                        required=False,
                    ),
                ],
            )
        ]
    )


def get_governed_prompt(
    name: str, arguments: Mapping[str, str] | None, default_locale: Locale
) -> GetPromptResult:
    if name != "governed_kpi_analysis":
        raise MCPError(INVALID_PARAMS, f"Unknown prompt '{name}'.")
    args = arguments or {}
    question = args.get("question") or ""
    loc = Locale.from_raw(args.get("locale"), default=default_locale)
    instructions_by_locale = {
        Locale.CA: (
            "Respon exclusivament utilitzant les eines governades `list_metrics`, "
            "`query_metric` i `explain_lineage`. Si cap mètrica cobreix la pregunta, "
            "digues explícitament que no consta al catàleg governat."
        ),
        Locale.ES: (
            "Responde exclusivamente utilizando las herramientas gobernadas `list_metrics`, "
            "`query_metric` y `explain_lineage`. Si ninguna métrica cubre la pregunta, "
            "indica explícitamente que no figura en el catálogo gobernado."
        ),
        Locale.EN: (
            "Answer exclusively using the governed tools `list_metrics`, `query_metric`, "
            "and `explain_lineage`. Abstain if no governed metric covers the question."
        ),
    }
    text = f"{instructions_by_locale[loc]}\n\nPregunta: {question}"
    return GetPromptResult(
        description="Governed Semantic Layer analytical instruction",
        messages=[PromptMessage(role="user", content=TextContent(type="text", text=text))],
    )
