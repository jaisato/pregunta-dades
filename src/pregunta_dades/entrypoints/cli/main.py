"""Typer CLI entrypoint decoupled from bootstrap via factory injection."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import typer

from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.application.ports import AnalyticalAgentPort, OAuthTokenPort
from pregunta_dades.application.semantic import SemanticQueryService, resolve_role_principal
from pregunta_dades.domain.errors import DomainError
from pregunta_dades.domain.models import Locale


def build_cli(
    health_factory: Callable[[], SystemHealthService],
    semantic_factory: Callable[[], SemanticQueryService] | None = None,
    oauth_factory: Callable[[], OAuthTokenPort] | None = None,
    agent_factory: Callable[[], AnalyticalAgentPort] | None = None,
    eval_runner: Callable[[Path, Path, Path, bool, bool], dict[str, Any]] | None = None,
) -> typer.Typer:
    """Build the Typer CLI bound to application health, semantic, OAuth, and agent use cases."""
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

    def _require_oauth() -> OAuthTokenPort:
        if oauth_factory is None:
            typer.echo(json.dumps({"error": "oauth_service_not_wired"}), err=True)
            raise typer.Exit(code=2)
        return oauth_factory()

    def _require_agent() -> AnalyticalAgentPort:
        if agent_factory is None:
            typer.echo(json.dumps({"error": "agent_service_not_wired"}), err=True)
            raise typer.Exit(code=2)
        return agent_factory()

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

    @cli.command("mint-token")
    def mint_token_cmd(
        role: str = typer.Option("public_analyst", help="RBAC persona name."),
        ttl: int = typer.Option(3600, help="Token lifetime in seconds."),
    ) -> None:
        """Mint a local/CI RS256 OAuth 2.1 access token for MCP 2026-07-28 clients."""
        oauth = _require_oauth()
        try:
            principal = resolve_role_principal(role)
            token = oauth.mint_token(principal, ttl_seconds=ttl)
        except DomainError as exc:
            typer.echo(json.dumps({"error": exc.code, "message": exc.message}), err=True)
            raise typer.Exit(code=1) from exc
        payload = {
            "role": role,
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": ttl,
            "resource": oauth.resource_audience,
            "scopes": sorted(s.value for s in principal.scopes),
            "allowed_regions": sorted(r.value for r in principal.allowed_regions),
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))

    @cli.command("ask")
    def ask_cmd(
        question: str = typer.Argument(..., help="Natural-language question in ca, es, or en."),
        role: str = typer.Option("public_analyst", help="RBAC persona name."),
        locale: str | None = typer.Option(None, help="Explicit locale override (ca, es, en)."),
        sandbox_sql: str | None = typer.Option(None, help="Optional exploratory SELECT query."),
    ) -> None:
        """Run the governed LangGraph analytical agent end-to-end from the CLI."""
        agent = _require_agent()
        try:
            principal = resolve_role_principal(role)
        except DomainError as exc:
            typer.echo(json.dumps({"error": exc.code, "message": exc.message}), err=True)
            raise typer.Exit(code=1) from exc

        loc = Locale.from_raw(locale) if locale else None
        answer = asyncio.run(agent.ask(principal, question, locale=loc, sandbox_sql=sandbox_sql))
        out = {
            "badge": answer.badge.value,
            "locale": answer.locale.value,
            "answer_text": answer.answer_text,
            "metrics_used": list(answer.metrics_used),
            "compiled_sql": answer.compiled_sql,
            "row_count": len(answer.rows),
            "rows": list(answer.rows),
            "verification_passed": answer.verification.passed,
            "steps": [
                {"node": s.node, "status": s.status, "latency_ms": s.latency_ms, "detail": s.detail}
                for s in answer.steps
            ],
            "error_code": answer.error_code,
        }
        typer.echo(json.dumps(out, indent=2, ensure_ascii=False))
        if answer.http_status >= 400:
            raise typer.Exit(code=1)

    @cli.command("eval")
    def eval_cmd(
        golden_set: Path = typer.Option(
            Path("evals/golden_set_v1.jsonl"), help="Path to trilingual Golden Set JSONL."
        ),
        output_md: Path = typer.Option(
            Path("docs/eval-report.md"), help="Output Markdown evaluation report path."
        ),
        output_json: Path = typer.Option(
            Path("evals/latest_summary.json"), help="Output machine-readable JSON summary path."
        ),
        enforce_gates: bool = typer.Option(
            True, "--enforce-gates/--no-enforce-gates", help="Fail non-zero if CI gates fail."
        ),
        live_llm: bool = typer.Option(
            False, "--live-llm", help="Execute router profiles against live LLM HTTP endpoints."
        ),
    ) -> None:
        """Execute the 300-question trilingual evaluation & RLS/CLS benchmark suite."""
        if eval_runner is None:
            typer.echo(json.dumps({"error": "eval_runner_not_wired"}), err=True)
            raise typer.Exit(code=2)
        summary_dict = eval_runner(golden_set, output_md, output_json, enforce_gates, live_llm)
        typer.echo(json.dumps(summary_dict, indent=2, ensure_ascii=False))
        if enforce_gates and not bool(summary_dict.get("all_gates_passed", False)):
            raise typer.Exit(code=1)

    return cli
