"""Typer CLI entrypoint decoupled from bootstrap via factory injection."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import typer

from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.application.semantic import SemanticQueryService, resolve_role_principal
from pregunta_dades.domain.errors import DomainError
from pregunta_dades.domain.models import Locale


def build_cli(
    health_factory: Callable[[], SystemHealthService],
    semantic_factory: Callable[[], SemanticQueryService] | None = None,
) -> typer.Typer:
    """Build the Typer CLI bound to application health and semantic use cases."""
    cli = typer.Typer(
        name="pregunta-dades",
        help="Governed bilingual data agent CLI (Semantic Layer + stateless MCP 2026-07-28).",
        no_args_is_help=True,
    )

    def _require_semantic() -> SemanticQueryService:
        if semantic_factory is None:
            typer.echo(json.dumps({"error": "semantic_service_not_wired"}), err=True)
            raise typer.Exit(code=2)
        return semantic_factory()

    @cli.command("version")
    def version_cmd() -> None:
        """Print service metadata as JSON."""
        meta = health_factory().liveness()
        typer.echo(json.dumps(meta, ensure_ascii=False))

    @cli.command("doctor")
    def doctor_cmd() -> None:
        """Run all readiness probes and exit non-zero if any component is unhealthy."""
        report = asyncio.run(health_factory().readiness())
        payload = {
            "ready": report.ready,
            "phase": report.phase,
            "environment": report.environment,
            "components": [
                {
                    "name": c.name,
                    "healthy": c.healthy,
                    "latency_ms": c.latency_ms,
                    "detail": c.detail,
                }
                for c in report.components
            ],
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        if not report.ready:
            raise typer.Exit(code=1)

    @cli.command("list-metrics")
    def list_metrics_cmd(
        role: str = typer.Option("public_analyst", help="RBAC persona name."),
        domain: str | None = typer.Option(None, help="Filter by semantic domain."),
        search: str | None = typer.Option(None, help="Trilingual search query."),
        locale: str = typer.Option("ca", help="Locale: ca, es, or en."),
    ) -> None:
        """List governed KPIs visible to the selected RBAC persona."""
        svc = _require_semantic()
        loc = Locale.from_raw(locale)
        try:
            principal = resolve_role_principal(role)
            specs = asyncio.run(svc.list_metrics(principal, domain=domain, search=search))
        except DomainError as exc:
            typer.echo(json.dumps({"error": exc.code, "message": exc.message}), err=True)
            raise typer.Exit(code=1) from exc

        payload = {
            "catalog_version": svc.catalog_version,
            "role": role,
            "count": len(specs),
            "metrics": [
                {
                    "name": s.name,
                    "domain": s.domain,
                    "title": s.title.for_locale(loc),
                    "unit": s.unit,
                    "allowed_dimensions": list(s.allowed_dimensions),
                }
                for s in specs
            ],
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))

    @cli.command("query-metric")
    def query_metric_cmd(
        metric: str = typer.Argument(..., help="Governed metric name."),
        dimension: list[str] | None = typer.Option(None, "--dimension", "-d"),
        granularity: str | None = typer.Option(None, help="Time granularity (e.g. day, month)."),
        role: str = typer.Option("public_analyst", help="RBAC persona name."),
        limit: int = typer.Option(25, help="Maximum rows."),
    ) -> None:
        """Execute a governed metric query with RLS/CLS enforcement."""
        svc = _require_semantic()
        try:
            principal = resolve_role_principal(role)
            result = asyncio.run(
                svc.query_metric(
                    principal,
                    metrics=(metric,),
                    dimensions=tuple(dimension or ()),
                    granularity=granularity,
                    limit=limit,
                )
            )
        except DomainError as exc:
            typer.echo(json.dumps({"error": exc.code, "message": exc.message}), err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(json.dumps(result, indent=2, ensure_ascii=False))

    @cli.command("explain-lineage")
    def explain_lineage_cmd(
        metric: str = typer.Argument(..., help="Governed metric name."),
        role: str = typer.Option("public_analyst", help="RBAC persona name."),
        locale: str = typer.Option("ca", help="Locale: ca, es, or en."),
    ) -> None:
        """Resolve metric-to-source lineage across Cube Core and dbt manifest.json."""
        svc = _require_semantic()
        loc = Locale.from_raw(locale)
        try:
            principal = resolve_role_principal(role)
            graph = asyncio.run(svc.explain_lineage(principal, metric, loc))
        except DomainError as exc:
            typer.echo(json.dumps({"error": exc.code, "message": exc.message}), err=True)
            raise typer.Exit(code=1) from exc
        payload = {
            "metric_name": graph.metric_name,
            "dbt_tests_passed": graph.dbt_tests_passed,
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
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))

    return cli
