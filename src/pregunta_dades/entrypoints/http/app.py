"""FastAPI HTTP entrypoint: liveness, readiness, Prometheus metrics, and trilingual status UI."""

from __future__ import annotations

import html
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.domain.models import Locale, LocalizedText

_PAGE_TITLE = LocalizedText(
    ca="Pregunta-li a les dades — Agent analític governat (Semantic Layer + MCP)",
    es="Pregunta-li a les dades — Agente analítico gobernado (Semantic Layer + MCP)",
    en="Pregunta-li a les dades — Governed Analytical Agent (Semantic Layer + MCP)",
)

_PAGE_SUBTITLE = LocalizedText(
    ca=(
        "Fase 1 activa: Capa Semàntica governada (dbt-duckdb Gold + Cube Core), "
        "25 mètriques bilingües amb seguretat RLS/CLS i llinatge complet."
    ),
    es=(
        "Fase 1 activa: Capa Semántica gobernada (dbt-duckdb Gold + Cube Core), "
        "25 métricas bilingües con seguridad RLS/CLS y linaje completo."
    ),
    en=(
        "Phase 1 active: Governed Semantic Layer (dbt-duckdb Gold + Cube Core), "
        "25 trilingual metrics with RLS/CLS enforcement and end-to-end lineage."
    ),
)


def build_http_app(
    health_service: SystemHealthService,
    *,
    default_locale: Locale = Locale.CA,
    registry: CollectorRegistry | None = None,
) -> FastAPI:
    """Create the FastAPI application wired to pure application services."""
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

    liveness_meta = health_service.liveness()
    app = FastAPI(
        title="Pregunta-li a les dades",
        version=liveness_meta["version"],
        docs_url="/docs",
        redoc_url=None,
    )

    @app.middleware("http")
    async def security_and_metrics_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - started

        route_path = request.url.path
        http_requests_total.labels(
            method=request.method,
            path=route_path,
            status=str(response.status_code),
        ).inc()
        http_request_duration_seconds.labels(method=request.method, path=route_path).observe(elapsed)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
        )
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return health_service.liveness()

    @app.get("/ready")
    async def ready() -> JSONResponse:
        report = await health_service.readiness()
        payload = {
            "ready": report.ready,
            "service": report.service,
            "version": report.version,
            "environment": report.environment,
            "phase": report.phase,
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
      <span class="badge">{status_badge} · {html.escape(report.phase)}</span>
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
