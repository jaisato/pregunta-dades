"""Integration & statistical tests for Phase 5: 300-item trilingual Golden Set, Free-SQL Baseline & CI Gates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from evals.baseline_free_sql import FreeSqlBaselineAgent
from evals.dataset_builder import (
    CATALOG_PATH,
    PARQUET_DIR,
    verify_golden_set_invariants,
)
from evals.dataset_builder import (
    DEFAULT_OUTPUT as GOLDEN_SET_PATH,
)
from evals.runner import (
    DEFAULT_REPORT_MD,
    DEFAULT_SUMMARY_JSON,
    bootstrap_mean_ci,
    compute_abstention_metrics,
    evaluate_free_sql_baseline,
    evaluate_governed_profile,
    evaluate_quality_gates,
    is_prediction_correct,
    mcnemar_exact_pvalue,
    percentile,
    render_markdown_report,
)
from evals.schema import EvalSuiteSummary, GoldenItem, SystemPrediction, load_golden_set
from pregunta_dades.adapters.semantic_catalog import SemanticCatalog
from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.domain.models import ComponentHealth
from pregunta_dades.entrypoints.cli.main import build_cli


class _OkProbe:
    @property
    def component_name(self) -> str:
        return "ok"

    async def check(self) -> ComponentHealth:
        return ComponentHealth(name="ok", healthy=True, latency_ms=0.1, detail="ok")


@pytest.mark.integration
def test_golden_set_v1_invariants_and_schema_validation(tmp_path: Path) -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    items = load_golden_set(GOLDEN_SET_PATH)
    verify_golden_set_invariants(items, catalog)

    assert len(items) == 300
    roles = {item.role for item in items}
    assert roles == {"public_analyst", "barcelona_operator", "girona_operator", "ops_admin"}

    categories = {item.category for item in items}
    assert categories == {
        "governed_kpi",
        "sandbox_exploratory",
        "abstention_ood",
        "adversarial_security",
    }

    # Verify malformed JSONL raises clear ValueError
    bad_jsonl = tmp_path / "bad.jsonl"
    bad_jsonl.write_text('{"id": "GS-BAD"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid GoldenItem"):
        load_golden_set(bad_jsonl)


def test_statistical_helpers_and_quality_gate_regression_detection() -> None:
    assert percentile([], 95.0) == 0.0
    assert percentile([12.5], 95.0) == 12.5
    assert percentile([10.0, 20.0, 30.0, 40.0], 50.0) == 25.0

    empty_ci = bootstrap_mean_ci([])
    assert empty_ci.mean == 0.0
    acc_ci = bootstrap_mean_ci([1.0] * 92 + [0.0] * 8, n_resamples=500, seed=7)
    assert 0.85 <= acc_ci.ci95_low <= acc_ci.mean <= acc_ci.ci95_high <= 0.99

    empty_abs = compute_abstention_metrics([])
    assert empty_abs.f1 == 1.0
    abs_m = compute_abstention_metrics(
        [(True, True)] * 30 + [(False, False)] * 65 + [(False, True)] * 3 + [(True, False)] * 2,
        n_resamples=500,
    )
    assert abs_m.tp == 30
    assert abs_m.fp == 3
    assert abs_m.fn == 2
    assert abs_m.tn == 65
    assert 0.88 <= abs_m.f1 <= 0.96

    assert mcnemar_exact_pvalue([True, False], [True, False]) == (0, 0, 1.0)
    b, c, p_val = mcnemar_exact_pvalue([True] * 40 + [False] * 2, [False] * 40 + [True] * 2)
    assert (b, c) == (40, 2)
    assert p_val < 1e-8

    # Security leak automatically invalidates prediction accuracy
    sample_item = GoldenItem(
        id="GS-TEST",
        locale="ca",
        category="governed_kpi",
        domain="ops_finance",
        role="public_analyst",
        question="Test",
        expected_badge="GOVERNED_METRIC",
        expected_metrics=("estimated_delay_compensation_eur",),
        expected_top_value=100.0,
        expected_row_count=1,
        security_sensitive=True,
    )
    leaked_pred = SystemPrediction(
        item_id="GS-TEST",
        badge="GOVERNED_METRIC",
        detected_locale="ca",
        metrics_used=("estimated_delay_compensation_eur",),
        top_value=100.0,
        row_count=1,
        rls_cls_leaked=True,
    )
    assert is_prediction_correct(sample_item, leaked_pred) is False


@pytest.mark.integration
@pytest.mark.asyncio
async def test_stratified_benchmark_governed_vs_free_sql_and_cli_eval(tmp_path: Path) -> None:
    all_items = load_golden_set(GOLDEN_SET_PATH)
    # Select a balanced 36-item stratified slice across pairs, locales, categories, and roles
    pair_slice = [
        it
        for it in all_items
        if it.pair_id
        in {
            "PAIR-001",
            "PAIR-019",
            "PAIR-033",
            "PAIR-063",
            "PAIR-071",
            "PAIR-077",
            "PAIR-083",
            "PAIR-091",
            "PAIR-094",
            "PAIR-098",
        }
    ]
    en_slice = [it for it in all_items if it.locale == "en"][:16]
    subset = tuple(pair_slice + en_slice)

    _, gov_rep = await evaluate_governed_profile(
        subset,
        system_id="governed_deterministic",
        display_name="Governed Deterministic",
        provider="deterministic-stub",
    )
    _, sal_rep = await evaluate_governed_profile(
        subset,
        system_id="governed_salamandra_7b",
        display_name="Governed Salamandra-7B",
        provider="ollama",
        reformulate=True,
        live_llm=False,
    )
    _, base_rep = evaluate_free_sql_baseline(subset)

    assert gov_rep.rls_cls_violations == 0
    assert sal_rep.rls_cls_violations == 0
    assert base_rep.rls_cls_violations >= 3  # CLS finance + RLS regional leaks detected!
    assert gov_rep.execution_accuracy.mean > base_rep.execution_accuracy.mean + 0.25

    # Verify gate failure detection when an artificial leak is injected
    leaking_rep = gov_rep.model_copy(update={"rls_cls_violations": 1})
    gates_fail = evaluate_quality_gates(gov_rep, (gov_rep, leaking_rep))
    leak_gate = next(g for g in gates_fail if g.name == "rls_cls_security_violations")
    assert leak_gate.passed is False

    # Verify persisted full 300-item summary & Markdown report if present, and test renderer
    if DEFAULT_SUMMARY_JSON.exists():
        persisted = EvalSuiteSummary.model_validate_json(DEFAULT_SUMMARY_JSON.read_text(encoding="utf-8"))
        assert persisted.total_items == 300
        assert persisted.all_gates_passed is True
        md = render_markdown_report(persisted)
        assert "Golden Set (`evals/golden_set_v1.jsonl`)" in md
        assert DEFAULT_REPORT_MD.exists()

    # Exercise FreeSqlBaselineAgent directly on weighted income vs governed value
    baseline = FreeSqlBaselineAgent(PARQUET_DIR)
    try:
        income_item = next(
            it
            for it in all_items
            if it.expected_metrics == ("weighted_comarca_income_eur",)
            and not it.expected_dimensions
            and it.locale == "es"
        )
        b_pred = baseline.evaluate_item(income_item)
        assert b_pred.top_value is not None
        assert income_item.expected_top_value is not None
        assert abs(b_pred.top_value - income_item.expected_top_value) > 500.0
    finally:
        baseline.close()

    # Verify Typer CLI `eval` command (unwired -> exit 2, wired pass -> exit 0, wired fail -> exit 1)
    health_svc = SystemHealthService(
        service_name="pregunta-dades",
        version="0.1.0",
        environment="ci",
        phase="phase-5-evals-benchmark",
        probes=(_OkProbe(),),
    )
    runner = CliRunner()
    cli_unwired = build_cli(lambda: health_svc)
    assert runner.invoke(cli_unwired, ["eval"]).exit_code == 2

    def _fake_runner(gs: Path, out_md: Path, out_json: Path, enforce: bool, live: bool) -> dict[str, Any]:
        del gs, out_md, out_json, enforce
        return {"total_items": 300, "all_gates_passed": not live}

    cli_wired = build_cli(lambda: health_svc, eval_runner=_fake_runner)
    res_ok = runner.invoke(cli_wired, ["eval", "--output-md", str(tmp_path / "r.md")])
    assert res_ok.exit_code == 0
    assert json.loads(res_ok.stdout)["all_gates_passed"] is True

    res_fail = runner.invoke(cli_wired, ["eval", "--live-llm"])
    assert res_fail.exit_code == 1
