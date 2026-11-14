"""AST-validated read-only DuckDB SQL sandbox over RLS-filtered Gold views."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from pregunta_dades.application.ports import NoOpTelemetry, TelemetryPort
from pregunta_dades.domain import (
    SandboxSqlViolationError,
    Scope,
    SecurityPrincipal,
    UnauthorizedMetricAccessError,
    UnauthorizedSandboxAccessError,
)

PUBLIC_GOLD_TABLES: frozenset[str] = frozenset(
    {
        "dim_rodalies_lines",
        "dim_rodalies_stations",
        "fct_stop_punctuality",
        "fct_line_hourly_punctuality",
        "fct_weather_delay_attribution",
        "fct_incident_detection_sla",
        "fct_territorial_mobility_idescat_ine",
        "fct_station_intermodal_bcn",
    }
)

CLS_FINANCE_TABLE = "fct_ops_finance_exposure"

_FORBIDDEN_AST_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Copy,
    exp.Command,
    exp.Pragma,
    exp.Set,
    exp.Use,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.LoadData,
    exp.Describe,
)

_FORBIDDEN_FUNC_PREFIXES: tuple[str, ...] = (
    "read_",
    "parquet_",
    "csv_",
    "json_",
    "iceberg_",
    "delta_",
    "sqlite_",
    "postgres_",
    "mysql_",
    "duckdb_",
    "pragma_",
    "http",
    "s3_",
)

_FORBIDDEN_FUNC_EXACT: frozenset[str] = frozenset(
    {
        "glob",
        "getenv",
        "current_setting",
        "version",
        "query",
        "query_table",
    }
)


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    return value


def validate_and_rewrite_sandbox_sql(
    principal: SecurityPrincipal,
    sql_query: str,
    *,
    effective_limit: int,
) -> tuple[str, tuple[str, ...]]:
    """Validate SQL AST against DuckDB dialect, read-only rules, and RLS/CLS table allowlists."""
    if not principal.has_scope(Scope.SQL_SANDBOX):
        raise UnauthorizedSandboxAccessError()

    cleaned = sql_query.strip()
    if not cleaned:
        raise SandboxSqlViolationError("Sandbox SQL query cannot be empty.")
    if len(cleaned) > 4096:
        raise SandboxSqlViolationError("Sandbox SQL query exceeds maximum length of 4096 characters.")

    try:
        statements = sqlglot.parse(cleaned, read="duckdb")
    except SqlglotError as exc:
        raise SandboxSqlViolationError(f"Invalid DuckDB SQL syntax: {exc}") from exc

    non_empty = [stmt for stmt in statements if stmt is not None]
    if len(non_empty) != 1:
        raise SandboxSqlViolationError("Exactly one SELECT statement is permitted in the SQL sandbox.")

    root = non_empty[0]
    if not isinstance(root, (exp.Select, exp.Union)):
        raise SandboxSqlViolationError(
            f"Only read-only SELECT queries are permitted; got '{root.key.upper()}'."
        )

    with_clause = root.args.get("with_")
    if isinstance(with_clause, exp.With) and bool(with_clause.args.get("recursive")):
        raise SandboxSqlViolationError("Recursive CTEs (WITH RECURSIVE) are forbidden in the SQL sandbox.")

    cte_aliases: set[str] = {
        cte.alias_or_name.lower() for cte in root.find_all(exp.CTE) if cte.alias_or_name
    }

    referenced_tables: set[str] = set()
    for node in root.walk():
        if isinstance(node, _FORBIDDEN_AST_TYPES):
            raise SandboxSqlViolationError(
                f"Disallowed SQL construct '{node.key.upper()}' in read-only sandbox."
            )
        if isinstance(node, exp.Into):
            raise SandboxSqlViolationError("SELECT ... INTO is forbidden in the read-only sandbox.")
        if isinstance(node, exp.Func):
            candidates = {
                node.sql_name().lower(),
                str(node.args.get("this") or "").lower(),
            }
            for fn_name in candidates:
                if not fn_name:
                    continue
                if fn_name in _FORBIDDEN_FUNC_EXACT or fn_name.startswith(_FORBIDDEN_FUNC_PREFIXES):
                    raise SandboxSqlViolationError(
                        f"Function '{fn_name}' is forbidden in the isolated DuckDB sandbox."
                    )
        if isinstance(node, exp.Table):
            if node.catalog or node.db:
                raise SandboxSqlViolationError(
                    "Schema- or catalog-qualified table references are forbidden in the sandbox."
                )
            raw_name = node.name.strip()
            lower_name = raw_name.lower()
            if not lower_name or lower_name.startswith("_"):
                raise SandboxSqlViolationError(f"Invalid table reference '{raw_name}'.")
            if lower_name in cte_aliases:
                continue
            if lower_name == CLS_FINANCE_TABLE:
                if not principal.has_scope(Scope.METRICS_FINANCE):
                    raise UnauthorizedMetricAccessError(CLS_FINANCE_TABLE, ("metrics:finance",))
                referenced_tables.add(lower_name)
                continue
            if lower_name not in PUBLIC_GOLD_TABLES:
                raise SandboxSqlViolationError(
                    f"Table '{raw_name}' is not in the governed Gold RLS allowlist."
                )
            referenced_tables.add(lower_name)

    if not referenced_tables:
        raise SandboxSqlViolationError("Sandbox SELECT must reference at least one governed Gold table.")

    canonical_inner = root.sql(dialect="duckdb")
    wrapped_sql = f"SELECT * FROM ({canonical_inner}) AS sandbox_q LIMIT {int(effective_limit)}"  # noqa: S608
    compiled_sql = sqlglot.transpile(wrapped_sql, read="duckdb", write="duckdb")[0]
    return compiled_sql, tuple(sorted(referenced_tables))


class DuckDbSandboxAdapter:
    """Executes AST-verified exploratory SELECT queries over RLS-filtered read-only views."""

    def __init__(
        self,
        parquet_dir: Path,
        *,
        duckdb_path: Path | None = None,
        timeout_seconds: float = 2.0,
        max_rows: int = 100,
        telemetry: TelemetryPort | None = None,
    ) -> None:
        self._parquet_dir = parquet_dir
        self._duckdb_path = duckdb_path
        self._timeout_seconds = timeout_seconds
        self._max_rows = max_rows
        self._telemetry: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()

    def _prepare_rls_views(
        self,
        conn: duckdb.DuckDBPyConnection,
        tables: tuple[str, ...],
        region_values: list[str],
    ) -> None:
        placeholders = ", ".join("?" for _ in region_values)
        attached_db = False
        try:
            for tname in tables:
                parquet_file = (self._parquet_dir / f"{tname}.parquet").resolve()
                if parquet_file.exists():
                    escaped_parquet = str(parquet_file).replace("'", "''")
                    # `tname` is strictly validated against the governed Gold allowlist.
                    conn.execute(
                        f"CREATE TEMP TABLE _rls_{tname} AS "  # noqa: S608
                        f"SELECT * FROM read_parquet('{escaped_parquet}') "
                        f"WHERE region_scope IN ({placeholders})",
                        region_values,
                    )
                elif self._duckdb_path is not None and self._duckdb_path.exists():
                    if not attached_db:
                        escaped_db = str(self._duckdb_path.resolve()).replace("'", "''")
                        conn.execute(f"ATTACH '{escaped_db}' AS _ro_gold (READ_ONLY)")
                        attached_db = True
                    conn.execute(
                        f"CREATE TEMP TABLE _rls_{tname} AS "  # noqa: S608
                        f"SELECT * FROM _ro_gold.{tname} "
                        f"WHERE region_scope IN ({placeholders})",
                        region_values,
                    )
                else:
                    raise SandboxSqlViolationError(
                        f"Governed Gold mart '{tname}' is not materialized on disk."
                    )
                conn.execute(f"CREATE TEMP VIEW {tname} AS SELECT * FROM _rls_{tname}")  # noqa: S608
        finally:
            if attached_db:
                conn.execute("DETACH _ro_gold")

        conn.execute("SET enable_external_access = false")
        conn.execute("SET lock_configuration = true")

    def _run_query_sync(
        self,
        conn_holder: list[duckdb.DuckDBPyConnection],
        compiled_sql: str,
        tables: tuple[str, ...],
        region_values: list[str],
    ) -> tuple[list[str], list[tuple[Any, ...]]]:
        conn = duckdb.connect(database=":memory:")
        conn_holder.append(conn)
        try:
            self._prepare_rls_views(conn, tables, region_values)
            cursor = conn.execute(compiled_sql)
            col_names = [desc[0] for desc in cursor.description]
            raw_rows = cursor.fetchall()
            return col_names, raw_rows
        finally:
            conn.close()

    async def execute_readonly_select(
        self,
        principal: SecurityPrincipal,
        sql_query: str,
        *,
        limit: int = 50,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        with self._telemetry.start_span(
            "sandbox.duckdb.select",
            kind="client",
            attributes={
                "db.system": "duckdb",
                "semantic.governance.badge": "SANDBOX_EXPLORATORY",
            },
        ) as span:
            effective_limit = max(1, min(int(limit), self._max_rows))
            compiled_sql, referenced_tables = validate_and_rewrite_sandbox_sql(
                principal,
                sql_query,
                effective_limit=effective_limit,
            )
            effective_regions = [r.value for r in principal.effective_regions()]
            if not effective_regions:
                raise SandboxSqlViolationError("Principal has no authorized territorial regions.")
            span.set_attribute("semantic.rls.regions", tuple(effective_regions))
            span.set_attribute("sandbox.tables_used", referenced_tables)

            conn_holder: list[duckdb.DuckDBPyConnection] = []
            worker_task = asyncio.create_task(
                asyncio.to_thread(
                    self._run_query_sync,
                    conn_holder,
                    compiled_sql,
                    referenced_tables,
                    effective_regions,
                )
            )
            try:
                col_names, raw_rows = await asyncio.wait_for(
                    asyncio.shield(worker_task),
                    timeout=self._timeout_seconds,
                )
            except TimeoutError as exc:
                if conn_holder:
                    conn_holder[0].interrupt()
                with contextlib.suppress(Exception):
                    await worker_task
                raise SandboxSqlViolationError(
                    f"Sandbox SQL query exceeded {self._timeout_seconds:.2f}s execution timeout."
                ) from exc
            except duckdb.Error as exc:
                raise SandboxSqlViolationError(f"DuckDB sandbox execution error: {exc}") from exc

            rows = [
                {col: _normalize_cell(val) for col, val in zip(col_names, raw_row, strict=True)}
                for raw_row in raw_rows
            ]
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return {
                "engine": "duckdb_sandbox_readonly",
                "tables_used": list(referenced_tables),
                "rls_regions_applied": effective_regions,
                "compiled_sql": compiled_sql,
                "row_count": len(rows),
                "rows": rows,
                "latency_ms": elapsed_ms,
            }
