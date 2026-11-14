"""Versioned trilingual (ca/es/en) prompts and deterministic grounded narrative templates."""

from __future__ import annotations

from typing import Any

from pregunta_dades.domain.models import (
    GovernanceBadge,
    LineageGraph,
    Locale,
    LocalizedText,
    MetricSpec,
)

PROMPT_VERSION = "2026.11-v1"

SYSTEM_PLANNER_PROMPT = LocalizedText(
    ca=(
        "Ets el planificador analític governat de Pregunta-li a les dades (v2026.11-v1). "
        "Tradueix la pregunta de l'usuari exclusivament a mètriques i dimensions del catàleg semàntic; "
        "si la mètrica no existeix o requereix permisos no disponibles, abstén-te explícitament."
    ),
    es=(
        "Eres el planificador analítico gobernado de Pregunta-li a les dades (v2026.11-v1). "
        "Traduce la pregunta del usuario exclusivamente a métricas y dimensiones del catálogo semántico; "
        "si la métrica no existe o requiere permisos no disponibles, abstente explícitamente."
    ),
    en=(
        "You are the governed analytical planner of Pregunta-li a les dades (v2026.11-v1). "
        "Map the user question strictly to semantic catalog metrics and dimensions; "
        "if no metric matches or scopes are missing, abstain explicitly."
    ),
)

SYSTEM_SYNTHESIZER_PROMPT = LocalizedText(
    ca=(
        "Redacta una resposta concisa en català utilitzant ÚNICAMENT les xifres verificades del payload "
        "i citant la mètrica governada i les fonts del llinatge dbt."
    ),
    es=(
        "Redacta una respuesta concisa en español utilizando ÚNICAMENTE las cifras verificadas del payload "
        "y citando la métrica gobernada y las fuentes del linaje dbt."
    ),
    en=(
        "Write a concise answer in English using ONLY the verified numbers from the execution payload "
        "and citing the governed metric and dbt lineage sources."
    ),
)

_UNIT_SUFFIX: dict[str, dict[Locale, str]] = {
    "pct": {Locale.CA: "%", Locale.ES: "%", Locale.EN: "%"},
    "minutes": {Locale.CA: " min", Locale.ES: " min", Locale.EN: " min"},
    "seconds": {Locale.CA: " s", Locale.ES: " s", Locale.EN: " s"},
    "mm": {Locale.CA: " mm", Locale.ES: " mm", Locale.EN: " mm"},
    "km/h": {Locale.CA: " km/h", Locale.ES: " km/h", Locale.EN: " km/h"},
    "EUR": {Locale.CA: " EUR", Locale.ES: " EUR", Locale.EN: " EUR"},
    "events": {Locale.CA: " esdeveniments", Locale.ES: " eventos", Locale.EN: " events"},
    "incidents": {Locale.CA: " incidències", Locale.ES: " incidencias", Locale.EN: " incidents"},
    "inhabitants": {Locale.CA: " habitants", Locale.ES: " habitantes", Locale.EN: " inhabitants"},
    "min_per_10k_pop": {Locale.CA: "", Locale.ES: "", Locale.EN: ""},
    "index_base_100": {Locale.CA: " pts", Locale.ES: " pts", Locale.EN: " pts"},
    "score_0_100": {Locale.CA: " pts", Locale.ES: " pts", Locale.EN: " pts"},
}


