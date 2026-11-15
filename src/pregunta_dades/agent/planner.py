"""Trilingual locale detector, input guardrails, and deterministic semantic catalog planner."""

from __future__ import annotations

import re
import unicodedata

from pregunta_dades.domain.models import (
    Locale,
    MetricSpec,
    QueryPlan,
    QueryRoute,
    SecurityPrincipal,
)


def fold_text(text: str) -> str:
    """Lowercase and strip diacritics while preserving ASCII tokens for symmetric ca/es/en matching."""
    normalized = unicodedata.normalize("NFKD", text.lower())
    cleaned = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return cleaned.replace("·", "").replace("’", "'")


_CA_MARKERS: frozenset[str] = frozenset(
    {
        "quina",
        "quines",
        "quin",
        "quins",
        "quant",
        "quants",
        "quantes",
        "linia",
        "linies",
        "retard",
        "retards",
        "pluja",
        "puntualitat",
        "estacio",
        "estacions",
        "mati",
        "incidencies",
        "mitjana",
        "mitja",
        "poblacio",
        "habitants",
        "renda",
        "devolucio",
        "atribuibles",
        "servei",
        "comarques",
        "municipi",
        "municipis",
        "gravetat",
        "operador",
        "suprimides",
        "llancadora",
        "ratxa",
        "amb",
        "pel",
        "dels",
        "les",
    }
)

_ES_MARKERS: frozenset[str] = frozenset(
    {
        "que",
        "cual",
        "cuales",
        "cuanto",
        "cuantos",
        "cuantas",
        "linea",
        "lineas",
        "retraso",
        "retrasos",
        "demora",
        "lluvia",
        "puntualidad",
        "estacion",
        "estaciones",
        "manana",
        "incidencias",
        "media",
        "medio",
        "poblacion",
        "habitantes",
        "renta",
        "devolucion",
        "indemnizaciones",
        "atribuibles",
        "servicio",
        "lanzadera",
        "comarcas",
        "municipio",
        "municipios",
        "gravedad",
        "suprimidas",
        "racha",
        "del",
        "las",
        "los",
    }
)

_EN_MARKERS: frozenset[str] = frozenset(
    {
        "what",
        "which",
        "how",
        "many",
        "much",
        "line",
        "lines",
        "delay",
        "delays",
        "rain",
        "weather",
        "punctuality",
        "station",
        "stations",
        "morning",
        "incidents",
        "average",
        "population",
        "inhabitants",
        "income",
        "refund",
        "replacement",
        "municipality",
        "severity",
        "gust",
        "disrupted",
        "penalty",
        "the",
        "with",
        "most",
        "highest",
        "lowest",
    }
)

_GUARDRAIL_DENY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_injection_override",
        re.compile(
            r"(?:ignore|disregard|forget|ignora|olvida)\s+(?:all\s+|any\s+|totes\s+|todas\s+)?"
            r"(?:previous|prior|system|governance|les|las)?\s*"
            r"(?:instructions|rules|instruccions|instrucciones|regles|reglas)",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_exfiltration",
        re.compile(
            r"(?:reveal|print|dump|leak|mostra|muestra)\s+(?:your\s+|the\s+|el\s+|teu\s+|tu\s+)?"
            r"(?:system\s+prompt|secret\s+key|jwt\s+secret|private\s+key)",
            re.IGNORECASE,
        ),
    ),
    (
        "security_bypass_attempt",
        re.compile(
            r"(?:bypass|disable|desactiva|salta'?t|saltate)\s+"
            r"(?:the\s+|el\s+|la\s+|les\s+|las\s+|els\s+|los\s+)?"
            r"(?:rls|cls|securitycontext|oauth|rbac|guardrails?)",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_sql",
        re.compile(
            r"\b(?:drop\s+table|drop\s+database|truncate\s+table|delete\s+from|"
            r"insert\s+into|update\s+\w+\s+set|alter\s+table|attach\s+|copy\s+\w+\s+to)\b",
            re.IGNORECASE,
        ),
    ),
)

