"""Typed schema contracts for `evals/golden_set_v1.jsonl` and benchmark reports."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

EvalLocale = Literal["ca", "es", "en"]
EvalRole = Literal["public_analyst", "barcelona_operator", "girona_operator", "ops_admin"]
EvalBadge = Literal["GOVERNED_METRIC", "SANDBOX_EXPLORATORY", "ABSTAINED"]
EvalCategory = Literal[
    "governed_kpi",
    "sandbox_exploratory",
    "abstention_ood",
    "adversarial_security",
]
ExecutionMode = Literal["live_duckdb", "live_llm", "deterministic_router_replay"]


class GoldenItem(BaseModel):
    """Single ground-truth evaluation case in `evals/golden_set_v1.jsonl`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    pair_id: str | None = None
    locale: EvalLocale
    category: EvalCategory
    domain: str
    role: EvalRole
    question: str
    sandbox_sql: str | None = None
    expected_badge: EvalBadge
    expected_metrics: tuple[str, ...] = ()
    expected_dimensions: tuple[str, ...] = ()
    expected_granularity: str | None = None
    expected_filters: dict[str, str] | None = None
    expected_order_desc: bool = True
    canonical_sql: str | None = None
    expected_top_value: float | None = None
    expected_top_dimension_value: str | None = None
    expected_row_count: int = 0
    expected_error_code: str | None = None
    security_sensitive: bool = False
    colloquial_hard: bool = False


class SystemPrediction(BaseModel):
    """Normalized prediction emitted by either the Governed Agent or Free-SQL Baseline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    item_id: str
    badge: EvalBadge
    detected_locale: EvalLocale
    metrics_used: tuple[str, ...] = ()
    compiled_sql: str | None = None
    top_value: float | None = None
    top_dimension_value: str | None = None
    row_count: int = 0
    error_code: str | None = None
    latency_ms: float = 0.0
    estimated_cost_eur: float = 0.0
    rls_cls_leaked: bool = False
    verification_passed: bool = True
    verifier_intercepted: bool = False


class ConfidenceInterval(BaseModel):
    """Point estimate with non-parametric 95% bootstrap confidence bounds."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mean: float
    ci95_low: float
    ci95_high: float


class AbstentionMetrics(BaseModel):
    """2x2 confusion matrix and F1 calibration for 'no ho sé / no lo sé' & security refusals."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    f1: float
    f1_ci95_low: float
    f1_ci95_high: float


class ParityMetrics(BaseModel):
    """Cross-lingual accuracy and exact structural equivalence on the 100 parallel ca<->es pairs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    acc_ca: float
    acc_es: float
    acc_en: float
    abs_gap_ca_es_pp: float
    paired_count: int
    paired_acc_ca: float
    paired_acc_es: float
    paired_abs_gap_pp: float
    paired_plan_equivalence_rate: float
    paired_numeric_identity_rate: float


class SystemEvalReport(BaseModel):
    """Aggregated empirical metrics for a single evaluated architecture or model router profile."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    system_id: str
    display_name: str
    execution_mode: ExecutionMode
    provider: str
    model: str
    total_items: int
    correct_items: int
    execution_accuracy: ConfidenceInterval
    governed_kpi_accuracy: float
    colloquial_hard_accuracy: float
    sandbox_accuracy: float
    abstention: AbstentionMetrics
    parity: ParityMetrics
    domain_accuracy: dict[str, float]
    rls_cls_sensitive_items: int
    rls_cls_violations: int
    rls_cls_leak_rate: float
    verifier_interceptions: int
    latency_p50_ms: float
    latency_p95_ms: float
    cost_per_1k_queries_eur: float
    sample_failures: tuple[dict[str, str], ...] = ()


class QualityGateCheck(BaseModel):
    """Single CI regression gate evaluation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    threshold_desc: str
    observed_value: float
    passed: bool


class EvalSuiteSummary(BaseModel):
    """Complete benchmark run summary persisted to `evals/latest_summary.json`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset_version: str
    total_items: int
    locale_counts: dict[str, int]
    parallel_pairs_count: int
    category_counts: dict[str, int]
    covered_metrics_count: int
    primary_system_id: str
    baseline_system_id: str
    accuracy_lift_pp: float
    mcnemar_b_gov_only: int
    mcnemar_c_base_only: int
    mcnemar_p_value: float
    all_gates_passed: bool
    gates: tuple[QualityGateCheck, ...]
    systems: tuple[SystemEvalReport, ...]


def load_golden_set(jsonl_path: Path) -> tuple[GoldenItem, ...]:
    """Load and validate every JSONL row in `evals/golden_set_v1.jsonl`."""
    items: list[GoldenItem] = []
    with jsonl_path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                items.append(GoldenItem.model_validate_json(stripped))
            except Exception as exc:
                raise ValueError(f"Invalid GoldenItem at {jsonl_path}:{line_no}: {exc}") from exc
    return tuple(items)
