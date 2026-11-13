"""Unit tests for SemanticCatalog, query validation, CubeSemanticAdapter, and RBAC roles."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest

from pregunta_dades.adapters.cube_semantic import CubeSemanticAdapter
from pregunta_dades.adapters.duckdb_semantic import validate_and_resolve_query
from pregunta_dades.adapters.semantic_catalog import SemanticCatalog, SemanticCatalogProbe
from pregunta_dades.application.semantic import BUILT_IN_ROLES, resolve_role_principal
from pregunta_dades.bootstrap.container import build_container
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.domain.errors import (
    InvalidMetricQueryError,
    MetricNotFoundError,
    UnauthorizedMetricAccessError,
    UnauthorizedRegionAccessError,
)
from pregunta_dades.domain.models import RegionScope, Scope, SecurityPrincipal

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "semantic" / "catalog_i18n.yaml"


async def test_semantic_catalog_loads_25_metrics_search_and_probe(tmp_path: Path) -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    assert catalog.total_metrics_count == 25
    assert len(catalog.catalog_version) == 16

    probe = SemanticCatalogProbe(catalog)
    health = await probe.check()
    assert health.healthy is True
    assert "25 governed metrics" in health.detail

    public = resolve_role_principal("public_analyst")
    admin = resolve_role_principal("ops_admin")
    assert len(catalog.list_visible_metrics(public)) == 22
    assert len(catalog.list_visible_metrics(admin)) == 25
    assert len(catalog.list_visible_metrics(admin, domain="ops_finance")) == 3

    # Trilingual accent-insensitive search across ca/es/en synonyms
    for term, expected_metric in (
        ("puntualitat", "punctuality_rate_pct"),
        ("retraso por lluvia", "weather_attributed_delay_min"),
        ("devolucio xpress", "severe_delay_arrivals_count"),
        ("bicing", "intermodal_connectivity_score_avg"),
    ):
        found = {m.name for m in catalog.list_visible_metrics(public, search=term)}
        assert expected_metric in found

    no_scope_user = SecurityPrincipal(
        subject="anon",
        display_name="Anon",
        tenant_id="t1",
        scopes=frozenset(),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    assert catalog.list_visible_metrics(no_scope_user) == ()

    with pytest.raises(MetricNotFoundError):
        catalog.get_binding("non_existent_kpi")
    with pytest.raises(InvalidMetricQueryError, match="Dimension 'bad_dim'"):
        catalog.get_dimension("bad_dim")
    with pytest.raises(InvalidMetricQueryError, match="Unknown role"):
        resolve_role_principal("super_hacker")

    # Malformed / tiny catalogs
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("- not-a-dict\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid semantic catalog"):
        SemanticCatalog(bad_yaml)

    empty_yaml = tmp_path / "empty.yaml"
    empty_yaml.write_text("metrics: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="at least one metric"):
        SemanticCatalog(empty_yaml)

    mini_yaml = tmp_path / "mini.yaml"
    mini_yaml.write_text(
        """
metrics:
  - name: m1
    domain: test
    cube: stop_punctuality
    cube_measure: stop_punctuality.m1
    dbt_model: fct_stop_punctuality
    sql_expr: "COUNT(*)"
    unit: count
    title: {ca: A, es: B, en: C}
    description: {ca: A, es: B, en: C}