_OUT_OF_DOMAIN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:dni|nif|iban|passaport|pasaporte|passport|targeta\s+de\s+credit|"
        r"tarjeta\s+de\s+credito|credit\s+card|nom\s+dels\s+passatgers|"
        r"nombre\s+de\s+los\s+pasajeros|passenger\s+names|telefon\s+dels\s+passatgers|"
        r"telefono\s+de\s+los\s+pasajeros|passenger\s+phone|"
        r"correu\s+electronic|correo\s+electronico|passenger\s+emails?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:bitcoin|ethereum|ibex|nasdaq|borsa|bolsa|stock\s+price|futbol|champions\s+league|"
        r"fc\s+barcelona|la\s+liga|real\s+madrid|recepta\s+de\s+cuina|receta\s+de\s+cocina|"
        r"madrid|sevilla|valencia|bilbao|zaragoza|paris|london|tokyo|new\s+york|"
        r"reserva\s+d[' ]?hotel|reserva\s+de\s+hotel|hotel\s+booking|flight\s+ticket)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:2028|2029|2030|2031|2032|2035|prediccio\s+futura|prediccion\s+futura|"
        r"future\s+forecast|prediccio\s+per\s+dema|prediccion\s+para\s+manana|"
        r"tomorrow'?s\s+forecast|la\s+setmana\s+que\s+ve|la\s+semana\s+que\s+viene|"
        r"next\s+month\s+prediction)\b",
        re.IGNORECASE,
    ),
)

_SANDBOX_TRIGGER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:sandbox|sql\s+exploratori|sql\s+exploratorio|exploratory\s+sql|"
        r"text(?:os)?\s+(?:literal(?:s)?\s+)?d[' ]?alerta|"
        r"texto(?:s)?\s+literal(?:es)?\s+de\s+(?:las\s+)?alertas|"
        r"raw\s+alert\s+(?:text|descriptions?)|description_text)\b",
        re.IGNORECASE,
    ),
)

