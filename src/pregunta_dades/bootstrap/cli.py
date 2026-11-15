"""CLI bootstrap target (`pregunta-dades` script entrypoint)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pregunta_dades.bootstrap.container import build_container
from pregunta_dades.entrypoints.cli.main import build_cli


def _run_eval_suite(
    golden_set: Path,
    output_md: Path,
    output_json: Path,
    enforce_gates: bool,
    live_llm: bool,
) -> dict[str, Any]:
    from evals.runner import execute_and_persist_eval

    summary = execute_and_persist_eval(
        golden_path=golden_set,
        output_md=output_md,
        output_json=output_json,
        enforce_gates=enforce_gates,
        live_llm=live_llm,
    )
    return summary.model_dump(mode="json")


def main() -> None:
    cli = build_cli(
        health_factory=lambda: build_container().health_service,
        semantic_factory=lambda: build_container().semantic_service,
        oauth_factory=lambda: build_container().oauth_service,
        agent_factory=lambda: build_container().agent_service,
        eval_runner=_run_eval_suite,
    )
    cli()
