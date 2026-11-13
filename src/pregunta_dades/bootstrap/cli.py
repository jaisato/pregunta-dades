"""CLI bootstrap target (`pregunta-dades` script entrypoint)."""

from __future__ import annotations

from pregunta_dades.bootstrap.container import build_container
from pregunta_dades.entrypoints.cli.main import build_cli


def main() -> None:
    cli = build_cli(lambda: build_container().health_service)
    cli()