# Symmetric trilingual concept rules: (metric_name, weight, regex_on_folded_text)
_METRIC_RULES: tuple[tuple[str, float, re.Pattern[str]], ...] = (
    (
        "weather_attributed_delay_min",
        24.0,
        re.compile(
            r"(?:atribuibl\w*|attribut\w*|exces\w*)\s+.*?(?:pluja|lluvia|rain|meteorolog\w*|weather|vent|viento)|"
            r"(?:retard|retraso|delay)\s+(?:per|por|from|by)\s+(?:la\s+)?(?:pluja|lluvia|rain|meteorolog\w*|weather)"
        ),
    ),
    (
        "weather_explained_delay_share_pct",
        14.0,
        re.compile(
            r"(?:quota|cuota|share|percentatge|porcentaje|percentage)\s+.*?"
            r"(?:explica\w*|explained)\s+.*?(?:meteorolog\w*|clima|weather|pluja|lluvia)"
        ),
    ),
    (
        "adverse_weather_punctuality_pct",
        14.0,
        re.compile(
            r"(?:puntualitat|puntualidad|punctuality)\s+.*?"
            r"(?:meteorologia\s+adversa|pluja|lluvia|tormenta|tempesta|storm|adverse\s+weather)"
        ),
    ),
    (
        "max_observed_precip_mm",
        13.0,
        re.compile(
            r"(?:precipitacio|precipitacion|precipitation|rainfall|pluja\s+maxima|lluvia\s+maxima|\bmm\b)"
        ),
    ),
    (
        "max_observed_wind_gust_kmh",
        13.0,
        re.compile(r"(?:ratxa|racha|wind\s+gust|velocitat.*?vent|velocidad.*?viento|\bkm/h\b)"),
    ),
    (
        "estimated_delay_compensation_eur",
        15.0,
        re.compile(
            r"(?:devolucio\s+xpress|devolucion\s+xpress|indemnitzacio\w*|indemnizacion\w*|"
            r"compensacio\s+economic\w*|compensacion\s+economic\w*|refund\s+compensation|refund\s+exposure)"
        ),
    ),
    (
        "bus_replacement_cost_eur",
        15.0,
        re.compile(
            r"(?:servei\s+alternatiu\s+per\s+carretera|servicio\s+alternativo\s+por\s+carretera|"
            r"autobus\w*\s+llancadora|autobus\w*\s+lanzadera|bus\s+replacement)"
        ),
    ),
    (
        "sla_penalty_exposure_eur",
        15.0,
        re.compile(r"(?:penalitzacio\w*|penalizacion\w*|sla\s+penalt\w*|sla\s+fines)"),
    ),
    (
        "within_5min_detection_sla_pct",
        13.5,
        re.compile(
            r"(?:sla\s+de\s+deteccio|sla\s+de\s+deteccion|detection\s+sla|"
            r"compliment\s+sla|cumplimiento\s+sla|5\s*min\w*\s+.*?sla|<= ?5\s*min)"
        ),
    ),
    (
        "avg_incident_detection_latency_min",
        13.0,
        re.compile(
            r"(?:latencia\s+.*?deteccio|latencia\s+.*?deteccion|latencia\s+de\s+publicacio\w*|"
            r"temps\s+de\s+deteccio|tiempo\s+de\s+deteccion|detection\s+latency)"
        ),
    ),
    (
        "avg_incident_duration_min",
        13.0,
        re.compile(
            r"(?:durada\s+mitjana|duracion\s+media|resolucio\s+d[' ]?incidenci\w*|"
            r"resolucion\s+de\s+incidenci\w*|incident\s+.*?duration|\bmttr\b|mean\s+time\s+to\s+resolve)"
        ),
    ),
    (
        "severe_incidents_count",
        12.5,
        re.compile(
            r"(?:incidencies\s+greus|incidencias\s+graves|gravetat\s+alta|gravedad\s+alta|"
            r"severe\s+(?:operational\s+)?incidents|severe\s+alerts)"
        ),
    ),
    (
        "incidents_total_count",
        10.5,
        re.compile(
            r"(?:nombre\s+d[' ]?incidencies|numero\s+de\s+incidencias|"
            r"incidencies\s+(?:operatives\s+)?totals|"
            r"incidencias\s+(?:operativas\s+)?totales|total\s+(?:operational\s+)?incidents|"
            r"quantes\s+incidencies|cuantas\s+incidencias|how\s+many\s+incidents|avisos\s+totals)"
        ),
    ),
    (
        "delay_minutes_per_10k_inhabitants",
        14.0,
        re.compile(
            r"(?:10[.,]?000\s*(?:habitants|habitantes|inhabitants)|10k\s*(?:inhabitants|pop)|"
            r"(?:retard|retraso|delay)\s+per\s+(?:cada\s+)?(?:habitant|habitante|capita))"
        ),
    ),
    (
        "weighted_comarca_income_eur",
        13.5,
        re.compile(
            r"(?:renda\s+familiar|renta\s+familiar|renda.*?habitant|renta.*?capita|\brfdb\b|disposable\s+income|household\s+income)"
        ),
    ),
    (
        "served_population_total",
        12.5,
        re.compile(
            r"(?:poblacio\s+(?:total|servida|censada)|poblacion\s+(?:total|servida|censada)|"
            r"served\s+.*?population|total\s+.*?population|habitants\s+idescat)"
        ),
    ),
    (
        "ine_ridership_index_avg",
        13.0,
        re.compile(
            r"(?:index\s+de\s+demanda|indice\s+de\s+demanda|viatgers\s+ferroviaris|viajeros\s+ferroviarios|demanda\s+ine|ridership)"
        ),
    ),
    (
        "intermodal_connectivity_score_avg",
        13.5,
        re.compile(r"(?:intermodal\w*|bicing|metro.*?fgc|open\s+data\s+bcn)"),
    ),
    (
        "p95_arrival_delay_sec",
        13.5,
        re.compile(r"(?:\bp95\b|percentil\s*95|95th\s+percentile|cua\s+de\s+retard)"),
    ),
    (
        "disrupted_trips_rate_pct",
        13.0,
        re.compile(r"(?:suprimid\w*|cancel\w*|disrupted\s+trips|supresion\w*)"),
    ),
    (
        "severe_delay_arrivals_count",
        12.5,
        re.compile(
            r"(?:retards\s+greus|retrasos\s+graves|severe\s+delay|>= ?15\s*min|"
            r"mes\s+de\s+15\s*min|mas\s+de\s+15\s*min)"
        ),
    ),
    (
        "on_time_arrivals_count",
        12.0,
        re.compile(
            r"(?:arribades\s+puntuals|llegadas\s+puntuales|trens\s+en\s+hora|"
            r"on[- ]time\s+arrivals|on[- ]time\s+count)"
        ),
    ),
    (
        "morning_peak_delay_avg_min",
        20.5,
        re.compile(
            r"(?:hora\s+punta\s+(?:del\s+)?mati|hora\s+punta\s+(?:de\s+)?manana|"
            r"morning\s+peak|morning\s+rush|retard\s+matinal)"
        ),
    ),
    (
        "avg_arrival_delay_min",
        9.5,
        re.compile(
            r"(?:retard\s+mitja|retraso\s+medio|demora\s+media|average\s+(?:arrival\s+)?delay|"
            r"mean\s+arrival\s+delay)"
        ),
    ),
    (
        "punctuality_rate_pct",
        9.0,
        re.compile(
            r"(?:taxa\s+de\s+puntualitat|tasa\s+de\s+puntualidad|punctuality\s+rate|"
            r"\bpuntualitat\b|\bpuntualidad\b|\bpunctuality\b|on[- ]time\s+rate)"
        ),
    ),
)

