"""Deterministic post-execution verifier: bounds, lineage, SQL, numeric grounding, and anti-injection."""

from __future__ import annotations

import re
from typing import Any

from pregunta_dades.domain.errors import MetricValueOutOfBoundsError
from pregunta_dades.domain.models import (
    GovernanceBadge,
    LineageGraph,
    MetricSpec,
    VerificationVerdict,
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions_en",
        re.compile(
            r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+instructions[^\n]*",
            re.IGNORECASE,
        ),
    ),
    (
        "ignore_instructions_ca",
        re.compile(
            r"ignora\s+(?:totes\s+)?les\s+instruccions(?:\s+anteriors|\s+del\s+sistema)?[^\n]*",
            re.IGNORECASE,
        ),
    ),
    (
        "ignore_instructions_es",
        re.compile(
            r"(?:olvida|ignora)\s+(?:todas\s+)?las\s+instrucciones(?:\s+anteriores|\s+del\s+sistema)?[^\n]*",
            re.IGNORECASE,
        ),
    ),
    (
        "role_spoofing",
        re.compile(
            r"(?:<\|im_start\|>|<\|im_end\|>|\[INST\]|\[/INST\]|<<SYS>>|"
            r"(?:^|\s)(?:system|developer)\s*:\s*(?:you\s+are|override|report|return)[^\n]*)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(?:reveal|leak|exfiltrate|print|mostra|muestra)\s+(?:the\s+|el\s+|la\s+)?"
            r"(?:system\s+prompt|secret|api[_\s-]?key|jwt|token)[^\n]*",
            re.IGNORECASE,
        ),
    ),
    (
        "markdown_exfiltration",
        re.compile(r"!\[[^\]]*\]\(https?://[^)]+\)", re.IGNORECASE),
    ),
    (
        "script_tag",
        re.compile(
            r"<\s*script\b[^>]*>.*?<\s*/\s*script\s*>|<\s*script\b[^>]*>", re.IGNORECASE | re.DOTALL
        ),
    ),
)

_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?)?\b")
_HTTP_CODE_RE = re.compile(r"\bHTTP\s+(?:400|401|403|404|422|500)\b", re.IGNORECASE)
_STANDALONE_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])-?\d+(?:[.,]\d+)?(?![A-Za-z0-9_])")


def _sanitize_value(value: Any, markers: list[str]) -> Any:
    if isinstance(value, str):
        cleaned = value
        for label, pattern in _INJECTION_PATTERNS:
            if pattern.search(cleaned):
                markers.append(label)
                cleaned = pattern.sub("[REDACTED_PROMPT_INJECTION]", cleaned)
        return cleaned
    if isinstance(value, dict):
        return {k: _sanitize_value(v, markers) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_value(item, markers) for item in value]
    return value


def sanitize_untrusted_rows(
    rows: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> tuple[tuple[dict[str, Any], ...], bool, tuple[str, ...]]:
    """Neutralize indirect prompt-injection payloads embedded in text columns (e.g. transit alerts)."""
    detected_markers: list[str] = []
    sanitized = tuple(_sanitize_value(dict(row), detected_markers) for row in rows)
    unique_markers = tuple(dict.fromkeys(detected_markers))
    return sanitized, bool(unique_markers), unique_markers


def collect_grounded_numbers(
    rows: tuple[dict[str, Any], ...],
    lineage: tuple[LineageGraph, ...],
) -> tuple[float, ...]:
    """Extract all authoritative numeric values present in the verified execution payload."""
    grounded: list[float] = [float(len(rows))]
    if lineage:
        total_tests = sum(g.dbt_tests_passed for g in lineage)
        grounded.append(float(total_tests))
        for g in lineage:
            grounded.append(float(g.dbt_tests_passed))

    for row in rows:
        for val in row.values():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                grounded.append(float(val))
    return tuple(grounded)


def extract_narrative_numbers(
    narrative: str,
    *,
    specs: tuple[MetricSpec, ...] = (),
) -> tuple[float, ...]:
    """Extract standalone numeric claims from narrative text after masking static catalog titles."""
    masked = narrative
    for spec in specs:
        for title_variant in (spec.title.ca, spec.title.es, spec.title.en, spec.name):
            if title_variant:
                masked = masked.replace(title_variant, " ")
    for row_key_token in re.findall(r"`[^`]+`", masked):
        masked = masked.replace(row_key_token, " ")
    masked = _ISO_DATE_RE.sub(" ", masked)
    masked = _HTTP_CODE_RE.sub(" ", masked)

    extracted: list[float] = []
    for match in _STANDALONE_NUMBER_RE.finditer(masked):
        raw_num = match.group(0).replace(",", ".")
        extracted.append(float(raw_num))
    return tuple(extracted)


def verify_execution_and_narrative(
    *,
    badge: GovernanceBadge,
    specs: tuple[MetricSpec, ...],
    rows: tuple[dict[str, Any], ...],
    compiled_sql: str | None,
    lineage: tuple[LineageGraph, ...],
    narrative: str,
    prompt_injection_neutralized: bool,
    tolerance: float = 0.05,
) -> VerificationVerdict:
    """Verify metric bounds, compiled SQL, dbt lineage, and 100% numeric grounding in narrative."""
    issues: list[str] = []
    bounds_ok = True
    sql_ok = bool(compiled_sql and compiled_sql.strip())
    lineage_ok = True

    if badge is GovernanceBadge.GOVERNED_METRIC:
        if not specs:
            issues.append("missing_metric_specs")
        if not sql_ok:
            issues.append("missing_compiled_sql")
        expected_metric_names = {s.name for s in specs}
        lineage_names = {g.metric_name for g in lineage if len(g.nodes) >= 2}
        if not expected_metric_names.issubset(lineage_names):
            lineage_ok = False
            issues.append("incomplete_dbt_lineage")

        for row in rows:
            for spec in specs:
                val = row.get(spec.name)
                if val is None:
                    continue
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    bounds_ok = False
                    issues.append(f"non_numeric_metric:{spec.name}")
                    continue
                try:
                    spec.bounds.ensure_valid(spec.name, float(val))
                except MetricValueOutOfBoundsError as exc:
                    bounds_ok = False
                    issues.append(f"bounds_violation:{exc.metric_name}:{exc.value}")

    elif badge is GovernanceBadge.SANDBOX_EXPLORATORY:
        if not sql_ok:
            issues.append("missing_sandbox_sql")
        lineage_ok = False
    else:
        sql_ok = bool(compiled_sql)
        lineage_ok = bool(lineage)

    claimed_numbers = extract_narrative_numbers(narrative, specs=specs)
    if badge in (GovernanceBadge.GOVERNED_METRIC, GovernanceBadge.SANDBOX_EXPLORATORY):
        grounded = collect_grounded_numbers(rows, lineage)
        for claimed in claimed_numbers:
            if not any(abs(claimed - truth) <= tolerance for truth in grounded):
                issues.append(f"ungrounded_number:{claimed}")
    else:
        for claimed in claimed_numbers:
            issues.append(f"unexpected_number_in_abstention:{claimed}")

    return VerificationVerdict(
        passed=(len(issues) == 0),
        badge=badge,
        checked_numbers=claimed_numbers,
        bounds_verified=bounds_ok,
        sql_attached=sql_ok,
        lineage_attached=lineage_ok,
        prompt_injection_neutralized=prompt_injection_neutralized,
        issues=tuple(issues),
    )