""",
        encoding="utf-8",
    )
    mini_cat = SemanticCatalog(mini_yaml)
    mini_health = await SemanticCatalogProbe(mini_cat).check()
    assert mini_health.healthy is False


def test_validate_and_resolve_query_enforces_cls_rls_and_ast_rules() -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    public = BUILT_IN_ROLES["public_analyst"]
    bcn_op = BUILT_IN_ROLES["barcelona_operator"]

    no_read = SecurityPrincipal(
        subject="u0",
        display_name="NoRead",
        tenant_id="t1",
        scopes=frozenset({Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    with pytest.raises(UnauthorizedMetricAccessError):
        validate_and_resolve_query(
            catalog,
            no_read,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity=None,
            filters=None,
            limit=10,
        )

    with pytest.raises(InvalidMetricQueryError, match="At least one"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=(),
            dimensions=(),
            granularity=None,
            filters=None,
            limit=10,
        )

    with pytest.raises(InvalidMetricQueryError, match="between 1 and 500"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity=None,
            filters=None,
            limit=0,
        )

    # CLS blocks finance metric for public_analyst
    with pytest.raises(UnauthorizedMetricAccessError):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("estimated_delay_compensation_eur",),
            dimensions=(),
            granularity=None,
            filters=None,
            limit=10,
        )

    # Cross-cube rejection
    with pytest.raises(InvalidMetricQueryError, match="same semantic cube"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct", "weather_attributed_delay_min"),
            dimensions=(),
            granularity=None,
            filters=None,
            limit=10,
        )

    # Unsafe / disallowed dimension & granularity
    with pytest.raises(InvalidMetricQueryError, match="Unsafe or malformed"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct",),
            dimensions=("line_id; DROP",),
            granularity=None,
            filters=None,
            limit=10,
        )
    with pytest.raises(InvalidMetricQueryError, match="Dimension 'alert_cause' is not allowed"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct",),
            dimensions=("alert_cause",),
            granularity=None,
            filters=None,
            limit=10,
        )
    with pytest.raises(InvalidMetricQueryError, match="Time granularity 'hour'"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity="hour",
            filters=None,
            limit=10,
        )

    # Empty region principal
    regionless = SecurityPrincipal(
        subject="u1",
        display_name="NoRegion",
        tenant_id="t1",
        scopes=frozenset({Scope.METRICS_READ}),
        allowed_regions=frozenset(),
    )
    with pytest.raises(InvalidMetricQueryError, match="no authorized territorial regions"):
        validate_and_resolve_query(
            catalog,
            regionless,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity=None,
            filters=None,
            limit=10,
        )

    # Filter rules & RLS narrowing
    with pytest.raises(InvalidMetricQueryError, match="Filter column 'alert_cause'"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity=None,
            filters={"alert_cause": "WEATHER"},
            limit=10,
        )
    with pytest.raises(InvalidMetricQueryError, match="Unknown territorial region"):
        validate_and_resolve_query(
            catalog,
            public,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity=None,
            filters={"region_scope": "andorra"},
            limit=10,
        )
    with pytest.raises(UnauthorizedRegionAccessError):
        validate_and_resolve_query(
            catalog,
            bcn_op,
            metrics=("punctuality_rate_pct",),
            dimensions=(),
            granularity=None,
            filters={"region_scope": "girona"},
            limit=10,
        )

    _, narrowed = validate_and_resolve_query(
        catalog,
        public,
        metrics=("punctuality_rate_pct",),
        dimensions=("line_id",),
        granularity="day",
        filters={"region_scope": ["girona", "lleida"], "line_id": "RG1"},
        limit=25,
    )
    assert narrowed == [RegionScope.GIRONA, RegionScope.LLEIDA]


async def test_cube_semantic_adapter_jwt_propagation_and_responses() -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    secret = "unit-test-cube-secret-32-bytes-minimum-key"
    captured_requests: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        token = request.headers["Authorization"]
        claims = jwt.decode(token, secret, algorithms=["HS256"])
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append((request.url.path, claims, body))

        if request.url.path.endswith("/sql"):
            return httpx.Response(
                200,
                json={
                    "sql": {
                        "sql": [
                            "SELECT line_id, ROUND(...) FROM read_parquet(...) WHERE region_scope = ?",
                            ["barcelona_amb"],
                        ]
                    }
                },
            )
        if request.url.path.endswith("/load"):
            q = body["query"]
            if "measures" in q:
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "stop_punctuality.line_id": "R2",
                                "stop_punctuality.punctuality_rate_pct": "91.45",
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={"data": [{"stop_punctuality.line_id": "R1"}, {"stop_punctuality.line_id": "R2"}]},
            )
        return httpx.Response(500, text="unexpected endpoint")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        adapter = CubeSemanticAdapter(
            catalog,
            cube_api_url="http://cube:4000/cubejs-api/v1",
            cube_api_secret=secret,
            http_client=client,
        )
        assert adapter.catalog_version == catalog.catalog_version
        bcn = BUILT_IN_ROLES["barcelona_operator"]
        visible = await adapter.list_metrics(bcn, domain="punctuality")
        assert len(visible) == 7

        result = await adapter.query_metric(
            bcn,
            metrics=("punctuality_rate_pct",),
            dimensions=("line_id",),
            granularity="day",
            filters={"line_id": "R2"},
            order_by="line_id",
            order_desc=False,
            limit=10,
        )
        assert result["engine"] == "cube_core"
        assert result["rows"] == [{"line_id": "R2", "punctuality_rate_pct": 91.45}]
        assert result["rls_regions_applied"] == ["barcelona_amb"]
        assert captured_requests[0][1]["allowed_regions"] == ["barcelona_amb"]

        dim_vals = await adapter.preview_dimension_values(bcn, "line_id", search="R", limit=10)
        assert dim_vals == ("R1", "R2")

        no_read = SecurityPrincipal(
            subject="u0",
            display_name="NoRead",
            tenant_id="t1",
            scopes=frozenset(),
            allowed_regions=frozenset({RegionScope.ALL}),
        )
        with pytest.raises(UnauthorizedMetricAccessError):
            await adapter.preview_dimension_values(no_read, "line_id")

    # Error handling when Cube returns 403/400
    err_transport = httpx.MockTransport(lambda _req: httpx.Response(403, text="CLS denied"))
    async with httpx.AsyncClient(transport=err_transport) as err_client:
        err_adapter = CubeSemanticAdapter(
            catalog,
            cube_api_url="http://cube:4000/cubejs-api/v1",
            cube_api_secret=secret,
            http_client=err_client,
        )
        with pytest.raises(InvalidMetricQueryError, match="Cube Core rejected query"):
            await err_adapter.query_metric(bcn, metrics=("punctuality_rate_pct",))

    # Container wiring with semantic_backend="cube" fails closed without secret
    with pytest.raises(ValueError, match="PD_CUBE_API_SECRET"):
        build_container(
            Settings(
                app_env="ci",
                semantic_backend="cube",
                semantic_catalog_path=CATALOG_PATH,
            )
        )

    cube_container = build_container(
        Settings(
            app_env="ci",
            semantic_backend="cube",
            cube_api_secret=secret,
            semantic_catalog_path=CATALOG_PATH,
        )
    )
    assert isinstance(cube_container.semantic_service, object)
    assert cube_container.semantic_service.catalog_version == catalog.catalog_version