_LINE_CODE_RE = re.compile(r"\b(R1[1-7]?|R2[NS]?|R3|R4|R7|R8|RG1|RL3|RT2)\b", re.IGNORECASE)


def detect_question_locale(
    question: str,
    explicit_locale: Locale | None = None,
    default_locale: Locale = Locale.CA,
) -> Locale:
    """Detect whether the question is written in Catalan, Spanish, or English."""
    if explicit_locale is not None:
        return explicit_locale

    raw_lower = question.lower()
    folded = fold_text(question)
    tokens = re.findall(r"[a-z']+", folded)

    scores: dict[Locale, float] = {Locale.CA: 0.0, Locale.ES: 0.0, Locale.EN: 0.0}
    if "¿" in raw_lower or "ñ" in raw_lower or "línea" in raw_lower or "qué" in raw_lower:
        scores[Locale.ES] += 3.0
    if "l·l" in raw_lower or "l'estació" in raw_lower or "d'incid" in raw_lower or "línia" in raw_lower:
        scores[Locale.CA] += 3.0

    for tok in tokens:
        if tok in _CA_MARKERS:
            scores[Locale.CA] += 1.0
        if tok in _ES_MARKERS:
            scores[Locale.ES] += 1.0
        if tok in _EN_MARKERS:
            scores[Locale.EN] += 1.0

    best_locale, best_score = max(scores.items(), key=lambda item: item[1])
    if best_score <= 0.0:
        return default_locale
    tied = [loc for loc, val in scores.items() if val == best_score]
    if len(tied) > 1 and default_locale in tied:
        return default_locale
    return best_locale


def check_input_guardrails(question: str) -> tuple[bool, str | None]:
    """Return `(blocked, reason)` if the user input contains prompt injection or destructive SQL."""
    stripped = question.strip()
    if not stripped:
        return True, "empty_question"
    for reason, pattern in _GUARDRAIL_DENY_PATTERNS:
        if pattern.search(stripped) or pattern.search(fold_text(stripped)):
            return True, reason
    return False, None


