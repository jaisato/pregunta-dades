"""Typer CLI entrypoint decoupled from bootstrap via factory injection."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import typer

from pregunta_dades.application.health import SystemHealthService


def build_cli(health_factory: Callable[[], SystemHealthService]) -> typer.Typer:
    """Build the Typer CLI bound to the application health use case."""
    cli = typer.Typer(
        name="pregunta-dades",
        help="Governed bilingual data agent CLI (Semantic Layer + stateless MCP 2026-07-28).",
        no_args_is_help=True,
    )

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

    return cli
