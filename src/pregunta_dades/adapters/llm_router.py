"""Unified async LLM router: deterministic stub, InferaGate, Gemini 3.8, ALIA-40B FC & Salamandra-7B."""

from __future__ import annotations

import dataclasses
import json
import re
import time
from collections.abc import Mapping
from typing import Any, Literal

import httpx

from pregunta_dades.application.ports import NoOpTelemetry, PlannerPort, TelemetryPort
from pregunta_dades.domain.models import (
    GovernanceBadge,
    LineageGraph,
    LlmUsage,
    Locale,
    MetricSpec,
    NarrativeSynthesisResult,
    QueryPlan,
    QueryRoute,
    SecurityPrincipal,
)

LlmProviderName = Literal["deterministic-stub", "inferagate", "gemini", "alia-40b", "ollama"]

DEFAULT_PROVIDER_MODELS: dict[str, str] = {
    "deterministic-stub": "deterministic-catalog-v1",
    "inferagate": "fast",
    "gemini": "gemini-3.8-flash",
    "alia-40b": "BSC-LT/ALIA-40b-fc-2606",
    "ollama": "salamandra-7b-instruct:q4_k_m",
}

DEFAULT_PROVIDER_URLS: dict[str, str] = {
    "deterministic-stub": "",
    "inferagate": "http://127.0.0.1:8000/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "alia-40b": "http://127.0.0.1:8088/v1",
    "ollama": "http://127.0.0.1:11434/v1",
}

# EUR per 1,000,000 tokens (input, output) aligned with InferaGate prices.yaml conventions
MODEL_PRICES_EUR_PER_MILLION: dict[str, tuple[float, float]] = {
    "deterministic-catalog-v1": (0.0, 0.0),
    "local-only": (0.0, 0.0),
    "salamandra-7b-instruct:q4_k_m": (0.0, 0.0),
    "gemini-3.8-flash": (0.14, 0.56),
    "fast": (0.14, 0.56),
    "gemini-3.5-flash-lite": (0.07, 0.28),
    "cheap": (0.07, 0.28),
    "gemini-4-argon": (1.15, 4.60),
    "quality": (1.15, 4.60),
    "BSC-LT/ALIA-40b-fc-2606": (0.45, 0.90),
}
_DEFAULT_CLOUD_PRICE_EUR: tuple[float, float] = (0.20, 0.60)

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["route"],
    "properties": {
        "route": {
            "type": "string",
            "enum": ["GOVERNED_METRIC", "SANDBOX_EXPLORATORY", "ABSTAIN"],
        },
        "metrics": {"type": "array", "items": {"type": "string"}},
        "dimensions": {"type": "array", "items": {"type": "string"}},
        "granularity": {"type": ["string", "null"]},
        "filters": {"type": ["object", "null"]},
        "order_by": {"type": ["string", "null"]},
        "order_desc": {"type": "boolean"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        "sandbox_sql": {"type": ["string", "null"]},
        "abstention_code": {"type": ["string", "null"]},
        "abstention_reason": {"type": ["string", "null"]},
    },
}

_ALIA_PLAN_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "plan_governed_query",
        "description": (
            "Select a governed Semantic Layer KPI query, an AST-validated exploratory SQL query, "
            "or abstain when out of catalog scope."
        ),
        "parameters": _PLAN_JSON_SCHEMA,
    },
}


def resolve_provider_model(provider: LlmProviderName, configured_model: str = "") -> str:
    """Resolve and validate the target LLM model identifier for the chosen provider."""
    trimmed = configured_model.strip()
    resolved = trimmed if trimmed else DEFAULT_PROVIDER_MODELS[provider]
    lowered = resolved.lower()
    if lowered.startswith(("gemini-1.", "gemini-2.")):
        raise ValueError(
            "Deprecated legacy Gemini 1.x/2.x model identifiers are not permitted; "
            "use 'gemini-3.8-flash', 'gemini-3.5-flash-lite', or 'gemini-4-argon'."
        )
    return resolved


def resolve_provider_base_url(provider: LlmProviderName, configured_url: str = "") -> str:
    """Resolve provider base URL, avoiding accidental local-Ollama URL reuse for cloud Gemini."""
    trimmed = configured_url.strip().rstrip("/")
    if not trimmed:
        return DEFAULT_PROVIDER_URLS[provider]
    if provider == "gemini" and trimmed == "http://127.0.0.1:11434/v1":
        return DEFAULT_PROVIDER_URLS["gemini"]
    if provider == "inferagate" and trimmed == "http://127.0.0.1:11434/v1":
        return DEFAULT_PROVIDER_URLS["inferagate"]
    return trimmed


