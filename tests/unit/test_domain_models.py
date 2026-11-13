"""Unit and property-based tests for domain governance invariants (CLS, RLS, bounds, locales)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pregunta_dades.domain import (
    GovernanceBadge,
    LineageGraph,
    LineageNode,
    Locale,
    LocalizedText,
    MetricNotFoundError,
    MetricSpec,
    MetricValueBounds,
    MetricValueOutOfBoundsError,
    RegionScope,
    Scope,
    SecurityPrincipal,
    UnauthorizedMetricAccessError,
    UnauthorizedRegionAccessError,
)


def _sample_finance_metric() -> MetricSpec:
    return MetricSpec(
        name="estimated_delay_compensation_eur",
        domain="ops_finance",
        title=LocalizedText(
            ca="Compensació estimada per retard (€)",
            es="Compensación estimada por retraso (€)",
            en="Estimated delay compensation (€)",
        ),
        description=LocalizedText(
            ca="Import intern estimat de devolucions Xpress.",
            es="Importe interno estimado de devoluciones Xpress.",
            en="Estimated internal refund exposure.",
        ),
        unit="EUR",
        allowed_dimensions=("line_id", "region_scope"),
        allowed_granularities=("day", "month"),
        required_scopes=frozenset({Scope.METRICS_READ, Scope.METRICS_FINANCE}),
        bounds=MetricValueBounds(min_value=0.0, max_value=10_000_000.0),
        synonyms=("compensacio", "indemnizacion"),
    )


def test_locale_parsing_and_localized_text() -> None:
    text = LocalizedText(ca="Hola", es="Hola ES", en="Hello")
    assert Locale.from_raw("ca-ES,ca;q=0.9") is Locale.CA
    assert Locale.from_raw("es_ES") is Locale.ES
    assert Locale.from_raw("en-US") is Locale.EN
    assert Locale.from_raw("fr-FR", default=Locale.ES) is Locale.ES
    assert Locale.from_raw(None) is Locale.CA
    assert Locale.from_raw("   ", default=Locale.EN) is Locale.EN
    assert text.for_locale(Locale.CA) == "Hola"
    assert text.for_locale(Locale.ES) == "Hola ES"
    assert text.for_locale(Locale.EN) == "Hello"


def test_cls_blocks_principal_missing_finance_scope() -> None:
    metric = _sample_finance_metric()
    analyst = SecurityPrincipal(
        subject="user-public-1",
        display_name="Analista Públic",
        tenant_id="cat-open",
        scopes=frozenset({Scope.METRICS_READ, Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    assert not analyst.has_scope(Scope.METRICS_FINANCE)
    assert not analyst.can_access_metric(metric)
    with pytest.raises(UnauthorizedMetricAccessError) as exc_info:
        analyst.ensure_metric_access(metric)
    assert exc_info.value.metric_name == "estimated_delay_compensation_eur"
    assert exc_info.value.missing_scopes == ("metrics:finance",)


def test_cls_allows_ops_admin_with_required_scopes() -> None:
    metric = _sample_finance_metric()
    admin = SecurityPrincipal(
        subject="ops-admin-1",
        display_name="Admin Operacions",
        tenant_id="cat-ops",
        scopes=frozenset({Scope.METRICS_READ, Scope.METRICS_FINANCE, Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    assert admin.has_scope(Scope.METRICS_FINANCE)
    assert admin.can_access_metric(metric)
    admin.ensure_metric_access(metric)


def test_rls_region_enforcement_and_wildcard_expansion() -> None:
    regional_operator = SecurityPrincipal(
        subject="op-bcn",
        display_name="Operador BCN",
        tenant_id="cat-ops",
        scopes=frozenset({Scope.METRICS_READ}),
        allowed_regions=frozenset({RegionScope.BARCELONA_AMB, RegionScope.GIRONA}),
    )
    assert regional_operator.effective_regions() == (
        RegionScope.BARCELONA_AMB,
        RegionScope.GIRONA,
    )
    regional_operator.ensure_region_access(RegionScope.BARCELONA_AMB)
    with pytest.raises(UnauthorizedRegionAccessError) as exc_info:
        regional_operator.ensure_region_access(RegionScope.LLEIDA)
    assert exc_info.value.requested_region == "lleida"

    global_principal = SecurityPrincipal(
        subject="global-reader",
        display_name="Global Reader",
        tenant_id="cat-ops",
        scopes=frozenset({Scope.METRICS_READ}),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    assert len(global_principal.effective_regions()) == 4
    global_principal.ensure_region_access(RegionScope.TARRAGONA)


def test_metric_bounds_validation_and_edge_cases() -> None:
    with pytest.raises(ValueError, match="min_value cannot exceed max_value"):
        MetricValueBounds(min_value=100.0, max_value=10.0)

    pct_bounds = MetricValueBounds(min_value=0.0, max_value=100.0)
    pct_bounds.ensure_valid("punctuality_rate_pct", 0.0)
    pct_bounds.ensure_valid("punctuality_rate_pct", 88.4)
    pct_bounds.ensure_valid("punctuality_rate_pct", 100.0)

    for invalid in (-0.1, 100.01, math.nan, math.inf, -math.inf):
        with pytest.raises(MetricValueOutOfBoundsError):
            pct_bounds.ensure_valid("punctuality_rate_pct", invalid)


@given(
    granted=st.frozensets(st.sampled_from(list(Scope))),
    required=st.frozensets(st.sampled_from(list(Scope)), min_size=1),
)
def test_property_cls_authorization_matches_set_inclusion(
    granted: frozenset[Scope],
    required: frozenset[Scope],
) -> None:
    metric = MetricSpec(
        name="prop_metric",
        domain="mobility",
        title=LocalizedText(ca="M", es="M", en="M"),
        description=LocalizedText(ca="D", es="D", en="D"),
        unit="pct",
        allowed_dimensions=(),
        allowed_granularities=(),
        required_scopes=required,
        bounds=MetricValueBounds(min_value=0.0, max_value=100.0),
    )
    principal = SecurityPrincipal(
        subject="prop-user",
        display_name="Prop User",
        tenant_id="t1",
        scopes=granted,
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    if required.issubset(granted):
        assert principal.can_access_metric(metric)
        principal.ensure_metric_access(metric)
    else:
        assert not principal.can_access_metric(metric)
        with pytest.raises(UnauthorizedMetricAccessError):
            principal.ensure_metric_access(metric)


def test_domain_errors_and_lineage_value_objects() -> None:
    err = MetricNotFoundError("unknown_kpi")
    assert err.code == "metric_not_found"
    assert err.metric_name == "unknown_kpi"

    node = LineageNode(
        node_id="source.renfe_gtfs_rt",
        kind="source",
        name="Renfe GTFS-RT",
        description="Official commuter rail real-time protobuf feed",
        license_name="CC BY 4.0",
    )
    graph = LineageGraph(metric_name="punctuality_rate_pct", nodes=(node,), dbt_tests_passed=32)
    assert graph.dbt_tests_passed == 32
    assert GovernanceBadge.GOVERNED_METRIC.value == "GOVERNED_METRIC"
