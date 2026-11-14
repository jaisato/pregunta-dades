"""OpenTelemetry GenAI tracing, OTLP/HTTP exporter, PII scrubber, and Prometheus LLMOps metrics."""

from __future__ import annotations

import logging
import re
import threading
from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any
from urllib.parse import unquote

import httpx
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CollectorRegistry, Counter, Histogram

from pregunta_dades import __version__
from pregunta_dades.application.ports import SpanAttributeValue, SpanHandle
from pregunta_dades.domain.models import LlmUsage

logger = logging.getLogger(__name__)

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "authorization",
    "api_key",
    "apikey",
    "api-key",
    "x-goog-api-key",
    "secret",
    "password",
    "passwd",
    "token",
    "cookie",
    "set-cookie",
    "private_key",
)

_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b")
_API_KEY_RE = re.compile(r"\b(?:ig-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,})\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IBAN_ES_RE = re.compile(r"\bES\d{2}(?:[\s-]?\d{4}){5}\b", re.IGNORECASE)
_DNI_NIE_RE = re.compile(r"\b(?:\d{8}[A-HJ-NP-TV-Z]|[XYZ]\d{7}[A-HJ-NP-TV-Z])\b", re.IGNORECASE)
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_ES_PHONE_RE = re.compile(r"(?:\+34[\s-]?)?\b[6789]\d{2}[\s-]?\d{3}[\s-]?\d{3}\b")

_SPAN_KIND_MAP: dict[str, SpanKind] = {
    "internal": SpanKind.INTERNAL,
    "server": SpanKind.SERVER,
    "client": SpanKind.CLIENT,
    "producer": SpanKind.PRODUCER,
    "consumer": SpanKind.CONSUMER,
}


def is_sensitive_attribute_key(key: str) -> bool:
    """Return True if an attribute key denotes credentials, tokens, or session cookies."""
    lowered = key.strip().lower()
    if lowered in {"gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"}:
        return False
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def _scrub_card_match(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = [ch for ch in raw if ch.isdigit()]
    if 13 <= len(digits) <= 19:
        return "[REDACTED_CARD]"
    return raw


def sanitize_telemetry_text(text: str) -> str:
    """Scrub credentials, JWTs, API keys, and Spanish/EU PII from any telemetry string."""
    if not text:
        return text
    scrubbed = _BEARER_RE.sub("Bearer [REDACTED_TOKEN]", text)
    scrubbed = _JWT_RE.sub("[REDACTED_JWT]", scrubbed)
    scrubbed = _API_KEY_RE.sub("[REDACTED_API_KEY]", scrubbed)
    scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
    scrubbed = _IBAN_ES_RE.sub("[REDACTED_IBAN]", scrubbed)
    scrubbed = _DNI_NIE_RE.sub("[REDACTED_DNI_NIE]", scrubbed)
    scrubbed = _CARD_CANDIDATE_RE.sub(_scrub_card_match, scrubbed)
    scrubbed = _ES_PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
    return scrubbed


def sanitize_telemetry_value(
    key: str, value: SpanAttributeValue
) -> str | int | float | bool | tuple[str, ...]:
    """Sanitize an attribute value by both key sensitivity and value PII patterns."""
    if is_sensitive_attribute_key(key):
        return "[REDACTED_SECRET]"
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value
    if isinstance(value, str):
        return sanitize_telemetry_text(value)
    return tuple(sanitize_telemetry_text(str(item)) for item in value)


def parse_otlp_headers(raw_headers: str) -> dict[str, str]:
    """Parse W3C/OTel `key1=val1,key2=val2` header string with percent-decoding."""
    parsed: dict[str, str] = {}
    if not raw_headers.strip():
        return parsed
    for entry in raw_headers.split(","):
        part = entry.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        clean_k = k.strip()
        clean_v = unquote(v.strip())
        if clean_k:
            parsed[clean_k] = clean_v
    return parsed


def resolve_otlp_traces_url(endpoint: str) -> str:
    """Normalize an OTLP base URL or full `/v1/traces` URL."""
    trimmed = endpoint.strip().rstrip("/")
    if trimmed.endswith("/v1/traces"):
        return trimmed
    return f"{trimmed}/v1/traces"


def _otlp_any_value(val: Any) -> dict[str, Any]:
    if isinstance(val, bool):
        return {"boolValue": val}
    if isinstance(val, int):
        return {"intValue": str(val)}
    if isinstance(val, float):
        return {"doubleValue": val}
    if isinstance(val, str):
        return {"stringValue": val}
    if isinstance(val, Sequence):
        return {"arrayValue": {"values": [_otlp_any_value(item) for item in val]}}
    return {"stringValue": str(val)}


def _otlp_attributes(attrs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not attrs:
        return []
    encoded: list[dict[str, Any]] = []
    for raw_key, raw_val in attrs.items():
        key = str(raw_key)
        safe_val: Any
        if is_sensitive_attribute_key(key):
            safe_val = "[REDACTED_SECRET]"
        elif isinstance(raw_val, str):
            safe_val = sanitize_telemetry_text(raw_val)
        elif isinstance(raw_val, Sequence) and not isinstance(raw_val, bytes | bytearray):
            safe_val = [sanitize_telemetry_text(x) if isinstance(x, str) else x for x in raw_val]
        else:
            safe_val = raw_val
        encoded.append({"key": key, "value": _otlp_any_value(safe_val)})
    return encoded


class BoundedMemorySpanExporter(SpanExporter):
    """Thread-safe bounded ring buffer of finished spans for deterministic verification."""

    def __init__(self, maxlen: int = 512) -> None:
        self._spans: deque[ReadableSpan] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        with self._lock:
            self._spans.extend(spans)
        return SpanExportResult.SUCCESS

    def get_finished_spans(self) -> tuple[ReadableSpan, ...]:
        with self._lock:
            return tuple(self._spans)

    def clear(self) -> None:
        with self._lock:
            self._spans.clear()

    def shutdown(self) -> None:
        return None


class OtlpHttpJsonSpanExporter(SpanExporter):
    """Lightweight OTLP/HTTP JSON span exporter for Jaeger, OTel Collector, and Observatory."""

    def __init__(
        self,
        endpoint: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float = 2.5,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._traces_url = resolve_otlp_traces_url(endpoint)
        self._headers = {"Content-Type": "application/json", **(dict(headers) if headers else {})}
        self._timeout = timeout_seconds
        self._client = http_client

    @property
    def traces_url(self) -> str:
        return self._traces_url

    def serialize_batch(self, spans: Sequence[ReadableSpan]) -> dict[str, Any]:
        """Serialize `ReadableSpan` batch into OTLP `ExportTraceServiceRequest` JSON with PII scrubbing."""
        if not spans:
            return {"resourceSpans": []}

        resource_attrs = _otlp_attributes(dict(spans[0].resource.attributes))
        serialized_spans: list[dict[str, Any]] = []
        for sp in spans:
            ctx = sp.get_span_context()
            if ctx is None:
                continue
            parent_id = format(sp.parent.span_id, "016x") if sp.parent is not None else ""
            status_msg = sanitize_telemetry_text(sp.status.description or "")
            serialized_spans.append(
                {
                    "traceId": format(ctx.trace_id, "032x"),
                    "spanId": format(ctx.span_id, "016x"),
                    "parentSpanId": parent_id,
                    "name": sp.name,
                    "kind": int(sp.kind.value),
                    "startTimeUnixNano": str(sp.start_time or 0),
                    "endTimeUnixNano": str(sp.end_time or 0),
                    "attributes": _otlp_attributes(sp.attributes),
                    "status": {
                        "code": int(sp.status.status_code.value),
                        "message": status_msg,
                    },
                }
            )

        return {
            "resourceSpans": [
                {
                    "resource": {"attributes": resource_attrs},
                    "scopeSpans": [
                        {
                            "scope": {
                                "name": "pregunta_dades.telemetry",
                                "version": __version__,
                            },
                            "spans": serialized_spans,
                        }
                    ],
                }
            ]
        }

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        if not spans:
            return SpanExportResult.SUCCESS
        payload = self.serialize_batch(spans)
        try:
            if self._client is not None:
                resp = self._client.post(self._traces_url, json=payload, headers=self._headers)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.post(self._traces_url, json=payload, headers=self._headers)
            if 200 <= resp.status_code < 300:
                return SpanExportResult.SUCCESS
            logger.warning("OTLP HTTP export returned status %d", resp.status_code)
            return SpanExportResult.FAILURE
        except httpx.HTTPError as exc:
            logger.warning("OTLP HTTP export failed: %s", exc.__class__.__name__)
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        return None


class _OtelSpanHandle:
    """SpanHandle wrapper applying PII & credential redaction before writing to OTel Span."""

    def __init__(self, span: Span) -> None:
        self._span = span
        self._has_error = False

    @property
    def has_error(self) -> bool:
        return self._has_error

    def set_attribute(self, key: str, value: SpanAttributeValue) -> None:
        safe_val = sanitize_telemetry_value(key, value)
        if isinstance(safe_val, tuple):
            self._span.set_attribute(key, list(safe_val))
        else:
            self._span.set_attribute(key, safe_val)

    def record_error(self, code: str, message: str) -> None:
        self._has_error = True
        safe_code = sanitize_telemetry_text(code)
        safe_msg = sanitize_telemetry_text(message)
        self._span.set_attribute("error.type", safe_code)
        self._span.set_status(Status(StatusCode.ERROR, safe_msg))


class OpenTelemetryGenAiAdapter:
    """Hexagonal TelemetryPort adapter for OpenTelemetry GenAI spans and Prometheus LLMOps metrics."""

    def __init__(
        self,
        *,
        service_name: str = "pregunta-dades",
        environment: str = "local",
        replica_id: str = "mcp-1",
        otlp_endpoint: str = "",
        otlp_headers: str = "",
        otlp_http_client: httpx.Client | None = None,
        registry: CollectorRegistry | None = None,
        memory_buffer_size: int = 512,
    ) -> None:
        self._propagator = TraceContextTextMapPropagator()
        self._registry = registry if registry is not None else CollectorRegistry()

        resource = Resource.create(
            {
                "service.name": service_name,
                "service.version": __version__,
                "deployment.environment": environment,
                "service.instance.id": replica_id,
            }
        )
        self._provider = TracerProvider(resource=resource)
        self._memory_exporter = BoundedMemorySpanExporter(maxlen=memory_buffer_size)
        self._provider.add_span_processor(SimpleSpanProcessor(self._memory_exporter))

        self._otlp_exporter: OtlpHttpJsonSpanExporter | None = None
        if otlp_endpoint.strip():
            self._otlp_exporter = OtlpHttpJsonSpanExporter(
                otlp_endpoint,
                headers=parse_otlp_headers(otlp_headers),
                http_client=otlp_http_client,
            )
            self._provider.add_span_processor(SimpleSpanProcessor(self._otlp_exporter))

        self._tracer = self._provider.get_tracer("pregunta_dades.telemetry", __version__)

        self._llm_requests_total = Counter(
            "pregunta_dades_llm_requests_total",
            "Total LLM router invocations by provider, model, operation, and outcome",
            labelnames=("provider", "model", "operation", "status"),
            registry=self._registry,
        )
        self._llm_tokens_total = Counter(
            "pregunta_dades_llm_tokens_total",
            "Total LLM input and output tokens processed",
            labelnames=("provider", "model", "direction"),
            registry=self._registry,
        )
        self._llm_cost_eur_total = Counter(
            "pregunta_dades_llm_cost_eur_total",
            "Cumulative estimated LLM expenditure in EUR",
            labelnames=("provider", "model"),
            registry=self._registry,
        )
        self._llm_latency_seconds = Histogram(
            "pregunta_dades_llm_latency_seconds",
            "LLM router invocation latency in seconds",
            labelnames=("provider", "operation"),
            registry=self._registry,
        )
        self._mcp_tool_calls_total = Counter(
            "pregunta_dades_mcp_tool_calls_total",
            "Total stateless MCP governed tool invocations by tool, outcome, and replica",
            labelnames=("tool_name", "status", "replica"),
            registry=self._registry,
        )
        self._mcp_tool_duration_seconds = Histogram(
            "pregunta_dades_mcp_tool_duration_seconds",
            "Stateless MCP governed tool execution latency in seconds",
            labelnames=("tool_name", "replica"),
            registry=self._registry,
        )

    @property
    def registry(self) -> CollectorRegistry:
        return self._registry

    @property
    def otlp_exporter(self) -> OtlpHttpJsonSpanExporter | None:
        return self._otlp_exporter

    def get_finished_spans(self) -> tuple[ReadableSpan, ...]:
        """Return finished spans recorded in the bounded in-memory buffer."""
        return self._memory_exporter.get_finished_spans()

    def clear_finished_spans(self) -> None:
        """Clear the bounded in-memory span buffer."""
        self._memory_exporter.clear()

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        kind: str = "internal",
        attributes: Mapping[str, SpanAttributeValue] | None = None,
        traceparent: str | None = None,
    ) -> Iterator[SpanHandle]:
        parent_ctx = None
        if traceparent and traceparent.strip():
            parent_ctx = self._propagator.extract(
                {"traceparent": traceparent.strip()},
                context=otel_context.get_current(),
            )
        span_kind = _SPAN_KIND_MAP.get(kind, SpanKind.INTERNAL)
        with self._tracer.start_as_current_span(
            name,
            context=parent_ctx,
            kind=span_kind,
        ) as raw_span:
            handle = _OtelSpanHandle(raw_span)
            if attributes:
                for attr_key, attr_val in attributes.items():
                    handle.set_attribute(attr_key, attr_val)
            try:
                yield handle
            except Exception as exc:
                handle.record_error(exc.__class__.__name__, str(exc))
                raise
            else:
                if not handle.has_error:
                    raw_span.set_status(Status(StatusCode.OK))

    def current_traceparent(self) -> str | None:
        carrier: dict[str, str] = {}
        self._propagator.inject(carrier, context=otel_context.get_current())
        return carrier.get("traceparent")

    def current_trace_id(self) -> str | None:
        span = trace.get_current_span()
        ctx = span.get_span_context()
        if not ctx.is_valid:
            return None
        return format(ctx.trace_id, "032x")

    def record_llm_call(
        self,
        usage: LlmUsage,
        *,
        operation: str,
        status: str,
        duration_seconds: float,
    ) -> None:
        self._llm_requests_total.labels(
            provider=usage.provider,
            model=usage.model,
            operation=operation,
            status=status,
        ).inc()
        if usage.input_tokens > 0:
            self._llm_tokens_total.labels(
                provider=usage.provider,
                model=usage.model,
                direction="input",
            ).inc(usage.input_tokens)
        if usage.output_tokens > 0:
            self._llm_tokens_total.labels(
                provider=usage.provider,
                model=usage.model,
                direction="output",
            ).inc(usage.output_tokens)
        if usage.estimated_cost_eur > 0.0:
            self._llm_cost_eur_total.labels(
                provider=usage.provider,
                model=usage.model,
            ).inc(usage.estimated_cost_eur)
        self._llm_latency_seconds.labels(
            provider=usage.provider,
            operation=operation,
        ).observe(max(duration_seconds, 0.0))

    def record_mcp_tool_call(
        self,
        *,
        tool_name: str,
        status: str,
        replica_id: str,
        duration_seconds: float,
    ) -> None:
        self._mcp_tool_calls_total.labels(
            tool_name=tool_name,
            status=status,
            replica=replica_id,
        ).inc()
        self._mcp_tool_duration_seconds.labels(
            tool_name=tool_name,
            replica=replica_id,
        ).observe(max(duration_seconds, 0.0))