def estimate_llm_cost_eur(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_status: str = "bypass",
) -> float:
    """Compute FinOps EUR cost from token counts, respecting local models and InferaGate cache hits."""
    if provider in {"deterministic-stub", "ollama"}:
        return 0.0
    if cache_status in {"hit-exact", "hit-semantic"}:
        return 0.0
    in_rate, out_rate = MODEL_PRICES_EUR_PER_MILLION.get(model, _DEFAULT_CLOUD_PRICE_EUR)
    total = (max(input_tokens, 0) * in_rate + max(output_tokens, 0) * out_rate) / 1_000_000.0
    return round(total, 8)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    stripped = raw_text.strip()
    fenced = _FENCED_JSON_RE.search(stripped)
    candidate = fenced.group(1).strip() if fenced else stripped
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("LLM plan payload is not a JSON object.")
    return parsed


def _build_planner_system_prompt(catalog_metrics: tuple[MetricSpec, ...], locale: Locale) -> str:
    catalog_summary = [
        {
            "name": m.name,
            "domain": m.domain,
            "title": m.title.for_locale(locale),
            "unit": m.unit,
            "dims": list(m.allowed_dimensions),
            "granularities": list(m.allowed_granularities),
        }
        for m in catalog_metrics
    ]
    return (
        "You are the governed Semantic Layer planner for 'Pregunta-li a les dades'. "
        "Map the user's question in Catalan (ca), Spanish (es), or English (en) to a strict JSON "
        "QueryPlan object with keys: route ('GOVERNED_METRIC' | 'SANDBOX_EXPLORATORY' | 'ABSTAIN'), "
        "metrics, dimensions, granularity, filters, order_by, order_desc, limit, sandbox_sql, "
        "abstention_code, abstention_reason. Never invent metric names outside this catalog:\n"
        f"{json.dumps(catalog_summary, ensure_ascii=False)}"
    )


def _validate_llm_plan_dict(
    raw_plan: Mapping[str, Any],
    *,
    locale: Locale,
    catalog_metrics: tuple[MetricSpec, ...],
    usage: LlmUsage,
) -> QueryPlan:
    route_raw = str(raw_plan.get("route") or "").strip().upper()
    spec_map = {m.name: m for m in catalog_metrics}

    if route_raw == QueryRoute.ABSTAIN.value:
        code = str(raw_plan.get("abstention_code") or "out_of_catalog_scope").strip()
        reason_raw = raw_plan.get("abstention_reason")
        reason = str(reason_raw).strip() if reason_raw else "Abstained by governed LLM planner."
        return QueryPlan(
            route=QueryRoute.ABSTAIN,
            locale=locale,
            abstention_code=code,
            abstention_reason=reason,
            llm_usage=usage,
        )

    if route_raw == QueryRoute.SANDBOX_EXPLORATORY.value:
        sql = str(raw_plan.get("sandbox_sql") or "").strip()
        if not sql:
            raise ValueError("SANDBOX_EXPLORATORY route requires non-empty sandbox_sql.")
        raw_limit = int(raw_plan.get("limit") or 15)
        return QueryPlan(
            route=QueryRoute.SANDBOX_EXPLORATORY,
            locale=locale,
            sandbox_sql=sql,
            limit=max(1, min(raw_limit, 50)),
            llm_usage=usage,
        )

    if route_raw != QueryRoute.GOVERNED_METRIC.value:
        raise ValueError(f"Unsupported LLM route: {route_raw!r}")

    raw_metrics = raw_plan.get("metrics")
    if not isinstance(raw_metrics, list) or not raw_metrics:
        raise ValueError("GOVERNED_METRIC requires non-empty 'metrics' list.")
    metrics = tuple(str(m).strip() for m in raw_metrics if str(m).strip())
    if not metrics or any(m not in spec_map for m in metrics):
        raise ValueError(f"LLM selected unknown catalog metrics: {metrics!r}")

    primary_spec = spec_map[metrics[0]]
    allowed_dims = set(primary_spec.allowed_dimensions)
    for m_name in metrics[1:]:
        allowed_dims &= set(spec_map[m_name].allowed_dimensions)

    raw_dims = raw_plan.get("dimensions") or []
    dims = tuple(str(d) for d in raw_dims if str(d) in allowed_dims) if isinstance(raw_dims, list) else ()

    raw_gran = raw_plan.get("granularity")
    granularity = (
        str(raw_gran)
        if isinstance(raw_gran, str) and raw_gran in primary_spec.allowed_granularities
        else None
    )

    allowed_filter_keys = allowed_dims | {"region_scope"}
    clean_filters: dict[str, str | list[str]] = {}
    raw_filters = raw_plan.get("filters")
    if isinstance(raw_filters, Mapping):
        for fk, fv in raw_filters.items():
            key_s = str(fk)
            if key_s not in allowed_filter_keys:
                continue
            if isinstance(fv, str) and fv.strip():
                clean_filters[key_s] = fv.strip()
            elif isinstance(fv, list):
                vals = [str(x).strip() for x in fv if str(x).strip()]
                if vals:
                    clean_filters[key_s] = vals

    raw_order = raw_plan.get("order_by")
    valid_order_targets = set(metrics) | set(dims)
    order_by = (
        str(raw_order) if isinstance(raw_order, str) and raw_order in valid_order_targets else metrics[0]
    )
    order_desc = bool(raw_plan.get("order_desc", True))
    raw_limit = int(raw_plan.get("limit") or 10)

    return QueryPlan(
        route=QueryRoute.GOVERNED_METRIC,
        locale=locale,
        metrics=metrics,
        dimensions=dims,
        granularity=granularity,
        filters=clean_filters or None,
        order_by=order_by,
        order_desc=order_desc,
        limit=max(1, min(raw_limit, 100)),
        llm_usage=usage,
    )


