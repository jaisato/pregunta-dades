"""Integration tests for all 25 governed metrics, RLS/CLS isolation, dbt lineage, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pregunta_dades.adapters.dbt_lineage import DbtManifestLineageAdapter
from pregunta_dades.adapters.duckdb_semantic import DuckDbSemanticAdapter
from pregunta_dades.adapters.semantic_catalog import SemanticCatalog
from pregunta_dades.application.semantic import BUILT_IN_ROLES
from pregunta_dades.bootstrap.container import build_container
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.domain.errors import (
    InvalidMetricQueryError,
    UnauthorizedMetricAccessError,
)
from pregunta_dades.domain.models import Locale, RegionScope, Scope, SecurityPrincipal
from pregunta_dades.entrypoints.cli.main import build_cli
from scripts.build_warehouse import build_warehouse

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "semantic" / "catalog_i18n.yaml"
WAREHOUSE_DB = REPO_ROOT / "warehouse" / "pregunta_dades.duckdb"


@pytest.fixture(scope="module")
def prepared_warehouse() -> Path:
    parquet_dir = WAREHOUSE_DB.parent / "gold_parquet"
    manifest_file = WAREHOUSE_DB.parent / "manifest.json"
    if not (parquet_dir / "fct_stop_punctuality.parquet").exists() or not manifest_file.exists():
        build_warehouse(REPO_ROOT, WAREHOUSE_DB)
    return WAREHOUSE_DB


@pytest.mark.integration
async def test_all_25_governed_metrics_compile_execute_and_respect_bounds(
    prepared_warehouse: Path,
) -> None:
    container = build_container(
        Settings(
            app_env="ci",
            duckdb_path=prepared_warehouse,
            semantic_catalog_path=CATALOG_PATH,
            semantic_backend="duckdb",
        )
    )
    svc = container.semantic_service
    admin = BUILT_IN_ROLES["ops_admin"]
    all_specs = await svc.list_metrics(admin)
    assert len(all_specs) == 25

    for spec in all_specs:
        res = await svc.query_metric(admin, metrics=(spec.name,), limit=5)
        assert res["row_count"] == 1, f"Metric {spec.name} returned empty result"
        val = res["rows"][0][spec.name]
        assert isinstance(val, float)
        spec.bounds.ensure_valid(spec.name, val)


@pytest.mark.integration
async def test_cls_and_rls_isolation_across_catalan_territories(
    prepared_warehouse: Path,
) -> None:
    container = build_container(
        Settings(
            app_env="ci",
            duckdb_path=prepared_warehouse,
            semantic_catalog_path=CATALOG_PATH,
        )
    )
    svc = container.semantic_service
    public = BUILT_IN_ROLES["public_analyst"]
    bcn = BUILT_IN_ROLES["barcelona_operator"]
    gir = BUILT_IN_ROLES["girona_operator"]
    admin = BUILT_IN_ROLES["ops_admin"]

    # CLS check: finance metrics hidden and blocked for public_analyst, open for ops_admin
    for fin_metric in (
        "estimated_delay_compensation_eur",
        "bus_replacement_cost_eur",
        "sla_penalty_exposure_eur",
    ):
        with pytest.raises(UnauthorizedMetricAccessError):
            await svc.query_metric(public, metrics=(fin_metric,))
        fin_res = await svc.query_metric(admin, metrics=(fin_metric,), dimensions=("line_id",))
        assert fin_res["row_count"] >= 4

    # RLS check: identical query yields strictly isolated regional totals & dimensions
    all_res = await svc.query_metric(public, metrics=("on_time_arrivals_count",))
    bcn_res = await svc.query_metric(bcn, metrics=("on_time_arrivals_count",))
    gir_res = await svc.query_metric(gir, metrics=("on_time_arrivals_count",))

    total_all = all_res["rows"][0]["on_time_arrivals_count"]
    total_bcn = bcn_res["rows"][0]["on_time_arrivals_count"]
    total_gir = gir_res["rows"][0]["on_time_arrivals_count"]
    assert total_bcn > 0
    assert total_gir > 0
    assert total_bcn != total_gir
    assert total_bcn + total_gir < total_all

    # Dimension preview respects RLS: Barcelona operator never sees Girona RG1 or Lleida RL3
    bcn_lines = await svc.preview_dimension_values(bcn, "line_id")
    gir_lines = await svc.preview_dimension_values(gir, "line_id")
    assert "R2" in bcn_lines
    assert "RG1" not in bcn_lines
    assert gir_lines == ("R11", "RG1")

    searched_stops = await svc.preview_dimension_values(public, "stop_name", search="sants", limit=5)
    assert "Barcelona-Sants" in searched_stops

    # Time granularity, filter, and custom order_by check
    daily = await svc.query_metric(
        public,
        metrics=("punctuality_rate_pct", "avg_arrival_delay_min"),
        dimensions=("line_id",),
        granularity="day",
        filters={"line_id": ["R1", "R2"], "region_scope": "barcelona_amb"},
        order_by="avg_arrival_delay_min",
        order_desc=True,
        limit=10,
    )
    assert daily["row_count"] >= 2
    assert "service_date_day" in daily["rows"][0]


@pytest.mark.integration
async def test_duckdb_adapter_error_paths(prepared_warehouse: Path, tmp_path: Path) -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    public = BUILT_IN_ROLES["public_analyst"]
    adapter = DuckDbSemanticAdapter(catalog, prepared_warehouse.parent / "gold_parquet")

    with pytest.raises(InvalidMetricQueryError, match="cannot be an empty list"):
        await adapter.query_metric(
            public,
            metrics=("punctuality_rate_pct",),
            filters={"line_id": []},
        )

    with pytest.raises(InvalidMetricQueryError, match="order_by 'unknown_col'"):
        await adapter.query_metric(
            public,
            metrics=("punctuality_rate_pct",),
            order_by="unknown_col",
        )

    with pytest.raises(InvalidMetricQueryError, match="between 1 and 100"):
        await adapter.preview_dimension_values(public, "line_id", limit=0)

    no_read = SecurityPrincipal(
        subject="u0",
        display_name="NoRead",
        tenant_id="t1",
        scopes=frozenset(),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    with pytest.raises(UnauthorizedMetricAccessError):
        await adapter.preview_dimension_values(no_read, "line_id")

    empty_adapter = DuckDbSemanticAdapter(catalog, tmp_path)
    with pytest.raises(InvalidMetricQueryError, match="is missing"):
        await empty_adapter.query_metric(public, metrics=("punctuality_rate_pct",))
    with pytest.raises(InvalidMetricQueryError, match="missing"):
        await empty_adapter.preview_dimension_values(public, "line_id")


@pytest.mark.integration
async def test_dbt_manifest_lineage_and_cli_commands(prepared_warehouse: Path, tmp_path: Path) -> None:
    container = build_container(
        Settings(
            app_env="ci",
            duckdb_path=prepared_warehouse,
            semantic_catalog_path=CATALOG_PATH,
        )
    )
    svc = container.semantic_service
    public = BUILT_IN_ROLES["public_analyst"]

    lineage = await svc.explain_lineage(public, "punctuality_rate_pct", Locale.CA)
    assert lineage.metric_name == "punctuality_rate_pct"
    assert lineage.dbt_tests_passed >= 5
    kinds = [n.kind for n in lineage.nodes]
    assert "metric" in kinds
    assert "cube" in kinds
    assert "dbt_model" in kinds
    assert "source" in kinds
    licenses = {n.license_name for n in lineage.nodes if n.license_name}
    assert "CC BY 4.0" in licenses

    # Unauthorized lineage checks
    no_lin = SecurityPrincipal(
        subject="u0",
        display_name="NoLin",
        tenant_id="t1",
        scopes=frozenset({Scope.METRICS_READ}),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    with pytest.raises(UnauthorizedMetricAccessError):
        await svc.explain_lineage(no_lin, "punctuality_rate_pct", Locale.ES)
    with pytest.raises(UnauthorizedMetricAccessError):
        await svc.explain_lineage(public, "estimated_delay_compensation_eur", Locale.CA)

    # Fallback when manifest.json is not yet present
    catalog = SemanticCatalog(CATALOG_PATH)
    unbuilt_lineage = DbtManifestLineageAdapter(catalog, tmp_path)
    fallback_graph = await unbuilt_lineage.explain_lineage(public, "punctuality_rate_pct", Locale.EN)
    assert fallback_graph.dbt_tests_passed == 0
    assert len(fallback_graph.nodes) == 3


@pytest.mark.integration
def test_cli_semantic_commands_and_asgi_export(prepared_warehouse: Path) -> None:
    from pregunta_dades import agent
    from pregunta_dades.bootstrap import asgi

    assert asgi.app is not None
    assert agent is not None

    container = build_container(
        Settings(
            app_env="ci",
            duckdb_path=prepared_warehouse,
            semantic_catalog_path=CATALOG_PATH,
        )
    )
    runner = CliRunner()
    cli = build_cli(
        health_factory=lambda: container.health_service,
        semantic_factory=lambda: container.semantic_service,
    )

    res_list = runner.invoke(cli, ["list-metrics", "--role", "public_analyst", "--locale", "es"])
    assert res_list.exit_code == 0
    assert json.loads(res_list.stdout)["count"] == 22

    res_query = runner.invoke(
        cli, ["query-metric", "punctuality_rate_pct", "-d", "line_id", "--role", "barcelona_operator"]
    )
    assert res_query.exit_code == 0
    assert json.loads(res_query.stdout)["rls_regions_applied"] == ["barcelona_amb"]

    res_cls_err = runner.invoke(
        cli, ["query-metric", "estimated_delay_compensation_eur", "--role", "public_analyst"]
    )
    assert res_cls_err.exit_code == 1

    res_lin = runner.invoke(cli, ["explain-lineage", "punctuality_rate_pct", "--locale", "ca"])
    assert res_lin.exit_code == 0
    assert json.loads(res_lin.stdout)["dbt_tests_passed"] >= 5

    res_bad_role = runner.invoke(cli, ["list-metrics", "--role", "unknown_role"])
    assert res_bad_role.exit_code == 1

    res_bad_lin = runner.invoke(
        cli, ["explain-lineage", "estimated_delay_compensation_eur", "--role", "public_analyst"]
    )
    assert res_bad_lin.exit_code == 1

    # CLI without semantic_factory wired exits 2
    cli_minimal = build_cli(health_factory=lambda: container.health_service)
    res_unwired = runner.invoke(cli_minimal, ["list-metrics"])
    assert res_unwired.exit_code == 2