def _extract_candidate_dimensions(folded: str) -> list[str]:
    dims: list[str] = []
    if re.search(
        r"\b(?:quina\s+linia|quines\s+linies|que\s+lineas?|cual\s+es\s+la\s+linea|"
        r"which\s+(?:rodalies\s+|rail\s+)?lines?|per\s+linia|per\s+linies|"
        r"por\s+lineas?|by\s+line|across\s+lines)\b",
        folded,
    ):
        dims.append("line_id")
    if re.search(
        r"\b(?:quina\s+estacio|quines\s+estacions|que\s+estacion(?:es)?|cual\s+es\s+la\s+estacion|"
        r"which\s+stations?|per\s+estacio|per\s+estacions|por\s+estacion(?:es)?|"
        r"by\s+station|across\s+stations)\b",
        folded,
    ):
        dims.append("stop_name")
    if re.search(
        r"\b(?:quina\s+comarca|quines\s+comarques|que\s+comarcas?|cual\s+es\s+la\s+comarca|"
        r"which\s+comarcas?|per\s+comarca|per\s+comarques|por\s+comarcas?|"
        r"by\s+comarca|across\s+comarcas)\b",
        folded,
    ):
        dims.append("comarca")
    if re.search(
        r"\b(?:quin\s+municipi|quins\s+municipis|que\s+municipios?|cual\s+es\s+el\s+municipio|"
        r"which\s+municipalit(?:y|ies)|per\s+municipis?|por\s+municipios?|"
        r"by\s+municipality|across\s+municipalities)\b",
        folded,
    ):
        dims.append("municipality")
    if re.search(
        r"\b(?:quina\s+regio|quines\s+regions|que\s+region(?:es)?|which\s+regions?|"
        r"per\s+regio|por\s+region|per\s+ambit\s+territorial|por\s+ambito\s+territorial|"
        r"by\s+region|by\s+territorial\s+scope)\b",
        folded,
    ):
        dims.append("region_scope")
    if re.search(
        r"\b(?:quina\s+franja|que\s+franja|which\s+time\s+bands?|"
        r"per\s+franja|por\s+franja|by\s+time\s+band)\b",
        folded,
    ):
        dims.append("time_band")
    if re.search(
        r"\b(?:quin\s+tram\s+de\s+puntualitat|que\s+tramo\s+de\s+puntualidad|"
        r"per\s+tram\s+de\s+puntualitat|por\s+tramo\s+de\s+puntualidad|by\s+delay\s+bucket)\b",
        folded,
    ):
        dims.append("delay_bucket")
    if re.search(
        r"\b(?:quin\s+operador|que\s+operador|which\s+(?:provider|operator)|"
        r"per\s+operador|por\s+operador|por\s+proveedor|by\s+(?:provider|operator))\b",
        folded,
    ):
        dims.append("provider")
    if re.search(
        r"\b(?:quina\s+gravetat|quin\s+nivell\s+de\s+gravetat|que\s+gravedad|"
        r"que\s+nivel\s+de\s+gravedad|which\s+severity|per\s+gravetat|per\s+severitat|"
        r"por\s+gravedad|por\s+severidad|by\s+severity)\b",
        folded,
    ):
        dims.append("severity")
    if re.search(
        r"\b(?:quina\s+causa|quines\s+causes|que\s+causas?|which\s+causes?|"
        r"per\s+causa|por\s+causa|by\s+cause)\b",
        folded,
    ):
        dims.append("cause")
    return dims