class UnifiedLlmRouter:
    """Hexagonal adapter implementing `PlannerPort` and `NarrativeSynthesizerPort` across 5 LLM backends."""

    def __init__(
        self,
        fallback_planner: PlannerPort,
        *,
        provider: LlmProviderName = "deterministic-stub",
        model: str = "",
        base_url: str = "",
        api_key: str = "",
        timeout_seconds: float = 8.0,
        reformulate_narrative: bool | None = None,
        telemetry: TelemetryPort | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._fallback = fallback_planner
        self._provider: LlmProviderName = provider
        self._model = resolve_provider_model(provider, model)
        self._base_url = resolve_provider_base_url(provider, base_url)
        self._api_key = api_key.strip()
        self._timeout = timeout_seconds
        self._reformulate = (
            reformulate_narrative if reformulate_narrative is not None else (provider == "ollama")
        )
        self._telemetry: TelemetryPort = telemetry if telemetry is not None else NoOpTelemetry()
        self._client = http_client

    @property
    def provider(self) -> LlmProviderName:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    @property
    def enabled(self) -> bool:
        """Whether bilingual LLM prose reformulation is active (`NarrativeSynthesizerPort`)."""
        return self._reformulate and self._provider != "deterministic-stub"

    async def _post_json(
        self, url: str, *, headers: dict[str, str], payload: dict[str, Any]
    ) -> httpx.Response:
        tp = self._telemetry.current_traceparent()
        merged_headers = {"Content-Type": "application/json", **headers}
        if tp:
            merged_headers["traceparent"] = tp
        if self._client is not None:
            return await self._client.post(url, headers=merged_headers, json=payload)
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            return await client.post(url, headers=merged_headers, json=payload)

    async def _invoke_provider(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        structured_plan: bool,
    ) -> tuple[str, LlmUsage]:
        if self._provider == "gemini":
            url = f"{self._base_url}/interactions"
            headers: dict[str, str] = {}
            if self._api_key:
                headers["x-goog-api-key"] = self._api_key
            payload: dict[str, Any] = {
                "model": self._model,
                "system_instruction": system_prompt,
                "input": user_prompt,
                "generation_config": {
                    "temperature": 0.0,
                    "max_output_tokens": 384,
                },
            }
            if structured_plan:
                payload["response_format"] = _PLAN_JSON_SCHEMA

            resp = await self._post_json(url, headers=headers, payload=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini API returned HTTP {resp.status_code}")
            body: dict[str, Any] = resp.json()
            outputs = body.get("outputs") or []
            text_out = ""
            if isinstance(outputs, list):
                for item in outputs:
                    if isinstance(item, Mapping) and item.get("type") == "text":
                        text_out = str(item.get("text") or "")
                        break
            usage_raw = body.get("usage") or {}
            in_tok = int(usage_raw.get("total_input_tokens") or 0)
            out_tok = int(usage_raw.get("total_output_tokens") or 0)
            resp_model = str(body.get("model") or self._model)
            cost = estimate_llm_cost_eur(
                provider=self._provider,
                model=resp_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
            )
            return (
                text_out,
                LlmUsage(
                    provider=self._provider,
                    model=resp_model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    estimated_cost_eur=cost,
                    cache_status="bypass",
                    fallback_used=False,
                ),
            )

        # OpenAI-compatible endpoints: InferaGate, ALIA-40b-fc-2606, and Ollama (Salamandra-7B)
        url = f"{self._base_url}/chat/completions"
        headers = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 384,
        }
        if structured_plan:
            if self._provider == "alia-40b":
                payload["tools"] = [_ALIA_PLAN_TOOL]
                payload["tool_choice"] = {
                    "type": "function",
                    "function": {"name": "plan_governed_query"},
                }
            else:
                payload["response_format"] = {"type": "json_object"}

        resp = await self._post_json(url, headers=headers, payload=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"{self._provider} endpoint returned HTTP {resp.status_code}")

        body = resp.json()
        choices = body.get("choices") or []
        if not isinstance(choices, list) or not choices:
            raise ValueError("OpenAI-compatible response contained empty 'choices'.")
        message = choices[0].get("message") or {}
        tool_calls = message.get("tool_calls") or []
        if structured_plan and isinstance(tool_calls, list) and tool_calls:
            fn_obj = tool_calls[0].get("function") or {}
            text_out = str(fn_obj.get("arguments") or "")
        else:
            text_out = str(message.get("content") or "")

        usage_raw = body.get("usage") or {}
        in_tok = int(usage_raw.get("prompt_tokens") or 0)
        out_tok = int(usage_raw.get("completion_tokens") or 0)
        ig_backend = resp.headers.get("x-inferagate-backend", "").strip()
        ig_cache = resp.headers.get("x-inferagate-cache", "bypass").strip().lower() or "bypass"
        resp_model = ig_backend or str(body.get("model") or self._model)
        cost = estimate_llm_cost_eur(
            provider=self._provider,
            model=resp_model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_status=ig_cache,
        )
        return (
            text_out,
            LlmUsage(
                provider=self._provider,
                model=resp_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_eur=cost,
                cache_status=ig_cache,
                fallback_used=False,
            ),
        )

    async def plan(
        self,
        question: str,
        locale: Locale,
        principal: SecurityPrincipal,
        catalog_metrics: tuple[MetricSpec, ...],
        *,
        sandbox_sql: str | None = None,
    ) -> QueryPlan:
        started = time.perf_counter()
        stripped = question.strip()
        is_direct_sql = bool(sandbox_sql and sandbox_sql.strip()) or bool(
            re.match(r"^(?:select|with)\b", stripped, flags=re.IGNORECASE)
        )

        with self._telemetry.start_span(
            "gen_ai.plan",
            kind="client" if (self._provider != "deterministic-stub" and not is_direct_sql) else "internal",
            attributes={
                "gen_ai.system": self._provider,
                "gen_ai.operation.name": "plan",
                "gen_ai.request.model": self._model,
                "semantic.locale": locale.value,
            },
        ) as span:
            if self._provider == "deterministic-stub" or is_direct_sql:
                det_plan = await self._fallback.plan(
                    question, locale, principal, catalog_metrics, sandbox_sql=sandbox_sql
                )
                usage = LlmUsage(
                    provider="deterministic-stub",
                    model="deterministic-catalog-v1",
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_eur=0.0,
                )
                span.set_attribute("gen_ai.response.model", usage.model)
                span.set_attribute("gen_ai.usage.input_tokens", 0)
                span.set_attribute("gen_ai.usage.output_tokens", 0)
                span.set_attribute("gen_ai.cost.estimated_eur", 0.0)
                if det_plan.metrics:
                    span.set_attribute("semantic.metric.names", det_plan.metrics)
                self._telemetry.record_llm_call(
                    usage,
                    operation="plan",
                    status="ok",
                    duration_seconds=time.perf_counter() - started,
                )
                return dataclasses.replace(det_plan, llm_usage=usage)

            sys_prompt = _build_planner_system_prompt(catalog_metrics, locale)
            try:
                raw_text, usage = await self._invoke_provider(
                    system_prompt=sys_prompt,
                    user_prompt=f"Locale={locale.value}\nQuestion: {stripped}",
                    structured_plan=True,
                )
                parsed_json = _extract_json_object(raw_text)
                validated_plan = _validate_llm_plan_dict(
                    parsed_json,
                    locale=locale,
                    catalog_metrics=catalog_metrics,
                    usage=usage,
                )
            except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                fb_plan = await self._fallback.plan(
                    question, locale, principal, catalog_metrics, sandbox_sql=sandbox_sql
                )
                fb_usage = LlmUsage(
                    provider=self._provider,
                    model=self._model,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_eur=0.0,
                    fallback_used=True,
                )
                span.set_attribute("gen_ai.response.model", self._model)
                span.set_attribute("gen_ai.usage.input_tokens", 0)
                span.set_attribute("gen_ai.usage.output_tokens", 0)
                span.set_attribute("gen_ai.cost.estimated_eur", 0.0)
                span.set_attribute("gen_ai.fallback.used", True)
                span.set_attribute("gen_ai.fallback.reason", exc.__class__.__name__)
                if fb_plan.metrics:
                    span.set_attribute("semantic.metric.names", fb_plan.metrics)
                self._telemetry.record_llm_call(
                    fb_usage,
                    operation="plan",
                    status="fallback",
                    duration_seconds=time.perf_counter() - started,
                )
                return dataclasses.replace(fb_plan, llm_usage=fb_usage)

            span.set_attribute("gen_ai.response.model", usage.model)
            span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
            span.set_attribute("gen_ai.cost.estimated_eur", usage.estimated_cost_eur)
            span.set_attribute("inferagate.cache_status", usage.cache_status)
            if validated_plan.metrics:
                span.set_attribute("semantic.metric.names", validated_plan.metrics)
            self._telemetry.record_llm_call(
                usage,
                operation="plan",
                status="ok",
                duration_seconds=time.perf_counter() - started,
            )
            return validated_plan

    async def reformulate(
        self,
        *,
        question: str,
        locale: Locale,
        badge: GovernanceBadge,
        specs: tuple[MetricSpec, ...],
        rows: tuple[dict[str, Any], ...],
        lineage: tuple[LineageGraph, ...],
        canonical_narrative: str,
    ) -> NarrativeSynthesisResult:
        """Bilingual (ca/es/en) grounded prose reformulation (e.g. Salamandra-7B on Ollama)."""
        del question  # Privacy-by-default: reformulator only sees verified structured result rows.
        if not self.enabled:
            return NarrativeSynthesisResult(
                text=canonical_narrative,
                usage=LlmUsage(provider=self._provider, model=self._model),
            )

        started = time.perf_counter()
        lang_names = {Locale.CA: "Catalan", Locale.ES: "Spanish", Locale.EN: "English"}
        sys_prompt = (
            f"You are a bilingual data journalism assistant writing in {lang_names[locale]}. "
            "Rewrite the analytical summary concisely (1-2 sentences) using ONLY the exact numbers "
            "present in the JSON rows below. Do NOT round, invent, or add any extra numbers, years, "
            "or percentages."
        )
        context_payload = {
            "badge": badge.value,
            "locale": locale.value,
            "metrics": [
                {"name": s.name, "title": s.title.for_locale(locale), "unit": s.unit} for s in specs
            ],
            "top_rows": list(rows[:3]),
            "dbt_tests_passed": lineage[0].dbt_tests_passed if lineage else 0,
            "canonical_summary": canonical_narrative,
        }

        with self._telemetry.start_span(
            "gen_ai.synthesize",
            kind="client",
            attributes={
                "gen_ai.system": self._provider,
                "gen_ai.operation.name": "synthesize",
                "gen_ai.request.model": self._model,
                "semantic.locale": locale.value,
                "semantic.governance.badge": badge.value,
            },
        ) as span:
            try:
                draft_text, usage = await self._invoke_provider(
                    system_prompt=sys_prompt,
                    user_prompt=json.dumps(context_payload, ensure_ascii=False),
                    structured_plan=False,
                )
                cleaned = draft_text.strip()
                if not cleaned:
                    raise ValueError("Empty narrative returned by LLM reformulator.")
            except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                fb_usage = LlmUsage(
                    provider=self._provider,
                    model=self._model,
                    fallback_used=True,
                )
                span.set_attribute("gen_ai.response.model", self._model)
                span.set_attribute("gen_ai.usage.input_tokens", 0)
                span.set_attribute("gen_ai.usage.output_tokens", 0)
                span.set_attribute("gen_ai.cost.estimated_eur", 0.0)
                span.set_attribute("gen_ai.fallback.used", True)
                span.set_attribute("gen_ai.fallback.reason", exc.__class__.__name__)
                self._telemetry.record_llm_call(
                    fb_usage,
                    operation="synthesize",
                    status="fallback",
                    duration_seconds=time.perf_counter() - started,
                )
                return NarrativeSynthesisResult(text=canonical_narrative, usage=fb_usage)

            span.set_attribute("gen_ai.response.model", usage.model)
            span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
            span.set_attribute("gen_ai.cost.estimated_eur", usage.estimated_cost_eur)
            self._telemetry.record_llm_call(
                usage,
                operation="synthesize",
                status="ok",
                duration_seconds=time.perf_counter() - started,
            )
            return NarrativeSynthesisResult(text=cleaned, usage=usage)
