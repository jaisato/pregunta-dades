"""Stateless MCP 2026-07-28 server factory (`mcp>=2.3`) with OAuth 2.1 RS & ETag list caching."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from mcp.server import CacheHint, Server, ServerRequestContext
from mcp.server.auth.middleware.bearer_auth import RequireAuthMiddleware
from mcp.server.auth.routes import build_resource_metadata_url
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    GetPromptRequestParams,
    GetPromptResult,
    ListPromptsResult,
    ListResourcesResult,
    ListResourceTemplatesResult,
    ListToolsResult,
    PaginatedRequestParams,
    ReadResourceRequestParams,
    ReadResourceResult,
)
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.routing import Route

from pregunta_dades import __version__
from pregunta_dades.application.ports import NoOpTelemetry, OAuthTokenPort, TelemetryPort
from pregunta_dades.application.semantic import SemanticQueryService
from pregunta_dades.domain.models import Locale, SecurityPrincipal
from pregunta_dades.entrypoints.mcp.auth import (
    OAuthMcpTokenVerifier,
    context_from_mcp_request,
)
from pregunta_dades.entrypoints.mcp.etag import (
    McpStatelessGatewayMiddleware,
    ReplicaAndTraceMiddleware,
)
from pregunta_dades.entrypoints.mcp.tools import (
    build_tool_definitions,
    dispatch_governed_tool,
    get_governed_prompt,
    get_governed_tool_schema,
    list_governed_prompts,
    list_governed_resource_templates,
    list_governed_resources,
    read_governed_resource,
)

MCP_SERVER_INSTRUCTIONS = (
    "Pregunta-li a les dades exposes 25 governed Catalan mobility, weather, demographic, and "
    "operations KPIs over a Cube Core + dbt-duckdb Semantic Layer. Always discover KPIs with "
    "list_metrics, inspect valid filters with preview_dimension_values, execute governed queries "
    "with query_metric, and cite provenance with explain_lineage. Never invent metric formulas."
)


def build_mcp_server(
    semantic_service: SemanticQueryService,
    *,
    default_locale: Locale = Locale.CA,
    fallback_principal: SecurityPrincipal | None = None,
    telemetry: TelemetryPort | None = None,
    replica_id: str = "mcp-1",
) -> Server[Any]:
    """Create the low-level stateless MCP 2026-07-28 server bound to `SemanticQueryService`."""
    tools_list = build_tool_definitions()
    tel: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()

    async def on_list_tools(
        _ctx: ServerRequestContext[Any], _params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=tools_list)

    async def on_call_tool(ctx: ServerRequestContext[Any], params: CallToolRequestParams) -> CallToolResult:
        call_ctx = context_from_mcp_request(
            ctx,
            default_locale=default_locale,
            fallback_principal=fallback_principal,
        )
        return await dispatch_governed_tool(
            semantic_service,
            call_ctx,
            params.name,
            params.arguments,
            telemetry=tel,
            replica_id=replica_id,
        )

    async def on_list_resources(
        ctx: ServerRequestContext[Any], _params: PaginatedRequestParams | None
    ) -> ListResourcesResult:
        call_ctx = context_from_mcp_request(
            ctx,
            default_locale=default_locale,
            fallback_principal=fallback_principal,
        )
        return await list_governed_resources(semantic_service, call_ctx)

    async def on_list_resource_templates(
        _ctx: ServerRequestContext[Any], _params: PaginatedRequestParams | None
    ) -> ListResourceTemplatesResult:
        return list_governed_resource_templates()

    async def on_read_resource(
        ctx: ServerRequestContext[Any], params: ReadResourceRequestParams
    ) -> ReadResourceResult:
        call_ctx = context_from_mcp_request(
            ctx,
            default_locale=default_locale,
            fallback_principal=fallback_principal,
        )
        return await read_governed_resource(semantic_service, call_ctx, str(params.uri))

    async def on_list_prompts(
        _ctx: ServerRequestContext[Any], _params: PaginatedRequestParams | None
    ) -> ListPromptsResult:
        return list_governed_prompts()

    async def on_get_prompt(
        ctx: ServerRequestContext[Any], params: GetPromptRequestParams
    ) -> GetPromptResult:
        call_ctx = context_from_mcp_request(
            ctx,
            default_locale=default_locale,
            fallback_principal=fallback_principal,
        )
        return get_governed_prompt(params.name, params.arguments, call_ctx.locale)

    return Server(
        "pregunta-dades",
        version=__version__,
        title="Pregunta-li a les dades — Governed Semantic Layer MCP",
        description="Stateless MCP 2026-07-28 server over Cube Core & dbt-duckdb Gold marts.",
        instructions=MCP_SERVER_INSTRUCTIONS,
        cache_hints={
            "tools/list": CacheHint(ttl_ms=300_000, scope="private"),
            "resources/list": CacheHint(ttl_ms=300_000, scope="private"),
            "resources/templates/list": CacheHint(ttl_ms=300_000, scope="public"),
            "prompts/list": CacheHint(ttl_ms=300_000, scope="public"),
        },
        get_tool_input_schema=get_governed_tool_schema,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        on_list_resources=on_list_resources,
        on_list_resource_templates=on_list_resource_templates,
        on_read_resource=on_read_resource,
        on_list_prompts=on_list_prompts,
        on_get_prompt=on_get_prompt,
    )


def build_transport_security(allowed_hosts: Sequence[str]) -> TransportSecuritySettings:
    if "*" in allowed_hosts:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(allowed_hosts),
    )


def build_mcp_http_app(
    mcp_server: Server[Any],
    semantic_service: SemanticQueryService,
    oauth_port: OAuthTokenPort,
    *,
    mcp_public_url: str,
    default_locale: Locale = Locale.CA,
    replica_id: str = "mcp-1",
    allowed_hosts: Sequence[str] = ("*",),
) -> Starlette:
    """Build the stateless Streamable HTTP Starlette app protected by OAuth 2.1 + ETag gateway."""
    issuer = oauth_port.issuer_url
    resource_url = mcp_public_url.rstrip("/")
    metadata_url = str(build_resource_metadata_url(AnyHttpUrl(resource_url)))

    starlette_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=build_transport_security(allowed_hosts),
        token_verifier=OAuthMcpTokenVerifier(oauth_port),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(issuer),
            resource_server_url=AnyHttpUrl(resource_url),
            required_scopes=["metrics:read"],
            validate_token_resource=True,
        ),
    )

    # Inject our stateless governance + ETag/304 middleware directly inside RequireAuthMiddleware
    for route in starlette_app.routes:
        if (
            isinstance(route, Route)
            and route.path == "/mcp"
            and isinstance(route.app, RequireAuthMiddleware)
        ):
            route.app.app = McpStatelessGatewayMiddleware(
                route.app.app,
                semantic_service=semantic_service,
                default_locale=default_locale,
                replica_id=replica_id,
                resource_metadata_url=metadata_url,
            )

    starlette_app.add_middleware(ReplicaAndTraceMiddleware, replica_id=replica_id)
    return starlette_app
