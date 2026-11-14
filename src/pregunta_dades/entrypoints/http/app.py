"""FastAPI HTTP entrypoint: probes, Prometheus, OAuth 2.1 RFC 9728, REST `/api/v1/ask`, UI, and `/mcp`."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.application.ports import (
    AnalyticalAgentPort,
    NoOpTelemetry,
    OAuthTokenPort,
    TelemetryPort,
)
from pregunta_dades.application.semantic import SemanticQueryService, resolve_role_principal
from pregunta_dades.domain.errors import DomainError
from pregunta_dades.domain.models import AgentAnswer, Locale, SecurityPrincipal
from pregunta_dades.entrypoints.http.ui import WORKSPACE_APP_JS, render_workspace_html
from pregunta_dades.entrypoints.mcp.auth import extract_trace_id
from pregunta_dades.entrypoints.mcp.server import build_mcp_http_app, build_mcp_server

_SUPPORTED_OAUTH_SCOPES = ("metrics:read", "lineage:read", "metrics:finance", "sql:sandbox")


class DemoTokenRequest(BaseModel):
    """Request payload for local/CI OAuth 2.1 RS256 demo token issuance."""

    role: str = Field(default="public_analyst", min_length=1, max_length=64)
    ttl_seconds: int = Field(default=3600, ge=60, le=86400)


class AskRequest(BaseModel):
    """Request payload for governed natural-language analytical queries."""

    question: str = Field(..., min_length=1, max_length=2000)
    locale: str | None = Field(default=None, max_length=12)
    role: str = Field(default="public_analyst", min_length=1, max_length=64)
    sandbox_sql: str | None = Field(default=None, max_length=4096)


def serialize_agent_answer(answer: AgentAnswer, *, replica_id: str) -> dict[str, Any]:
    """Serialize `AgentAnswer` into a stable JSON response envelope."""
    return {
        "question": answer.question,
        "locale": answer.locale.value,
        "answer_text": answer.answer_text,
        "badge": answer.badge.value,
        "metrics_used": list(answer.metrics_used),
        "compiled_sql": answer.compiled_sql,
        "row_count": len(answer.rows),
        "rows": list(answer.rows),
        "lineage": [
            {
                "metric_name": g.metric_name,
                "dbt_tests_passed": g.dbt_tests_passed,
                "nodes": [
                    {
                        "node_id": n.node_id,
                        "kind": n.kind,
                        "name": n.name,
                        "description": n.description,
                        "license": n.license_name,
                    }
                    for n in g.nodes
                ],
            }
            for g in answer.lineage
        ],
        "verification": {
            "passed": answer.verification.passed,
            "badge": answer.verification.badge.value,
            "checked_numbers": list(answer.verification.checked_numbers),
            "bounds_verified": answer.verification.bounds_verified,
            "sql_attached": answer.verification.sql_attached,
            "lineage_attached": answer.verification.lineage_attached,
            "prompt_injection_neutralized": answer.verification.prompt_injection_neutralized,
            "issues": list(answer.verification.issues),
        },
        "steps": [
            {
                "node": st.node,
                "status": st.status,
                "latency_ms": st.latency_ms,
                "detail": st.detail,
            }
            for st in answer.steps
        ],
        "total_latency_ms": answer.total_latency_ms,
        "estimated_cost_eur": answer.estimated_cost_eur,
        "replica": replica_id,
        "trace_id": answer.trace_id,
        "error_code": answer.error_code,
    }


def _merge_headers(
    headers: list[tuple[bytes, bytes]], extra: list[tuple[bytes, bytes]]
) -> list[tuple[bytes, bytes]]:
    existing = {k.lower() for k, _ in headers}
    merged = list(headers)
    for k, v in extra:
        if k.lower() not in existing:
            merged.append((k, v))
    return merged


def build_http_app(
    health_service: SystemHealthService,
    *,
    semantic_service: SemanticQueryService | None = None,
    oauth_port: OAuthTokenPort | None = None,
    agent_port: AnalyticalAgentPort | None = None,
    telemetry: TelemetryPort | None = None,
    mcp_public_url: str = "http://127.0.0.1:18084/mcp",
    replica_id: str = "mcp-1",
    mcp_allowed_hosts: Sequence[str] = ("*",),
    default_locale: Locale = Locale.CA,
    registry: CollectorRegistry | None = None,
) -> FastAPI:
    """Create the FastAPI application wired to health, OAuth 2.1, `/api/v1/ask`, UI, and `/mcp`."""
    tel: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()
    prom_registry = registry if registry is not None else CollectorRegistry()
    http_requests_total = Counter(
        "pregunta_dades_http_requests_total",
        "Total HTTP requests handled by pregunta-dades",
        labelnames=("method", "path", "status"),
        registry=prom_registry,
    )
    http_request_duration_seconds = Histogram(
        "pregunta_dades_http_request_duration_seconds",
        "HTTP request latency in seconds",
        labelnames=("method", "path"),
        registry=prom_registry,
    )
    mcp_requests_total = Counter(
        "pregunta_dades_mcp_requests_total",
        "Total stateless MCP HTTP requests handled per replica",
        labelnames=("replica", "status"),
        registry=prom_registry,
    )
    agent_queries_total = Counter(
        "pregunta_dades_agent_queries_total",
        "Total governed analytical agent queries by epistemic badge and locale",
        labelnames=("badge", "locale", "replica"),
        registry=prom_registry,
    )

    def _create_mcp_starlette() -> Starlette | None:
        if semantic_service is None or oauth_port is None:
            return None
        mcp_srv = build_mcp_server(
            semantic_service,
            default_locale=default_locale,
            telemetry=tel,
            replica_id=replica_id,
        )
        return build_mcp_http_app(
            mcp_srv,
            semantic_service,
            oauth_port,
            mcp_public_url=mcp_public_url,
            default_locale=default_locale,
            replica_id=replica_id,
            allowed_hosts=mcp_allowed_hosts,
        )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        mcp_app = _create_mcp_starlette()
        if mcp_app is None:
            yield
            return
        app_instance.state.mcp_http_app = mcp_app
        try:
            async with mcp_app.router.lifespan_context(mcp_app):
                yield
        finally:
            app_instance.state.mcp_http_app = None

    liveness_meta = health_service.liveness()
    app = FastAPI(
        title="Pregunta-li a les dades",
        version=liveness_meta["version"],
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )

    class _HttpGatewayMiddleware:
        """Pure ASGI gateway for `/mcp` delegation, security headers, trace IDs, and Prometheus metrics."""

        def __init__(self, inner: ASGIApp) -> None:
            self._inner = inner

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self._inner(scope, receive, send)
                return

            started = time.perf_counter()
            method = str(scope.get("method") or "GET")
            raw_path = str(scope.get("path") or "/")
            is_mcp = (
                raw_path in ("/mcp", "/mcp/") and semantic_service is not None and oauth_port is not None
            )
            metric_path = "/mcp" if is_mcp else raw_path

            raw_tp = next(
                (v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == b"traceparent"),
                None,
            )
            status_code = 500

            with tel.start_span(
                f"http.server {method} {metric_path}",
                kind="server",
                attributes={
                    "http.request.method": method,
                    "url.path": metric_path,
                    "mcp.replica.id": replica_id,
                },
                traceparent=raw_tp,
            ) as http_span:
                trace_id = tel.current_trace_id() or extract_trace_id(raw_tp)

                async def wrapped_send(message: Message) -> None:
                    nonlocal status_code
                    if message["type"] == "http.response.start":
                        status_code = int(message.get("status", 200))
                        headers = _merge_headers(
                            list(message.get("headers") or []),
                            [
                                (b"x-content-type-options", b"nosniff"),
                                (b"x-frame-options", b"DENY"),
                                (b"referrer-policy", b"strict-origin-when-cross-origin"),
                                (
                                    b"content-security-policy",
                                    (
                                        b"default-src 'self'; script-src 'self'; connect-src 'self'; "
                                        b"style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
                                    ),
                                ),
                                (b"x-mcp-replica", replica_id.encode("latin-1")),
                                (b"x-trace-id", trace_id.encode("ascii")),
                            ],
                        )
                        message = {**message, "headers": headers}
                    await send(message)

                if is_mcp:
                    mcp_scope = {**scope, "path": "/mcp"}
                    active_mcp: Starlette | None = getattr(app.state, "mcp_http_app", None)
                    if active_mcp is not None:
                        await active_mcp(mcp_scope, receive, wrapped_send)
                    else:
                        ephemeral_mcp = _create_mcp_starlette()
                        assert ephemeral_mcp is not None  # noqa: S101
                        async with ephemeral_mcp.router.lifespan_context(ephemeral_mcp):
                            await ephemeral_mcp(mcp_scope, receive, wrapped_send)
                    mcp_requests_total.labels(replica=replica_id, status=str(status_code)).inc()
                else:
                    await self._inner(scope, receive, wrapped_send)

                http_span.set_attribute("http.response.status_code", status_code)

            elapsed = time.perf_counter() - started
            http_requests_total.labels(method=method, path=metric_path, status=str(status_code)).inc()
            http_request_duration_seconds.labels(method=method, path=metric_path).observe(elapsed)

    app.add_middleware(_HttpGatewayMiddleware)

    async def _resolve_api_principal(
        request: Request, fallback_role: str
    ) -> SecurityPrincipal | JSONResponse:
        auth_header = request.headers.get("authorization")
        if auth_header:
            parts = auth_header.strip().split(" ", 1)
            if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
                return JSONResponse(
                    status_code=401,
                    content={"error": "invalid_token", "message": "Malformed Bearer token header."},
                    headers={"WWW-Authenticate": 'Bearer error="invalid_request"'},
                )
            if oauth_port is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": "oauth_unavailable", "message": "OAuth verifier is not configured."},
                )
            verified = await oauth_port.verify_access_token(parts[1].strip())
            if verified is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "error": "invalid_token",
                        "message": "Invalid or expired OAuth 2.1 RS256 access token.",
                    },
                    headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
                )
            return verified

        if oauth_port is not None and not oauth_port.dev_issuer_enabled:
            return JSONResponse(
                status_code=401,
                content={
                    "error": "missing_token",
                    "message": "OAuth 2.1 Bearer access token is required in production.",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            return resolve_role_principal(fallback_role)
        except DomainError as exc:
            return JSONResponse(
                status_code=400,
                content={"error": exc.code, "message": exc.message},
            )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {**health_service.liveness(), "replica": replica_id}

    @app.get("/ready")
    async def ready() -> JSONResponse:
        report = await health_service.readiness()
        payload = {
            "ready": report.ready,
            "service": report.service,
            "version": report.version,
            "environment": report.environment,
            "phase": report.phase,
            "replica": replica_id,
            "components": [
                {
                    "name": comp.name,
                    "healthy": comp.healthy,
                    "latency_ms": comp.latency_ms,
                    "detail": comp.detail,
                }
                for comp in report.components
            ],
        }
        status_code = 200 if report.ready else 503
        return JSONResponse(content=payload, status_code=status_code)

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(content=generate_latest(prom_registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/ui/app.js")
    async def ui_app_js() -> Response:
        return Response(
            content=WORKSPACE_APP_JS,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    if oauth_port is not None:
        _oauth = oauth_port

        def _protected_resource_doc() -> dict[str, object]:
            return {
                "resource": mcp_public_url.rstrip("/"),
                "authorization_servers": [_oauth.issuer_url],
                "jwks_uri": f"{_oauth.issuer_url}/.well-known/jwks.json",
                "scopes_supported": list(_SUPPORTED_OAUTH_SCOPES),
                "bearer_methods_supported": ["header"],
                "resource_name": "Pregunta-li a les dades — Governed Semantic Layer MCP (2026-07-28)",
            }

        @app.get("/.well-known/oauth-protected-resource")
        async def oauth_protected_resource_root() -> dict[str, object]:
            return _protected_resource_doc()

        @app.get("/.well-known/oauth-protected-resource/mcp")
        async def oauth_protected_resource_mcp() -> dict[str, object]:
            return _protected_resource_doc()

        @app.get("/.well-known/jwks.json")
        async def oauth_jwks() -> dict[str, object]:
            return _oauth.jwks_document()

        @app.post("/oauth/demo-token")
        async def oauth_demo_token(payload: DemoTokenRequest) -> JSONResponse:
            if not _oauth.dev_issuer_enabled:
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": "dev_issuer_disabled",
                        "message": "Local OAuth 2.1 demo token issuer is disabled in production.",
                    },
                )
            try:
                principal = resolve_role_principal(payload.role)
                token = _oauth.mint_token(principal, ttl_seconds=payload.ttl_seconds)
            except DomainError as exc:
                return JSONResponse(
                    status_code=400,
                    content={"error": exc.code, "message": exc.message},
                )
            return JSONResponse(
                status_code=200,
                content={
                    "access_token": token,
                    "token_type": "Bearer",
                    "expires_in": payload.ttl_seconds,
                    "scope": " ".join(sorted(s.value for s in principal.scopes)),
                    "tenant_id": principal.tenant_id,
                    "allowed_regions": sorted(r.value for r in principal.allowed_regions),
                    "resource": _oauth.resource_audience,
                },
            )

    if semantic_service is not None:
        _sem = semantic_service

        @app.get("/api/v1/catalog")
        async def api_catalog(
            request: Request,
            role: str = Query(default="public_analyst", max_length=64),
            lang: str | None = Query(default=None, max_length=12),
        ) -> JSONResponse:
            resolved = await _resolve_api_principal(request, role)
            if isinstance(resolved, JSONResponse):
                return resolved
            loc = Locale.from_raw(lang or request.headers.get("accept-language"), default=default_locale)
            visible = await _sem.list_metrics(resolved)
            return JSONResponse(
                status_code=200,
                content={
                    "catalog_version": _sem.catalog_version,
                    "subject": resolved.subject,
                    "tenant_id": resolved.tenant_id,
                    "scopes": sorted(s.value for s in resolved.scopes),
                    "allowed_regions": sorted(r.value for r in resolved.allowed_regions),
                    "visible_metrics_count": len(visible),
                    "metrics": [
                        {
                            "name": m.name,
                            "domain": m.domain,
                            "title": m.title.for_locale(loc),
                            "unit": m.unit,
                            "allowed_dimensions": list(m.allowed_dimensions),
                        }
                        for m in visible
                    ],
                },
            )

    if agent_port is not None:
        _agent = agent_port

        @app.post("/api/v1/ask")
        async def api_ask(request: Request, payload: AskRequest) -> JSONResponse:
            resolved = await _resolve_api_principal(request, payload.role)
            if isinstance(resolved, JSONResponse):
                return resolved

            explicit_locale = (
                Locale.from_raw(payload.locale, default=default_locale)
                if payload.locale and payload.locale.strip()
                else None
            )
            trace_id = tel.current_trace_id() or extract_trace_id(request.headers.get("traceparent"))
            answer = await _agent.ask(
                resolved,
                payload.question,
                locale=explicit_locale,
                sandbox_sql=payload.sandbox_sql,
                trace_id=trace_id,
            )
            agent_queries_total.labels(
                badge=answer.badge.value,
                locale=answer.locale.value,
                replica=replica_id,
            ).inc()
            body = serialize_agent_answer(answer, replica_id=replica_id)
            return JSONResponse(status_code=answer.http_status, content=body)

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        lang: str | None = Query(default=None, max_length=12),
    ) -> HTMLResponse:
        raw_locale = lang or request.headers.get("accept-language")
        locale = Locale.from_raw(raw_locale, default=default_locale)
        report = await health_service.readiness()
        dev_enabled = oauth_port.dev_issuer_enabled if oauth_port is not None else False
        body = render_workspace_html(
            locale=locale,
            report=report,
            replica_id=replica_id,
            dev_issuer_enabled=dev_enabled,
        )
        return HTMLResponse(content=body, status_code=200)

    return app