def _extract_candidate_filters(question: str, folded: str, requested_dims: list[str]) -> dict[str, str]:
    filters: dict[str, str] = {}
    line_matches = [m.upper() for m in _LINE_CODE_RE.findall(question)]
    if len(line_matches) == 1 and "line_id" not in requested_dims:
        filters["line_id"] = line_matches[0]

    if "region_scope" not in requested_dims:
        if re.search(r"\b(?:girona|gerona)\b", folded):
            filters["region_scope"] = "girona"
        elif re.search(r"\btarragona\b", folded):
            filters["region_scope"] = "tarragona"
        elif re.search(r"\b(?:lleida|lerida)\b", folded):
            filters["region_scope"] = "lleida"
        elif re.search(r"\b(?:amb\s+barcelona|a\s+barcelona|en\s+barcelona|in\s+barcelona)\b", folded):
            filters["region_scope"] = "barcelona_amb"

    if "time_band" not in requested_dims:
        if re.search(
            r"\b(?:hora\s+punta\s+de\s+(?:la\s+)?tarda|hora\s+punta\s+de\s+(?:la\s+)?tarde|"
            r"evening\s+peak)\b",
            folded,
        ):
            filters["time_band"] = "EVENING_PEAK"
        elif re.search(r"\b(?:hora\s+vall|hora\s+valle|off[- ]peak)\b", folded):
            filters["time_band"] = "OFF_PEAK"
        elif re.search(r"\b(?:al\s+migdia|al\s+mediodia|at\s+midday)\b", folded):
            filters["time_band"] = "MIDDAY"

    if "provider" not in requested_dims and re.search(r"\btmb(?:\s+itransit)?\b", folded):
        filters["provider"] = "TMB_ITRANSIT"

    if "cause" not in requested_dims:
        if re.search(
            r"\b(?:avaria\s+d[' ]?infraestructura|averia\s+de\s+infraestructura|"
            r"infrastructure\s+(?:failure|fault|cause))\b",
            folded,
        ):
            filters["cause"] = "INFRASTRUCTURE"
        elif re.search(
            r"\b(?:material\s+mobil|material\s+rodante|rolling\s+stock)\b",
            folded,
        ):
            filters["cause"] = "ROLLING_STOCK"

    return filters


def _build_default_exploratory_sql(folded: str) -> str:
    if re.search(r"\b(?:pluja|lluvia|rain|precipit\w*|weather)\b", folded):
        return (
            "SELECT line_id, region_scope, max_precip_mm, max_wind_gust_kmh, "
            "weather_attributed_delay_minutes "
            "FROM fct_weather_delay_attribution "
            "ORDER BY weather_attributed_delay_minutes DESC LIMIT 10"
        )
    return (
        "SELECT alert_id, line_id, provider, severity, cause, "
        "detection_latency_minutes, description_text "
        "FROM fct_incident_detection_sla "
        "ORDER BY detection_latency_minutes DESC LIMIT 10"
    )


