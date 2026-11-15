"""Deterministic DuckDB + SQLGlot semantic layer adapter over governed Gold Parquet marts."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import Any

import duckdb
import sqlglot

from pregunta_dades.adapters.semantic_catalog import MetricBinding, SemanticCatalog
from pregunta_dades.application.ports import NoOpTelemetry, TelemetryPort
from pregunta_dades.domain import (
    InvalidMetricQueryError,
    MetricSpec,
    RegionScope,
    Scope,
    SecurityPrincipal,
    UnauthorizedMetricAccessError,
)

_SAFE_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _assert_safe_identifier(ident: str) -> str:
    if not _SAFE_IDENT_RE.match(ident):
        raise InvalidMetricQueryError(f"Unsafe or malformed identifier '{ident}'.")
    return ident


def validate_and_resolve_query(
    catalog: SemanticCatalog,
    principal: SecurityPrincipal,
    *,
    metrics: tuple[str, ...],
    dimensions: tuple[str, ...],
    granularity: str | None,
    filters: dict[str, str | list[str]] | None,
    limit: int,
) -> tuple[tuple[MetricBinding, ...], list[RegionScope]]:
    """Validate CLS, RLS, single-cube consistency, allowed dimensions, and filter allowlists."""
    if not principal.has_scope(Scope.METRICS_READ):
        raise UnauthorizedMetricAccessError(metrics[0] if metrics else "*", ("metrics:read",))
    if not metrics:
        raise InvalidMetricQueryError("At least one governed metric must be requested.")
    if limit < 1 or limit > 500:
        raise InvalidMetricQueryError("Query limit must be between 1 and 500.")

    bindings = tuple(catalog.get_binding(m) for m in metrics)
    for binding in bindings:
        principal.ensure_metric_access(binding.spec)

    cubes = {b.cube for b in bindings}
    models = {b.dbt_model for b in bindings}
    if len(cubes) > 1 or len(models) > 1:
        raise InvalidMetricQueryError(
            "Multi-metric queries must target metrics belonging to the same semantic cube."
        )

    for dim in dimensions:
        _assert_safe_identifier(dim)
        for binding in bindings:
            if dim not in binding.spec.allowed_dimensions:
                raise InvalidMetricQueryError(
                    f"Dimension '{dim}' is not allowed for metric '{binding.spec.name}'."
                )

    if granularity is not None:
        for binding in bindings:
            if granularity not in binding.spec.allowed_granularities or binding.time_column is None:
                raise InvalidMetricQueryError(
                    f"Time granularity '{granularity}' is not supported for '{binding.spec.name}'."
                )

    effective_regions = list(principal.effective_regions())
    if not effective_regions:
        raise InvalidMetricQueryError("Principal has no authorized territorial regions.")

    if filters:
        allowed_filter_cols = set(bindings[0].spec.allowed_dimensions) | {"region_scope"}
        for col, raw_val in filters.items():
            _assert_safe_identifier(col)
            if col not in allowed_filter_cols:
                raise InvalidMetricQueryError(
                    f"Filter column '{col}' is not permitted on cube '{bindings[0].cube}'."
                )
            if col == "region_scope":
                requested_vals = [raw_val] if isinstance(raw_val, str) else list(raw_val)
                narrowed: list[RegionScope] = []
                for reg_str in requested_vals:
                    try:
                        reg_enum = RegionScope(reg_str)
                    except ValueError as exc:
                        raise InvalidMetricQueryError(f"Unknown territorial region '{reg_str}'.") from exc
                    principal.ensure_region_access(reg_enum)
                    narrowed.append(reg_enum)
                effective_regions = narrowed

    return bindings, effective_regions


class DuckDbSemanticAdapter:
    """Executes governed semantic queries directly against immutable Gold Parquet marts."""

    def __init__(
        self,
        catalog: SemanticCatalog,
        parquet_dir: Path,
        *,
        telemetry: TelemetryPort | None = None,
    ) -> None:
        self._catalog = catalog
        self._parquet_dir = parquet_dir
        self._telemetry: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()

    @property
    def catalog_version(self) -> str:
        return self._catalog.catalog_version

    def list_all_catalog_metrics(self) -> tuple[MetricSpec, ...]:
        return self._catalog.list_all_metrics()

    async def list_metrics(
        self,
        principal: SecurityPrincipal,
        *,
        domain: str | None = None,
        search: str | None = None,
    ) -> tuple[MetricSpec, ...]:
        return self._catalog.list_visible_metrics(principal, domain=domain, search=search)

    def _query_sync(
        self,
        principal: SecurityPrincipal,
        *,
        metrics: tuple[str, ...],
        dimensions: tuple[str, ...],
        granularity: str | None,
        filters: dict[str, str | list[str]] | None,
        order_by: str | None,
        order_desc: bool,
        limit: int,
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
        dbt_model = bindings[0].dbt_model
        parquet_file = (self._parquet_dir / f"{dbt_model}.parquet").resolve()
        if not parquet_file.exists():
            raise InvalidMetricQueryError(f"Gold Parquet mart '{dbt_model}.parquet' is missing.")

        select_parts: list[str] = []
        group_parts: list[str] = []
        for dim in dimensions:
            select_parts.append(dim)
            group_parts.append(dim)

        time_col = bindings[0].time_column
        if granularity is not None and time_col is not None:
            _assert_safe_identifier(granularity)
            _assert_safe_identifier(time_col)
            time_alias = f"{time_col}_{granularity}"
            select_parts.append(
                f"STRFTIME(DATE_TRUNC('{granularity}', CAST({time_col} AS TIMESTAMP)), '%Y-%m-%d')"
                f" AS {time_alias}"
            )
            group_parts.append(time_alias)

        for binding in bindings:
            select_parts.append(f"{binding.sql_expr} AS {binding.spec.name}")

        where_clauses: list[str] = []
        params: list[Any] = []

        placeholders = ", ".join("?" for _ in effective_regions)
        where_clauses.append(f"region_scope IN ({placeholders})")
        params.extend(r.value for r in effective_regions)

        if filters:
            for col, raw_val in filters.items():
                if col == "region_scope":
                    continue
                vals = [raw_val] if isinstance(raw_val, str) else list(raw_val)
                if not vals:
                    raise InvalidMetricQueryError(f"Filter '{col}' cannot be an empty list.")
                ph = ", ".join("?" for _ in vals)
                where_clauses.append(f"{col} IN ({ph})")
                params.extend(str(v) for v in vals)

        escaped_parquet = str(parquet_file).replace("'", "''")
        # Identifiers are allowlist + regex validated; filter values use bound `?` parameters.
        raw_sql = f"SELECT {', '.join(select_parts)} FROM read_parquet('{escaped_parquet}')"  # noqa: S608
        if where_clauses:
            raw_sql += f" WHERE {' AND '.join(where_clauses)}"
        if group_parts:
            raw_sql += f" GROUP BY {', '.join(group_parts)}"

        valid_order_targets = {b.spec.name for b in bindings} | set(group_parts)
        chosen_order = order_by if order_by is not None else bindings[0].spec.name
        if chosen_order not in valid_order_targets:
            raise InvalidMetricQueryError(
                f"order_by '{chosen_order}' must be one of {sorted(valid_order_targets)}."
            )
        direction = "DESC" if order_desc else "ASC"
        tie_breakers = [g for g in group_parts if g != chosen_order]
        order_terms = [f"{chosen_order} {direction}", *(f"{tb} ASC" for tb in tie_breakers)]
        raw_sql += f" ORDER BY {', '.join(order_terms)} LIMIT {int(limit)}"

        # Canonicalize and verify syntactic validity via SQLGlot AST
        compiled_sql = sqlglot.transpile(raw_sql, read="duckdb", write="duckdb")[0]

        conn = duckdb.connect(database=":memory:")
        try:
            cursor = conn.execute(compiled_sql, params)
            col_names = [desc[0] for desc in cursor.description]
            raw_rows = cursor.fetchall()
        finally:
            conn.close()

        rows: list[dict[str, Any]] = []
        for raw_row in raw_rows:
            row_dict = dict(zip(col_names, raw_row, strict=True))
            for binding in bindings:
                val = row_dict.get(binding.spec.name)
                if val is not None:
                    num_val = float(val)
                    binding.spec.bounds.ensure_valid(binding.spec.name, num_val)
                    row_dict[binding.spec.name] = num_val
            rows.append(row_dict)

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "engine": "duckdb_parquet_semantic",
            "catalog_version": self._catalog.catalog_version,
            "cube": bindings[0].cube,
            "dbt_model": dbt_model,
            "rls_regions_applied": [r.value for r in effective_regions],
            "compiled_sql": compiled_sql,
            "sql_parameters": params,
            "row_count": len(rows),
            "rows": rows,
            "latency_ms": elapsed_ms,
        }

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
        with self._telemetry.start_span(
            "semantic.duckdb.query",
            kind="client",
            attributes={
                "db.system": "duckdb",
                "semantic.metric.names": metrics,
                "semantic.rls.regions": tuple(r.value for r in principal.effective_regions()),
            },
        ):
            return await asyncio.to_thread(
                self._query_sync,
                principal,
                metrics=metrics,
                dimensions=dimensions,
                granularity=granularity,
                filters=filters,
                order_by=order_by,
                order_desc=order_desc,
                limit=limit,
            )

    def _preview_dim_sync(
        self,
        principal: SecurityPrincipal,
        dimension_name: str,
        *,
        search: str | None,
        limit: int,
    ) -> tuple[str, ...]:
        if not principal.has_scope(Scope.METRICS_READ):
            raise UnauthorizedMetricAccessError(dimension_name, ("metrics:read",))
        if limit < 1 or limit > 100:
            raise InvalidMetricQueryError("Dimension preview limit must be between 1 and 100.")

        dim = self._catalog.get_dimension(dimension_name)
        col = _assert_safe_identifier(dim.column)
        parquet_file = (self._parquet_dir / f"{dim.source_table}.parquet").resolve()
        if not parquet_file.exists():
            raise InvalidMetricQueryError(f"Dimension source '{dim.source_table}.parquet' missing.")

        effective_regions = principal.effective_regions()
        placeholders = ", ".join("?" for _ in effective_regions)
        params: list[Any] = [r.value for r in effective_regions]
        escaped_parquet = str(parquet_file).replace("'", "''")
        sql = (
            f"SELECT DISTINCT CAST({col} AS VARCHAR) AS val "  # noqa: S608
            f"FROM read_parquet('{escaped_parquet}') "
            f"WHERE region_scope IN ({placeholders}) AND {col} IS NOT NULL"
        )
        if search and search.strip():
            sql += f" AND LOWER(CAST({col} AS VARCHAR)) LIKE ?"
            params.append(f"%{search.strip().lower()}%")
        sql += f" ORDER BY val ASC LIMIT {int(limit)}"

        conn = duckdb.connect(database=":memory:")
        try:
            fetched = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        return tuple(str(r[0]) for r in fetched)

    async def preview_dimension_values(
        self,
        principal: SecurityPrincipal,
        dimension_name: str,
        *,
        search: str | None = None,
        limit: int = 25,
    ) -> tuple[str, ...]:
        return await asyncio.to_thread(
            self._preview_dim_sync,
            principal,
            dimension_name,
            search=search,
            limit=limit,
        )
