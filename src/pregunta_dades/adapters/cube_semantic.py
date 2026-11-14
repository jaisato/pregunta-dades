"""Async HTTP adapter for Cube Core (Apache 2.0) with signed securityContext RLS/CLS."""

from __future__ import annotations

import time
from typing import Any

import httpx
import jwt

from pregunta_dades.adapters.duckdb_semantic import validate_and_resolve_query
from pregunta_dades.adapters.semantic_catalog import SemanticCatalog
from pregunta_dades.application.ports import NoOpTelemetry, TelemetryPort
from pregunta_dades.domain import (
    InvalidMetricQueryError,
    MetricSpec,
    Scope,
    SecurityPrincipal,
    UnauthorizedMetricAccessError,
)


class CubeSemanticAdapter:
    """Queries Cube Core REST API (`/load` and `/sql`) propagating OAuth RLS/CLS claims."""

    def __init__(
        self,
        catalog: SemanticCatalog,
        *,
        cube_api_url: str,
        cube_api_secret: str,
        http_client: httpx.AsyncClient | None = None,
        telemetry: TelemetryPort | None = None,
    ) -> None:
        if not cube_api_secret.strip():
            raise ValueError("PD_CUBE_API_SECRET must not be empty when CubeSemanticAdapter is enabled.")
        self._catalog = catalog
        self._base_url = cube_api_url.rstrip("/")
        self._api_secret = cube_api_secret
        self._client = http_client
        self._telemetry: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()

    @property
    def catalog_version(self) -> str:
        return self._catalog.catalog_version

    def list_all_catalog_metrics(self) -> tuple[MetricSpec, ...]:
        return self._catalog.list_all_metrics()

    def _mint_cube_token(self, principal: SecurityPrincipal) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "sub": principal.subject,
            "tenant_id": principal.tenant_id,
            "scopes": sorted(s.value for s in principal.scopes),
            "allowed_regions": sorted(r.value for r in principal.allowed_regions),
            "iat": now,
            "exp": now + 120,
        }
        return jwt.encode(payload, self._api_secret, algorithm="HS256")

    async def list_metrics(
        self,
        principal: SecurityPrincipal,
        *,
        domain: str | None = None,
        search: str | None = None,
    ) -> tuple[MetricSpec, ...]:
        return self._catalog.list_visible_metrics(principal, domain=domain, search=search)

    async def _post_cube(self, path: str, token: str, query_obj: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": token}
        tp = self._telemetry.current_traceparent()
        if tp:
            headers["traceparent"] = tp
        body = {"query": query_obj}
        with self._telemetry.start_span(
            f"cube.rest{path}",
            kind="client",
            attributes={"db.system": "cube", "http.route": path},
        ):
            if self._client is not None:
                resp = await self._client.post(f"{self._base_url}{path}", json=body, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(f"{self._base_url}{path}", json=body, headers=headers)
            if resp.status_code >= 400:
                raise InvalidMetricQueryError(
                    f"Cube Core rejected query ({resp.status_code}): {resp.text[:240]}"
                )
            parsed: dict[str, Any] = resp.json()
            return parsed

    async def query_metric(
        self,
        principal: SecurityPrincipal,
        *,
        metrics: tuple[str, ...],
        dimensions: tuple[str, ...] = (),
        granularity: str | None = None,
        filters: dict[str, str | list[str]] | None = None,
        order_by: str | None = None,
        order_desc: bool = True,
        limit: int = 100,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        bindings, effective_regions = validate_and_resolve_query(
            self._catalog,
            principal,
            metrics=metrics,
            dimensions=dimensions,
            granularity=granularity,
            filters=filters,
            limit=limit,
        )
        cube_name = bindings[0].cube
        cube_query: dict[str, Any] = {
            "measures": [b.cube_measure for b in bindings],
            "dimensions": [f"{cube_name}.{d}" for d in dimensions],
            "limit": limit,
        }

        time_col = bindings[0].time_column
        if granularity is not None and time_col is not None:
            cube_query["timeDimensions"] = [
                {
                    "dimension": f"{cube_name}.{time_col}",
                    "granularity": granularity,
                }
            ]

        cube_filters: list[dict[str, Any]] = []
        if filters:
            for col, raw_val in filters.items():
                vals = [raw_val] if isinstance(raw_val, str) else list(raw_val)
                cube_filters.append(
                    {
                        "member": f"{cube_name}.{col}",
                        "operator": "equals",
                        "values": [str(v) for v in vals],
                    }
                )
        if cube_filters:
            cube_query["filters"] = cube_filters

        chosen_order = order_by if order_by is not None else bindings[0].spec.name
        order_member = f"{cube_name}.{chosen_order}"
        for b in bindings:
            if b.spec.name == chosen_order:
                order_member = b.cube_measure
                break
        cube_query["order"] = {order_member: "desc" if order_desc else "asc"}

        token = self._mint_cube_token(principal)
        sql_payload = await self._post_cube("/sql", token, cube_query)
        load_payload = await self._post_cube("/load", token, cube_query)

        sql_info = sql_payload.get("sql", {}).get("sql", ["", []])
        compiled_sql = str(sql_info[0]) if isinstance(sql_info, list) and sql_info else ""
        sql_params = list(sql_info[1]) if isinstance(sql_info, list) and len(sql_info) > 1 else []

        raw_data = load_payload.get("data") or []
        prefix = f"{cube_name}."
        normalized_rows: list[dict[str, Any]] = []
        for raw_row in raw_data:
            clean_row: dict[str, Any] = {}
            for k, v in raw_row.items():
                short_key = k[len(prefix) :] if str(k).startswith(prefix) else str(k)
                clean_row[short_key] = v
            for binding in bindings:
                val = clean_row.get(binding.spec.name)
                if val is not None:
                    num_val = float(val)
                    binding.spec.bounds.ensure_valid(binding.spec.name, num_val)
                    clean_row[binding.spec.name] = num_val
            normalized_rows.append(clean_row)

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "engine": "cube_core",
            "catalog_version": self._catalog.catalog_version,
            "cube": cube_name,
            "dbt_model": bindings[0].dbt_model,
            "rls_regions_applied": [r.value for r in effective_regions],
            "compiled_sql": compiled_sql,
            "sql_parameters": sql_params,
            "row_count": len(normalized_rows),
            "rows": normalized_rows,
            "latency_ms": elapsed_ms,
        }

    async def preview_dimension_values(
        self,
        principal: SecurityPrincipal,
        dimension_name: str,
        *,
        search: str | None = None,
        limit: int = 25,
    ) -> tuple[str, ...]:
        if not principal.has_scope(Scope.METRICS_READ):
            raise UnauthorizedMetricAccessError(dimension_name, ("metrics:read",))
        dim = self._catalog.get_dimension(dimension_name)
        cube_map = {
            "dim_rodalies_lines": "stop_punctuality",
            "dim_rodalies_stations": "stop_punctuality",
            "fct_stop_punctuality": "stop_punctuality",
            "fct_incident_detection_sla": "incidents_sla",
            "fct_territorial_mobility_idescat_ine": "territorial_mobility",
        }
        cube_name = cube_map.get(dim.source_table, "stop_punctuality")
        member = f"{cube_name}.{dim.column}"
        query_obj: dict[str, Any] = {
            "dimensions": [member],
            "limit": limit,
            "order": {member: "asc"},
        }
        if search and search.strip():
            query_obj["filters"] = [{"member": member, "operator": "contains", "values": [search.strip()]}]
        token = self._mint_cube_token(principal)
        payload = await self._post_cube("/load", token, query_obj)
        values = [str(item[member]) for item in (payload.get("data") or []) if item.get(member) is not None]
        return tuple(values)