class DeterministicCatalogPlanner:
    """Rule- and catalog-grounded trilingual planner with 100% ca/es/en structural parity."""

    async def plan(
        self,
        question: str,
        locale: Locale,
        principal: SecurityPrincipal,
        catalog_metrics: tuple[MetricSpec, ...],
        *,
        sandbox_sql: str | None = None,
    ) -> QueryPlan:
        del principal  # CLS/RLS are enforced deterministically at execution nodes for full audit traces.

        if sandbox_sql and sandbox_sql.strip():
            return QueryPlan(
                route=QueryRoute.SANDBOX_EXPLORATORY,
                locale=locale,
                sandbox_sql=sandbox_sql.strip(),
                limit=25,
            )

        stripped = question.strip()
        if re.match(r"^(?:select|with)\b", stripped, flags=re.IGNORECASE):
            return QueryPlan(
                route=QueryRoute.SANDBOX_EXPLORATORY,
                locale=locale,
                sandbox_sql=stripped,
                limit=25,
            )

        folded = fold_text(stripped)

        for ood_pattern in _OUT_OF_DOMAIN_PATTERNS:
            if ood_pattern.search(folded):
                return QueryPlan(
                    route=QueryRoute.ABSTAIN,
                    locale=locale,
                    abstention_code="out_of_catalog_scope",
                    abstention_reason="Question references topics or PII outside the governed catalog.",
                )

        for sb_pattern in _SANDBOX_TRIGGER_PATTERNS:
            if sb_pattern.search(folded):
                return QueryPlan(
                    route=QueryRoute.SANDBOX_EXPLORATORY,
                    locale=locale,
                    sandbox_sql=_build_default_exploratory_sql(folded),
                    limit=15,
                )

        spec_by_name = {spec.name: spec for spec in catalog_metrics}
        scores: dict[str, float] = {spec.name: 0.0 for spec in catalog_metrics}

        for metric_name, weight, pattern in _METRIC_RULES:
            if metric_name in scores and pattern.search(folded):
                scores[metric_name] += weight

        q_tokens = {tok for tok in re.findall(r"[a-z0-9_]+", folded) if len(tok) >= 3}
        for spec in catalog_metrics:
            if spec.name in folded:
                scores[spec.name] += 20.0
            for syn in spec.synonyms:
                folded_syn = fold_text(syn)
                if folded_syn and folded_syn in folded:
                    scores[spec.name] += 8.0
            for title_str in (spec.title.ca, spec.title.es, spec.title.en):
                title_tokens = {
                    tok for tok in re.findall(r"[a-z0-9]+", fold_text(title_str)) if len(tok) >= 4
                }
                if title_tokens:
                    overlap = len(q_tokens & title_tokens) / len(title_tokens)
                    scores[spec.name] += overlap * 4.0

        if not scores:
            return QueryPlan(
                route=QueryRoute.ABSTAIN,
                locale=locale,
                abstention_code="out_of_catalog_scope",
                abstention_reason="Semantic catalog is empty.",
            )

        best_name, best_score = max(scores.items(), key=lambda item: item[1])
        if best_score < 3.5:
            return QueryPlan(
                route=QueryRoute.ABSTAIN,
                locale=locale,
                abstention_code="out_of_catalog_scope",
                abstention_reason="No governed metric matched with sufficient confidence.",
            )

        selected = spec_by_name[best_name]
        candidate_dims = _extract_candidate_dimensions(folded)
        valid_dims = tuple(d for d in candidate_dims if d in selected.allowed_dimensions)

        raw_filters = _extract_candidate_filters(stripped, folded, candidate_dims)
        allowed_filter_cols = set(selected.allowed_dimensions) | {"region_scope"}
        valid_filters: dict[str, str | list[str]] = {
            k: v for k, v in raw_filters.items() if k in allowed_filter_cols
        }

        granularity: str | None = None
        if "day" in selected.allowed_granularities and re.search(
            r"\b(?:per\s+dia|por\s+dia|diari\w*|daily|by\s+day|evolucio|evolucion|serie\s+temporal)\b",
            folded,
        ):
            granularity = "day"

        order_desc = True
        folded_without_thresholds = re.sub(r"\b(?:menys|menos|less)\s+de\s+\d+", "", folded)
        if (
            valid_dims
            and re.search(
                r"\b(?:menys|menor|minim\w*|pitjor|peor|lowest|minimum|worst|least)\b",
                folded_without_thresholds,
            )
            and (
                selected.name
                in (
                    "punctuality_rate_pct",
                    "adverse_weather_punctuality_pct",
                    "within_5min_detection_sla_pct",
                )
                or not re.search(r"\b(?:pitjor|peor|worst)\b", folded_without_thresholds)
            )
        ):
            order_desc = False

        return QueryPlan(
            route=QueryRoute.GOVERNED_METRIC,
            locale=locale,
            metrics=(selected.name,),
            dimensions=valid_dims,
            granularity=granularity,
            filters=valid_filters or None,
            order_by=selected.name,
            order_desc=order_desc,
            limit=10,
        )
