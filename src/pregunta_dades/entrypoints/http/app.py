"""FastAPI HTTP entrypoint: probes, Prometheus, OAuth 2.1 RFC 9728 metadata, and stateless MCP `/mcp`."""

from __future__ import annotations

import html
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.application.ports import OAuthTokenPort
from pregunta_dades.application.semantic import SemanticQueryService, resolve_role_principal
from pregunta_dades.domain.errors import DomainError
from pregunta_dades.domain.models import Locale, LocalizedText
from pregunta_dades.entrypoints.mcp.auth import extract_trace_id
from pregunta_dades.entrypoints.mcp.server import build_mcp_http_app, build_mcp_server

_PAGE_TITLE = LocalizedText(
    ca="Pregunta-li a les dades — Agent analític governat (Semantic Layer + MCP)",
    es="Pregunta-li a les dades — Agente analítico gobernado (Semantic Layer + MCP)",
    en="Pregunta-li a les dades — Governed Analytical Agent (Semantic Layer + MCP)",
)

_PAGE_SUBTITLE = LocalizedText(
    ca=(
        "Fase 2 activa: Servidor MCP remot i stateless (2026-07-28), OAuth 2.1 RS256 JWKS, "
        "caché ETag/304 i Capa Semàntica governada (dbt-duckdb Gold + Cube Core)."
    ),
    es=(
        "Fase 2 activa: Servidor MCP remoto y stateless (2026-07-28), OAuth 2.1 RS256 JWKS, "
        "caché ETag/304 y Capa Semántica gobernada (dbt-duckdb Gold + Cube Core)."
    ),
    en=(
        "Phase 2 active: Remote stateless MCP server (2026-07-28), OAuth 2.1 RS256 JWKS, "
        "ETag/304 list caching, and Governed Semantic Layer (dbt-duckdb Gold + Cube Core)."
    ),
)

_SUPPORTED_OAUTH_SCOPES = ("metrics:read", "lineage:read", "metrics:finance", "sql:sandbox")


class DemoTokenRequest(BaseModel):
    """Request payload for local/CI OAuth 2.1 RS256 demo token issuance."""

    role: str = Field(default="public_analyst", min_length=1, max_length=64)
    ttl_seconds: int = Field(default=3600, ge=60, le=86400)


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
    mcp_public_url: str = "http://127.0.0.1:18084/mcp",
    replica_id: str = "mcp-1",
    mcp_allowed_hosts: Sequence[str] = ("*",),
    default_locale: Locale = Locale.CA,
    registry: CollectorRegistry | None = None,
) -> FastAPI:
    """Create the FastAPI application wired to health, OAuth 2.1 metadata, and stateless MCP `/mcp`."""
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

    def _create_mcp_starlette() -> Starlette | None:
        if semantic_service is None or oauth_port is None:
            return None
        mcp_srv = build_mcp_server(semantic_service, default_locale=default_locale)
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
            trace_id = extract_trace_id(raw_tp)
            status_code = 500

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
                                    b"default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                    b"frame-ancestors 'none'"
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

            elapsed = time.perf_counter() - started
            http_requests_total.labels(method=method, path=metric_path, status=str(status_code)).inc()
            http_request_duration_seconds.labels(method=method, path=metric_path).observe(elapsed)

    app.add_middleware(_HttpGatewayMiddleware)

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

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        lang: str | None = Query(default=None, max_length=12),
    ) -> HTMLResponse:
        raw_locale = lang or request.headers.get("accept-language")
        locale = Locale.from_raw(raw_locale, default=default_locale)
        report = await health_service.readiness()
        title = html.escape(_PAGE_TITLE.for_locale(locale))
        subtitle = html.escape(_PAGE_SUBTITLE.for_locale(locale))
        status_badge = "READY" if report.ready else "DEGRADED"
        rows_html = "".join(
            f"<tr><td><code>{html.escape(c.name)}</code></td>"
            f"<td>{'OK' if c.healthy else 'FAIL'}</td>"
            f"<td>{c.latency_ms:.2f} ms</td>"
            f"<td>{html.escape(c.detail)}</td></tr>"
            for c in report.components
        )
        body = f"""<!doctype html>
<html lang="{locale.value}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, sans-serif;
      max-width: 880px; margin: 2.5rem auto; padding: 0 1.25rem;
      color: #0f172a; background: #f8fafc; line-height: 1.5;
    }}
    header {{
      display: flex; justify-content: space-between; align-items: center;
      border-bottom: 1px solid #cbd5e1; padding-bottom: 1rem;
    }}
    .badge {{
      background: #dcfce7; color: #166534; padding: 0.25rem 0.65rem;
      border-radius: 999px; font-weight: 600; font-size: 0.85rem;
    }}
    nav a {{ margin-left: 0.6rem; text-decoration: none; color: #0369a1; font-weight: 600; }}
    .card {{
      background: #ffffff; border: 1px solid #e2e8f0;
      border-radius: 0.75rem; padding: 1.25rem; margin-top: 1.25rem;
    }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 0.75rem; font-size: 0.92rem; }}
    th, td {{ text-align: left; padding: 0.55rem; border-bottom: 1px solid #e2e8f0; }}
    code {{ background: #f1f5f9; padding: 0.12rem 0.35rem; border-radius: 0.25rem; }}
  </style>
</head>
<body>
  <header>
    <div>
      <strong>pregunta-dades</strong> · <code>v{html.escape(report.version)}</code>
      <span class="badge">{status_badge} · {html.escape(report.phase)} · {html.escape(replica_id)}</span>
    </div>
    <nav aria-label="Language selector">
      <a href="/?lang=ca">Català</a>
      <a href="/?lang=es">Español</a>
      <a href="/?lang=en">English</a>
    </nav>
  </header>
  <section class="card">
    <h1>{title}</h1>
    <p>{subtitle}</p>
    <p>
      Environment: <code>{html.escape(report.environment)}</code> ·
      Replica: <code>{html.escape(replica_id)}</code> ·
      MCP: <code>POST /mcp</code> ·
      OAuth Metadata: <a href="/.well-known/oauth-protected-resource"><code>RFC 9728</code></a> ·
      API Docs: <a href="/docs"><code>/docs</code></a> ·
      Readiness: <a href="/ready"><code>/ready</code></a>
    </p>
  </section>
  <section class="card">
    <h2>Runtime Probes</h2>
    <table>
      <thead><tr><th>Component</th><th>Status</th><th>Latency</th><th>Detail</th></tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
  </section>
</body>
</html>"""
        return HTMLResponse(content=body, status_code=200)

    return app
