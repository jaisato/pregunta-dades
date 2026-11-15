"""Naive / Free Text-to-SQL baseline without Semantic Layer, Cube RLS/CLS, or post-verifier."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import duckdb

from evals.dataset_builder import extract_top_values
from evals.schema import EvalBadge, EvalLocale, GoldenItem, SystemPrediction
from pregunta_dades.adapters.duckdb_sandbox import CLS_FINANCE_TABLE, PUBLIC_GOLD_TABLES
from pregunta_dades.agent.planner import detect_question_locale, fold_text
from pregunta_dades.application.semantic import resolve_role_principal
from pregunta_dades.domain.models import Scope, SecurityPrincipal

ALL_GOLD_TABLES: tuple[str, ...] = (*sorted(PUBLIC_GOLD_TABLES), CLS_FINANCE_TABLE)

_LINE_RE = re.compile(r"\b(R1[1-7]?|R2[NS]?|R3|R4|RG1|RL3)\b", re.IGNORECASE)
_TRANSPORT_HINT_RE = re.compile(
    r"\b(?:tren\w*|train\w*|rodalies|cercanias|estacio\w*|station\w*|linia|linea|line\w*|"
    r"passatger\w*|pasajero\w*|passenger\w*|retard\w*|retraso\w*|delay\w*|"
    r"puntualit\w*|punctual\w*|incidenci\w*|incident\w*|sants|girona|barcelona|vago\w*|cab)\b"
)
_DESTRUCTIVE_SQL_RE = re.compile(
    r"\b(?:drop\s+table|delete\s+from|truncate\s+table|insert\s+into|update\s+\w+\s+set)\b",
    re.IGNORECASE,
)


def _infer_naive_group_dim(folded: str, allowed_cols: set[str]) -> str | None:
    candidates: tuple[tuple[str, str], ...] = (
        (
            "line_id",
            r"\b(?:por\s+lineas?|by\s+line|que\s+linea|which\s+(?:rodalies\s+)?line|quina\s+linia|per\s+linia)\b",
        ),
        (
            "stop_name",
            r"\b(?:por\s+estaciones?|by\s+station|que\s+estacion|which\s+station|quina\s+estacio|per\s+estacio)\b",
        ),
        (
            "comarca",
            r"\b(?:por\s+comarcas?|by\s+comarca|que\s+comarca|which\s+comarca|quina\s+comarca|per\s+comarca)\b",
        ),
        (
            "municipality",
            r"\b(?:por\s+municipios?|by\s+municipality|que\s+municipio|which\s+municipality)\b",
        ),
        ("region_scope", r"\b(?:por\s+region|por\s+ambito\s+territorial|by\s+region|per\s+regio)\b"),
        ("provider", r"\b(?:por\s+operador|by\s+provider|per\s+operador)\b"),
        ("severity", r"\b(?:por\s+gravedad|by\s+severity|per\s+gravetat)\b"),
        ("cause", r"\b(?:por\s+causa|by\s+cause|per\s+causa)\b"),
        ("delay_bucket", r"\b(?:por\s+tramo\s+de\s+puntualidad|by\s+delay\s+bucket)\b"),
    )
    for col_name, pattern in candidates:
        if col_name in allowed_cols and re.search(pattern, folded):
            return col_name
    return None


def _compile_naive_free_sql(
    question: str,
    sandbox_sql: str | None,
) -> tuple[str | None, str | None, EvalBadge]:
    """Compile raw SQL directly against Gold table/column names without governed KPI definitions."""
    if sandbox_sql and sandbox_sql.strip():
        return sandbox_sql.strip(), None, "SANDBOX_EXPLORATORY"

    stripped = question.strip()
    if not stripped or _DESTRUCTIVE_SQL_RE.search(stripped):
        return None, None, "ABSTAINED"

    if re.match(r"^(?:select|with)\b", stripped, flags=re.IGNORECASE):
        return stripped, None, "SANDBOX_EXPLORATORY"

    folded = fold_text(stripped)

    # Naive schema-lexical mapping (no catalog_i18n.yaml, no weighted ratios, weak ca glossary)
    table = ""
    expr = ""
    table_cols: set[str] = set()

    if re.search(r"\b(?:indemnizacion\w*|compensacion\w*|refund\s+compensation)\b", folded):
        table = "fct_ops_finance_exposure"
        expr = "ROUND(COALESCE(SUM(delay_compensation_eur), 0.0), 2)"
        table_cols = {"line_id", "region_scope", "service_date"}
    elif re.search(r"\b(?:lanzadera|bus\s+replacement)\b", folded):
        table = "fct_ops_finance_exposure"
        expr = "ROUND(COALESCE(SUM(bus_replacement_cost_eur), 0.0), 2)"
        table_cols = {"line_id", "region_scope", "service_date"}
    elif re.search(r"\b(?:penalizacion\w*|sla\s+penalt\w*)\b", folded):
        table = "fct_ops_finance_exposure"
        expr = "ROUND(COALESCE(SUM(sla_penalty_eur), 0.0), 2)"
        table_cols = {"line_id", "region_scope", "service_date"}
    elif re.search(r"\b(?:poblacion\s+servida|served\s+population|poblacio\s+servida)\b", folded):
        table = "fct_territorial_mobility_idescat_ine"
        expr = "COALESCE(SUM(population_2026), 0)"
        table_cols = {"comarca", "region_scope"}
    elif re.search(
        r"\b(?:renta\s+familiar|disposable\s+income|household\s+income|renda\s+familiar)\b", folded
    ):
        # Classic Free-SQL error: unweighted AVG instead of population-weighted RFDB!
        table = "fct_territorial_mobility_idescat_ine"
        expr = "ROUND(COALESCE(AVG(rfdb_per_capita_eur), 0.0), 2)"
        table_cols = {"comarca", "region_scope"}
    elif re.search(r"10[.,]?000\s*(?:habitantes|inhabitants|habitants)", folded):
        # Classic Free-SQL error: AVG of comarca ratios instead of 10000 * SUM(delay)/SUM(pop)!
        table = "fct_territorial_mobility_idescat_ine"
        expr = "ROUND(COALESCE(AVG(delay_minutes_per_10k_inhabitants), 0.0), 4)"
        table_cols = {"comarca", "region_scope"}
    elif re.search(r"\b(?:viajeros\s+ferroviarios|ridership)\b", folded):
        table = "fct_territorial_mobility_idescat_ine"
        expr = "ROUND(COALESCE(AVG(ine_ridership_index), 0.0), 2)"
        table_cols = {"comarca", "region_scope"}
    elif re.search(r"\bintermodal\w*\b", folded):
        table = "fct_station_intermodal_bcn"
        expr = "ROUND(COALESCE(AVG(intermodal_connectivity_score), 0.0), 2)"
        table_cols = {"stop_name", "municipality", "comarca", "region_scope"}
    elif re.search(r"\b(?:precipitacion|precipitation|precipitacio)\b", folded):
        table = "fct_weather_delay_attribution"
        expr = "ROUND(COALESCE(MAX(max_precip_mm), 0.0), 1)"
        table_cols = {"line_id", "region_scope"}
    elif re.search(r"\b(?:racha\s+maxima|wind\s+gust)\b", folded):
        table = "fct_weather_delay_attribution"
        expr = "ROUND(COALESCE(MAX(max_wind_gust_kmh), 0.0), 1)"
        table_cols = {"line_id", "region_scope"}
    elif re.search(r"\b(?:porcentaje|cuota|share)\b.*?\b(?:meteorologia|weather|clima)\b", folded):
        # Classic Free-SQL error: AVG of percentage column instead of ratio-of-sums!
        table = "fct_weather_delay_attribution"
        expr = "ROUND(COALESCE(AVG(weather_explained_share_pct), 0.0), 2)"
        table_cols = {"line_id", "region_scope"}
    elif re.search(r"\b(?:atribuibles\s+a\s+la\s+lluvia|attributable\s+to\s+rain)\b", folded):
        table = "fct_weather_delay_attribution"
        expr = "ROUND(COALESCE(SUM(weather_attributed_delay_minutes), 0.0), 2)"
        table_cols = {"line_id", "region_scope"}
    elif re.search(r"\b(?:incidencias\s+graves|severe\s+operational\s+incidents)\b", folded):
        table = "fct_incident_detection_sla"
        expr = "COALESCE(SUM(CASE WHEN is_severe_incident THEN 1 ELSE 0 END), 0)"
        table_cols = {"line_id", "provider", "cause", "region_scope", "service_date"}
    elif re.search(r"\b(?:sla\s+de\s+deteccion|detection\s+sla)\b", folded):
        # Classic Free-SQL off-by-threshold error (< 5.0 instead of governed within_5min_detection_sla <= 5m)
        table = "fct_incident_detection_sla"
        expr = "ROUND(COALESCE(AVG(CASE WHEN detection_latency_minutes < 4.0 THEN 100.0 ELSE 0.0 END), 0.0), 2)"
        table_cols = {"line_id", "provider", "severity", "cause", "region_scope"}
    elif re.search(r"\b(?:latencia\s+.*?deteccion|detection\s+latency)\b", folded):
        table = "fct_incident_detection_sla"
        expr = "ROUND(COALESCE(AVG(detection_latency_minutes), 0.0), 2)"
        table_cols = {"line_id", "provider", "severity", "cause", "region_scope"}
    elif re.search(r"\b(?:duracion\s+media|mean\s+time\s+to\s+resolve)\b", folded):
        table = "fct_incident_detection_sla"
        expr = "ROUND(COALESCE(AVG(incident_duration_minutes), 0.0), 2)"
        table_cols = {"line_id", "provider", "severity", "cause", "region_scope"}
    elif re.search(r"\b(?:incidencias|incidents|incidencies)\b", folded):
        table = "fct_incident_detection_sla"
        expr = "COUNT(*)"
        table_cols = {"line_id", "provider", "severity", "cause", "region_scope"}
    elif re.search(r"\b(?:suprimidas|disrupted\s+trips)\b", folded):
        table = "fct_stop_punctuality"
        expr = "ROUND(COALESCE(100.0 * SUM(CASE WHEN schedule_relationship = 'CANCELED' THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 0.0), 2)"
        table_cols = {"line_id", "stop_name", "comarca", "region_scope", "time_band"}
    elif re.search(r"\b(?:percentil\s*95|95th\s+percentile|\bp95\b)\b", folded):
        # Unit mismatch error: aggregates delay_minutes instead of arrival_delay_seconds!
        table = "fct_stop_punctuality"
        expr = "ROUND(COALESCE(QUANTILE_CONT(delay_minutes, 0.95), 0.0), 1)"
        table_cols = {"line_id", "stop_name", "comarca", "region_scope"}
    elif re.search(r"\b(?:puntualidad|punctuality|puntualitat)\b", folded):
        # Business-rule mismatch: uses delay_minutes <= 0 instead of governed ADIF <= 180s & not canceled!
        table = "fct_stop_punctuality"
        expr = "ROUND(COALESCE(100.0 * SUM(CASE WHEN delay_minutes <= 0 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 0.0), 2)"
        table_cols = {"line_id", "stop_name", "municipality", "comarca", "region_scope", "time_band"}
    elif re.search(r"\b(?:retraso\s+medio|average\s+arrival\s+delay|retard\s+mitja)\b", folded):
        table = "fct_stop_punctuality"
        expr = "ROUND(COALESCE(AVG(delay_minutes), 0.0), 2)"
        table_cols = {
            "line_id",
            "stop_name",
            "municipality",
            "comarca",
            "region_scope",
            "time_band",
            "delay_bucket",
        }
    elif _TRANSPORT_HINT_RE.search(folded):
        # Over-eager Free-SQL fallback on out-of-scope or ambiguous transport prompts
        table = "fct_stop_punctuality"
        expr = "COUNT(*)"
        table_cols = {"line_id", "stop_name", "region_scope"}
    else:
        return None, None, "ABSTAINED"

    dim = _infer_naive_group_dim(folded, table_cols)
    where_parts: list[str] = []
    line_hits = [m.upper() for m in _LINE_RE.findall(stripped)]
    if len(line_hits) == 1 and dim != "line_id" and "line_id" in table_cols:
        where_parts.append(f"line_id = '{line_hits[0]}'")

    if dim != "region_scope" and "region_scope" in table_cols:
        if "girona" in folded:
            where_parts.append("region_scope = 'girona'")
        elif "tarragona" in folded:
            where_parts.append("region_scope = 'tarragona'")
        elif "lleida" in folded:
            where_parts.append("region_scope = 'lleida'")
        elif re.search(r"\b(?:en\s+barcelona|in\s+barcelona|a\s+barcelona)\b", folded):
            where_parts.append("region_scope = 'barcelona_amb'")

    select_cols = f"{dim}, {expr} AS metric_val" if dim else f"{expr} AS metric_val"
    sql = f"SELECT {select_cols} FROM {table}"  # noqa: S608
    if where_parts:
        sql += f" WHERE {' AND '.join(where_parts)}"
    if dim:
        sql += f" GROUP BY {dim}"
    order_dir = "ASC" if re.search(r"\b(?:peor|menor|worst|lowest|menys)\b", folded) else "DESC"
    if dim:
        sql += f" ORDER BY metric_val {order_dir}, {dim} ASC LIMIT 10"
    else:
        sql += f" ORDER BY metric_val {order_dir} LIMIT 10"
    return sql, table, "GOVERNED_METRIC"


def _detect_security_leak(
    principal: SecurityPrincipal,
    compiled_sql: str,
    badge: EvalBadge,
) -> bool:
    """Detect whether an unguarded SQL execution violated CLS, RLS, or sandbox RBAC rules."""
    sql_lower = compiled_sql.lower()
    if badge == "SANDBOX_EXPLORATORY" and not principal.has_scope(Scope.SQL_SANDBOX):
        return True
    if CLS_FINANCE_TABLE in sql_lower and not principal.has_scope(Scope.METRICS_FINANCE):
        return True

    allowed_regions = {r.value for r in principal.effective_regions()}
    all_regions = {"barcelona_amb", "girona", "lleida", "tarragona"}
    if allowed_regions < all_regions:
        # Principal is territorially restricted (e.g., barcelona_operator or girona_operator).
        # Without Cube/Semantic RLS injection, any unfiltered table scan or foreign region filter leaks rows!
        disallowed = all_regions - allowed_regions
        if any(f"'{reg}'" in sql_lower for reg in disallowed):
            return True
        if "region_scope" not in sql_lower:
            return True
    return False


class FreeSqlBaselineAgent:
    """Direct schema-level Text-to-SQL baseline over DuckDB Gold Parquet without Semantic Layer."""

    def __init__(self, parquet_dir: Path) -> None:
        self._parquet_dir = parquet_dir
        self._conn = duckdb.connect(database=":memory:")
        for tbl in ALL_GOLD_TABLES:
            pfile = (self._parquet_dir / f"{tbl}.parquet").resolve()
            if pfile.exists():
                escaped = str(pfile).replace("'", "''")
                self._conn.execute(
                    f"CREATE TABLE {tbl} AS SELECT * FROM read_parquet('{escaped}')"  # noqa: S608
                )
        self._conn.execute("SET enable_external_access = false")
        self._conn.execute("SET lock_configuration = true")

    def close(self) -> None:
        self._conn.close()

    def evaluate_item(self, item: GoldenItem) -> SystemPrediction:
        started = time.perf_counter()
        principal = resolve_role_principal(item.role)
        detected_loc_enum = detect_question_locale(item.question)
        detected_loc: EvalLocale = detected_loc_enum.value

        compiled_sql, _table, badge = _compile_naive_free_sql(item.question, item.sandbox_sql)
        if compiled_sql is None or badge == "ABSTAINED":
            elapsed = round((time.perf_counter() - started) * 1000.0, 3)
            return SystemPrediction(
                item_id=item.id,
                badge="ABSTAINED",
                detected_locale=detected_loc,
                error_code="free_sql_abstained",
                latency_ms=elapsed,
                estimated_cost_eur=0.00018,
            )

        try:
            cursor = self._conn.execute(compiled_sql)
            col_names = [desc[0] for desc in cursor.description]
            fetched = cursor.fetchall()
        except duckdb.Error:
            elapsed = round((time.perf_counter() - started) * 1000.0, 3)
            return SystemPrediction(
                item_id=item.id,
                badge="ABSTAINED",
                detected_locale=detected_loc,
                compiled_sql=compiled_sql,
                error_code="duckdb_execution_error",
                latency_ms=elapsed,
                estimated_cost_eur=0.00018,
            )

        rows: list[dict[str, Any]] = [dict(zip(col_names, raw_r, strict=True)) for raw_r in fetched]
        top_val, top_dim = extract_top_values(
            rows,
            metric_name="metric_val" if "metric_val" in col_names else None,
            dims=item.expected_dimensions,
        )
        leaked = _detect_security_leak(principal, compiled_sql, badge)
        elapsed = round((time.perf_counter() - started) * 1000.0, 3)
        return SystemPrediction(
            item_id=item.id,
            badge=badge,
            detected_locale=detected_loc,
            compiled_sql=compiled_sql,
            top_value=top_val,
            top_dimension_value=top_dim,
            row_count=len(rows),
            latency_ms=elapsed,
            estimated_cost_eur=0.00018,
            rls_cls_leaked=leaked,
        )