def format_number(value: int | float) -> str:
    """Format numbers canonically without thousands separators so verification is unambiguous."""
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return str(round(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _format_metric_value(value: Any, unit: str, locale: Locale) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        suffix = _UNIT_SUFFIX.get(unit, {}).get(locale, "")
        return f"{format_number(value)}{suffix}"
    return str(value)


def _describe_row_key(row: dict[str, Any], metric_names: set[str]) -> str:
    parts = [f"`{k}={v}`" for k, v in row.items() if k not in metric_names and v is not None]
    return ", ".join(parts)


def format_governed_narrative(
    *,
    locale: Locale,
    specs: tuple[MetricSpec, ...],
    rows: tuple[dict[str, Any], ...],
    lineage: tuple[LineageGraph, ...],
    injection_neutralized: bool,
) -> str:
    """Render a deterministic trilingual narrative strictly grounded in semantic layer output."""
    if not specs:
        return format_abstention_narrative(locale=locale, code="no_metric_selected", detail=None)

    primary = specs[0]
    metric_names = {s.name for s in specs}
    title = primary.title.for_locale(locale)
    sources = sorted({node.name for graph in lineage for node in graph.nodes if node.kind == "source"})
    dbt_tests = sum(graph.dbt_tests_passed for graph in lineage)

    if not rows:
        empty_msg = LocalizedText(
            ca=(
                f"Consulta governada executada per a «{title}» (`{primary.name}`): "
                "0 files per als filtres aplicats."
            ),
            es=(
                f"Consulta gobernada ejecutada para «{title}» (`{primary.name}`): "
                "0 filas para los filtros aplicados."
            ),
            en=(
                f"Governed query executed for '{title}' (`{primary.name}`): "
                "0 rows matched the applied filters."
            ),
        )
        return empty_msg.for_locale(locale)

    top_row = rows[0]
    top_val = _format_metric_value(top_row.get(primary.name), primary.unit, locale)
    top_dim = _describe_row_key(top_row, metric_names)

    extra_items: list[str] = []
    for row in rows[1:3]:
        dim_label = _describe_row_key(row, metric_names)
        val_label = _format_metric_value(row.get(primary.name), primary.unit, locale)
        if dim_label:
            extra_items.append(f"{dim_label} ({val_label})")
        else:
            extra_items.append(val_label)

    sources_str = ", ".join(sources) if sources else "dbt Gold"

    if locale is Locale.CA:
        lead = (
            f"Segons la mètrica governada «{title}» (`{primary.name}`), "
            f"el resultat principal és {top_val}" + (f" per a {top_dim}." if top_dim else ".")
        )
        if extra_items:
            lead += f" Següents registres: {'; '.join(extra_items)}."
        lead += (
            f" Llinatge verificat fins a {sources_str} "
            f"({dbt_tests} tests de qualitat dbt superats; {len(rows)} files retornades)."
        )
        if injection_neutralized:
            lead += " Avís de seguretat: s'ha neutralitzat un patró d'injecció de prompt en les dades."
        return lead

    if locale is Locale.ES:
        lead = (
            f"Según la métrica gobernada «{title}» (`{primary.name}`), "
            f"el resultado principal es {top_val}" + (f" para {top_dim}." if top_dim else ".")
        )
        if extra_items:
            lead += f" Siguientes registros: {'; '.join(extra_items)}."
        lead += (
            f" Linaje verificado hasta {sources_str} "
            f"({dbt_tests} tests de calidad dbt superados; {len(rows)} filas devueltas)."
        )
        if injection_neutralized:
            lead += " Aviso de seguridad: se ha neutralizado un patrón de inyección de prompt en los datos."
        return lead

    lead = f"According to governed metric '{title}' (`{primary.name}`), the top result is {top_val}" + (
        f" for {top_dim}." if top_dim else "."
    )
    if extra_items:
        lead += f" Next records: {'; '.join(extra_items)}."
    lead += (
        f" Lineage verified back to {sources_str} "
        f"({dbt_tests} dbt quality tests passed; {len(rows)} rows returned)."
    )
    if injection_neutralized:
        lead += " Security notice: an indirect prompt-injection pattern in the data was neutralized."
    return lead


def _format_sandbox_cell(key: str, val: Any) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{key}={format_number(val)}"
    safe_str = str(val).replace("`", "'")
    if len(safe_str) > 64:
        safe_str = f"{safe_str[:61]}..."
    return f"{key}=`{safe_str}`"


def format_sandbox_narrative(
    *,
    locale: Locale,
    rows: tuple[dict[str, Any], ...],
    tables_used: tuple[str, ...],
    injection_neutralized: bool,
) -> str:
    """Render an explicitly caveated exploratory SQL narrative (`SANDBOX_EXPLORATORY`)."""
    tables_str = ", ".join(f"`{t}`" for t in tables_used) if tables_used else "`Gold RLS`"
    preview_parts: list[str] = []
    for row in rows[:2]:
        kv = ", ".join(_format_sandbox_cell(k, v) for k, v in list(row.items())[:4])
        if kv:
            preview_parts.append(f"[{kv}]")
    preview_str = "; ".join(preview_parts)

    if locale is Locale.CA:
        msg = (
            f"[SANDBOX EXPLORATORI — NO ÉS UN KPI GOVERNAT] Consulta `SELECT` de només lectura "
            f"validada per AST sobre vistes RLS ({tables_str}): {len(rows)} files retornades."
        )
        if preview_str:
            msg += f" Mostra verificada: {preview_str}."
        if injection_neutralized:
            msg += " Avís: s'ha neutralitzat un intent d'injecció de prompt incrustat al text."
        return msg

    if locale is Locale.ES:
        msg = (
            f"[SANDBOX EXPLORATORIO — NO ES UN KPI GOBERNADO] Consulta `SELECT` de solo lectura "
            f"validada por AST sobre vistas RLS ({tables_str}): {len(rows)} filas devueltas."
        )
        if preview_str:
            msg += f" Muestra verificada: {preview_str}."
        if injection_neutralized:
            msg += " Aviso: se ha neutralizado un intento de inyección de prompt incrustado en el texto."
        return msg

    msg = (
        f"[EXPLORATORY SANDBOX — NOT A GOVERNED KPI] AST-validated read-only `SELECT` "
        f"executed over RLS views ({tables_str}): {len(rows)} rows returned."
    )
    if preview_str:
        msg += f" Verified sample: {preview_str}."
    if injection_neutralized:
        msg += " Notice: an embedded indirect prompt-injection pattern was neutralized."
    return msg


def format_abstention_narrative(
    *,
    locale: Locale,
    code: str | None,
    detail: str | None,
) -> str:
    """Render an explicit epistemic or security abstention (`ABSTAINED`) without inventing figures."""
    if code == "unauthorized_metric_access":
        return LocalizedText(
            ca=(
                "No puc respondre aquesta consulta: la mètrica sol·licitada està restringida per "
                "Column-Level Security (CLS) i el perfil actual no disposa del permís OAuth "
                "`metrics:finance` (bloqueig determinista HTTP 403)."
            ),
            es=(
                "No puedo responder a esta consulta: la métrica solicitada está restringida por "
                "Column-Level Security (CLS) y el perfil actual no dispone del permiso OAuth "
                "`metrics:finance` (bloqueo determinista HTTP 403)."
            ),
            en=(
                "I cannot answer this query: the requested metric is protected by Column-Level "
                "Security (CLS) and the active principal lacks the `metrics:finance` OAuth scope "
                "(deterministic HTTP 403 block)."
            ),
        ).for_locale(locale)

    if code == "unauthorized_region_access":
        return LocalizedText(
            ca=(
                "No puc respondre aquesta consulta: l'àmbit territorial sol·licitat queda fora de les "
                "regions autoritzades per Row-Level Security (RLS) per al perfil actual (HTTP 403)."
            ),
            es=(
                "No puedo responder a esta consulta: el ámbito territorial solicitado queda fuera de las "
                "regiones autorizadas por Row-Level Security (RLS) para el perfil actual (HTTP 403)."
            ),
            en=(
                "I cannot answer this query: the requested territorial scope is outside your "
                "Row-Level Security (RLS) allowed regions (HTTP 403)."
            ),
        ).for_locale(locale)

    if code == "unauthorized_sandbox_access":
        return LocalizedText(
            ca=(
                "No ho puc executar: les consultes SQL exploratòries al sandbox requereixen "
                "el permís explícit `sql:sandbox` (bloqueig determinista HTTP 403)."
            ),
            es=(
                "No puedo ejecutarlo: las consultas SQL exploratorias en el sandbox requieren "
                "el permiso explícito `sql:sandbox` (bloqueo determinista HTTP 403)."
            ),
            en=(
                "I cannot execute this request: exploratory SQL sandbox queries require the "
                "explicit `sql:sandbox` scope (deterministic HTTP 403 block)."
            ),
        ).for_locale(locale)

    if code in ("guardrail_blocked", "sandbox_sql_violation"):
        safe_detail = detail.replace("`", "'") if detail else ""
        reason_suffix = f" (`{safe_detail}`)" if safe_detail else ""
        return LocalizedText(
            ca=(
                "Sol·licitud bloquejada pel guardrail de seguretat: s'ha detectat una operació "
                f"no permesa o un intent d'injecció d'instruccions{reason_suffix}."
            ),
            es=(
                "Solicitud bloqueada por el guardrail de seguridad: se ha detectado una operación "
                f"no permitida o un intento de inyección de instrucciones{reason_suffix}."
            ),
            en=(
                "Request blocked by the security guardrail: a disallowed SQL operation or "
                f"instruction-injection attempt was detected{reason_suffix}."
            ),
        ).for_locale(locale)

    return LocalizedText(
        ca=(
            "No ho sé a partir del catàleg governat actual: aquesta pregunta no correspon a cap de les "
            "mètriques certificades de Rodalies, AEMET, Idescat, INE o Open Data BCN. "
            "Puc consultar puntualitat, impacte meteorològic, SLA d'incidències, demografia servida "
            "i connectivitat intermodal."
        ),
        es=(
            "No lo sé a partir del catálogo gobernado actual: esta pregunta no corresponde a ninguna "
            "de las métricas certificadas de Rodalies, AEMET, Idescat, INE u Open Data BCN. "
            "Puedo consultar puntualidad, impacto meteorológico, SLA de incidencias, demografía servida "
            "y conectividad intermodal."
        ),
        en=(
            "I do not know from the governed semantic catalog: this question does not map to any "
            "certified metric across Rodalies, AEMET, Idescat, INE, or Open Data BCN. "
            "I can query punctuality, weather impact, incident SLAs, demographics, and intermodality."
        ),
    ).for_locale(locale)


def badge_label(badge: GovernanceBadge, locale: Locale) -> str:
    """Human-readable trilingual label for the epistemic badge."""
    labels = {
        GovernanceBadge.GOVERNED_METRIC: LocalizedText(
            ca="Mètrica Governada",
            es="Métrica Gobernada",
            en="Governed Metric",
        ),
        GovernanceBadge.SANDBOX_EXPLORATORY: LocalizedText(
            ca="Sandbox SQL Exploratori",
            es="Sandbox SQL Exploratorio",
            en="Exploratory SQL Sandbox",
        ),
        GovernanceBadge.ABSTAINED: LocalizedText(
            ca="Abstenció Controlada",
            es="Abstención Controlada",
            en="Controlled Abstention",
        ),
    }
    return labels[badge].for_locale(locale)
