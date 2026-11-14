"""CLI bootstrap target (`pregunta-dades` script entrypoint)."""

from __future__ import annotations

from pregunta_dades.bootstrap.container import build_container
from pregunta_dades.entrypoints.cli.main import build_cli


def main() -> None:
    cli = build_cli(
        health_factory=lambda: build_container().health_service,
        semantic_factory=lambda: build_container().semantic_service,
        oauth_factory=lambda: build_container().oauth_service,
        agent_factory=lambda: build_container().agent_service,
    )
    cli()
