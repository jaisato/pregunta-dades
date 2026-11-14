"""Unit & integration tests for Phase 4: UnifiedLlmRouter, OpenTelemetry GenAI spans, OTLP export & PII scrubbing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SpanExportResult

from pregunta_dades.adapters.auth_jwt import OAuthJwtService
from pregunta_dades.adapters.cube_semantic import CubeSemanticAdapter
from pregunta_dades.adapters.dbt_lineage import DbtManifestLineageAdapter
from pregunta_dades.adapters.duckdb_probe import DuckDbEngineProbe
from pregunta_dades.adapters.duckdb_sandbox import DuckDbSandboxAdapter
from pregunta_dades.adapters.llm_router import (
    UnifiedLlmRouter,
    estimate_llm_cost_eur,
    resolve_provider_base_url,
    resolve_provider_model,
)
from pregunta_dades.adapters.semantic_catalog import SemanticCatalog, SemanticCatalogProbe
from pregunta_dades.adapters.telemetry import (
    OpenTelemetryGenAiAdapter,
    OtlpHttpJsonSpanExporter,
    is_sensitive_attribute_key,
    parse_otlp_headers,
    resolve_otlp_traces_url,
    sanitize_telemetry_text,
    sanitize_telemetry_value,
)
from pregunta_dades.agent.graph import GovernedAnalyticalAgent
from pregunta_dades.agent.planner import DeterministicCatalogPlanner
from pregunta_dades.application.health import SystemHealthService
from pregunta_dades.application.ports import NoOpTelemetry
from pregunta_dades.application.semantic import SemanticQueryService, resolve_role_principal
from pregunta_dades.domain import GovernanceBadge, LlmUsage, Locale, QueryRoute
from pregunta_dades.entrypoints.http.app import build_http_app

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "semantic" / "catalog_i18n.yaml"
WAREHOUSE_DIR = REPO_ROOT / "warehouse"
PARQUET_DIR = WAREHOUSE_DIR / "gold_parquet"


def test_pii_and_credential_scrubber_and_otlp_header_parser() -> None:
    assert is_sensitive_attribute_key("Authorization") is True
    assert is_sensitive_attribute_key("http.request.header.x-goog-api-key") is True
    assert is_sensitive_attribute_key("cube_api_secret") is True
    assert is_sensitive_attribute_key("oauth_access_token") is True
    assert is_sensitive_attribute_key("gen_ai.usage.input_tokens") is False
    assert is_sensitive_attribute_key("gen_ai.usage.output_tokens") is False
    assert is_sensitive_attribute_key("semantic.metric.names") is False

    raw_dirty = (
        "Caller joan.garcia@rodalies.cat (DNI 47123456Z, NIE X1234567L, tel +34 612 345 678, "
        "IBAN ES91 2100 0418 4502 0005 1332, card 4532 0151 1283 0366, line 2026) sent "
        "Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.c2lnbmF0dXJlX3Rva2Vu and key ig-secretKey998877"
    )
    cleaned = sanitize_telemetry_text(raw_dirty)
    assert "joan.garcia@rodalies.cat" not in cleaned
    assert "47123456Z" not in cleaned
    assert "X1234567L" not in cleaned
    assert "612 345 678" not in cleaned
    assert "ES91" not in cleaned
    assert "4532 0151" not in cleaned
    assert "eyJhbGciOiJSUzI1NiJ9" not in cleaned
    assert "ig-secretKey998877" not in cleaned
    assert "2026" in cleaned  # Short non-card numbers remain intact

    assert sanitize_telemetry_text("") == ""
    assert sanitize_telemetry_value("Authorization", "Bearer top-secret") == "[REDACTED_SECRET]"
    assert sanitize_telemetry_value("gen_ai.fallback.used", True) is True
    assert sanitize_telemetry_value("gen_ai.usage.input_tokens", 128) == 128
    assert sanitize_telemetry_value("gen_ai.cost.estimated_eur", 0.0012) == 0.0012
    assert sanitize_telemetry_value("tags", ["user@test.cat", "ok"]) == ("[REDACTED_EMAIL]", "ok")

    headers = parse_otlp_headers("Authorization=Basic%20dXNlcjpwYXNz, X-Env=prod , invalid_entry")
    assert headers == {"Authorization": "Basic dXNlcjpwYXNz", "X-Env": "prod"}
    assert parse_otlp_headers("   ") == {}
    assert resolve_otlp_traces_url("http://otel-collector:4318/") == "http://otel-collector:4318/v1/traces"
    assert resolve_otlp_traces_url("http://jaeger:4318/v1/traces") == "http://jaeger:4318/v1/traces"

    # Also exercise NoOpTelemetry branches cleanly
    noop = NoOpTelemetry()
    with noop.start_span("noop.test") as sp:
        sp.set_attribute("k", "v")
        sp.record_error("err", "msg")
    assert noop.current_traceparent() is None
    assert noop.current_trace_id() is None
    noop.record_llm_call(
        LlmUsage(provider="deterministic-stub", model="deterministic-catalog-v1"),
        operation="plan",
        status="ok",
        duration_seconds=0.001,
    )
    noop.record_mcp_tool_call(
        tool_name="list_metrics", status="ok", replica_id="mcp-1", duration_seconds=0.001
    )


def test_otlp_http_json_exporter_and_failure_resilience() -> None:
    captured_payloads: list[dict[str, Any]] = []
    captured_headers: list[dict[str, str]] = []

    def _mock_otlp(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"partialSuccess": {}})

    otlp_client = httpx.Client(transport=httpx.MockTransport(_mock_otlp))
    adapter = OpenTelemetryGenAiAdapter(
        service_name="pregunta-dades",
        environment="ci",
        replica_id="mcp-1",
        otlp_endpoint="http://otel-collector:4318",
        otlp_headers="Authorization=Bearer%20obs-token-123",
        otlp_http_client=otlp_client,
    )

    incoming_tp = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    with adapter.start_span(
        "root.op",
        kind="server",
        traceparent=incoming_tp,
        attributes={
            "gen_ai.system": "gemini",
            "gen_ai.usage.input_tokens": 240,
            "gen_ai.cost.estimated_eur": 0.00015,
            "gen_ai.fallback.used": False,
            "semantic.metric.names": ("punctuality_rate_pct",),
            "http.request.header.authorization": "Bearer secret-jwt-value",
            "note": "Contact maria@example.org or DNI 12345678Z",
        },
    ) as parent_sp:
        assert adapter.current_trace_id() == "0af7651916cd43dd8448eb211c80319c"
        outbound_tp = adapter.current_traceparent()
        assert outbound_tp is not None
        assert outbound_tp.startswith("00-0af7651916cd43dd8448eb211c80319c-")
        with adapter.start_span("child.op", kind="client") as child_sp:
            child_sp.record_error("upstream_warning", "Key AIzaSyB12345678901234567890 rejected")
        parent_sp.set_attribute("custom.ok", True)

    assert len(adapter.get_finished_spans()) == 2
    assert len(captured_payloads) == 2
    assert captured_headers[0]["authorization"] == "Bearer obs-token-123"

    raw_wire = json.dumps(captured_payloads)
    assert "0af7651916cd43dd8448eb211c80319c" in raw_wire
    assert "secret-jwt-value" not in raw_wire
    assert "maria@example.org" not in raw_wire
    assert "12345678Z" not in raw_wire
    assert "AIzaSyB12345678901234567890" not in raw_wire
    assert "[REDACTED_SECRET]" in raw_wire
    assert "[REDACTED_EMAIL]" in raw_wire
    assert "[REDACTED_DNI_NIE]" in raw_wire
    assert "[REDACTED_API_KEY]" in raw_wire

    adapter.clear_finished_spans()
    assert adapter.get_finished_spans() == ()

    # Test exporter empty batch, HTTP 503 failure, and network exception resilience
    assert adapter.otlp_exporter is not None
    assert adapter.otlp_exporter.export(()) == SpanExportResult.SUCCESS
    assert adapter.otlp_exporter.serialize_batch(()) == {"resourceSpans": []}

    fail_503 = OtlpHttpJsonSpanExporter(
        "http://otel-collector:4318",
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(503))),
    )
    with pytest.raises(ValueError, match="boom"), adapter.start_span("boom.op"):
        raise ValueError("boom")
    err_spans = adapter.get_finished_spans()
    assert fail_503.export(err_spans) == SpanExportResult.FAILURE

    def _raise_conn(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("collector offline")

    fail_net = OtlpHttpJsonSpanExporter(
        "http://otel-collector:4318",
        http_client=httpx.Client(transport=httpx.MockTransport(_raise_conn)),
    )
    assert fail_net.export(err_spans) == SpanExportResult.FAILURE
    fail_net.shutdown()


@pytest.mark.asyncio
async def test_llm_router_all_five_providers_finops_and_legacy_model_guard() -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    all_metrics = catalog.list_all_metrics()
    analyst = resolve_role_principal("public_analyst")
    det_planner = DeterministicCatalogPlanner()

    # 1. Legacy Gemini 1.x / 2.x guard + URL & pricing helpers
    with pytest.raises(ValueError, match="Deprecated legacy Gemini"):
        resolve_provider_model("gemini", "gemini-" + "2.x-legacy")
    with pytest.raises(ValueError, match="Deprecated legacy Gemini"):
        resolve_provider_model("gemini", "gemini-" + "1.x-legacy")
    assert resolve_provider_model("gemini", "") == "gemini-3.8-flash"
    assert (
        resolve_provider_base_url("gemini", "http://127.0.0.1:11434/v1")
        == "https://generativelanguage.googleapis.com/v1beta"
    )
    assert (
        resolve_provider_base_url("inferagate", "http://127.0.0.1:11434/v1") == "http://127.0.0.1:8000/v1"
    )
    assert resolve_provider_base_url("ollama", "") == "http://127.0.0.1:11434/v1"
    assert (
        estimate_llm_cost_eur(
            provider="inferagate",
            model="gemini-3.8-flash",
            input_tokens=1000,
            output_tokens=500,
            cache_status="hit-exact",
        )
        == 0.0
    )

    # 2. Provider 1: deterministic-stub + direct SQL fast-path
    telemetry = OpenTelemetryGenAiAdapter(environment="ci")
    stub_router = UnifiedLlmRouter(det_planner, provider="deterministic-stub", telemetry=telemetry)
    assert stub_router.provider == "deterministic-stub"
    assert stub_router.model == "deterministic-catalog-v1"
    assert stub_router.enabled is False
    stub_plan = await stub_router.plan(
        "Quina línia té més retard atribuïble a la pluja?",
        Locale.CA,
        analyst,
        all_metrics,
    )
    assert stub_plan.route is QueryRoute.GOVERNED_METRIC
    assert stub_plan.metrics == ("weather_attributed_delay_min",)
    assert stub_plan.llm_usage is not None
    assert stub_plan.llm_usage.estimated_cost_eur == 0.0

    direct_sql_plan = await stub_router.plan(
        "SELECT line_id FROM dim_rodalies_lines",
        Locale.CA,
        analyst,
        all_metrics,
    )
    assert direct_sql_plan.route is QueryRoute.SANDBOX_EXPLORATORY

    # 3. Provider 2: InferaGate (cache miss with cost > 0, then cache hit with cost == 0)
    ig_calls = 0

    def _mock_inferagate(req: httpx.Request) -> httpx.Response:
        nonlocal ig_calls
        ig_calls += 1
        assert req.url == httpx.URL("http://inferagate.local/v1/chat/completions")
        assert req.headers["authorization"] == "Bearer ig-demo-key-12345678"
        assert "traceparent" in req.headers
        cache_hdr = "miss" if ig_calls == 1 else "hit-semantic"
        plan_json = {
            "route": "GOVERNED_METRIC",
            "metrics": ["punctuality_rate_pct"],
            "dimensions": ["line_id", "invented_ignored_dim"],
            "granularity": "day",
            "filters": {"region_scope": "barcelona_amb", "bogus_col": "x"},
            "order_by": "punctuality_rate_pct",
            "order_desc": False,
            "limit": 5,
        }
        return httpx.Response(
            200,
            headers={
                "X-InferaGate-Backend": "gemini-3.8-flash",
                "X-InferaGate-Cache": cache_hdr,
            },
            json={
                "model": "fast",
                "choices": [{"message": {"role": "assistant", "content": json.dumps(plan_json)}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 100},
            },
        )

    ig_router = UnifiedLlmRouter(
        det_planner,
        provider="inferagate",
        base_url="http://inferagate.local/v1",
        api_key="ig-demo-key-12345678",
        telemetry=telemetry,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_inferagate)),
    )
    ig_miss = await ig_router.plan(
        "Puntualitat a Barcelona per línia i dia", Locale.CA, analyst, all_metrics
    )
    assert ig_miss.metrics == ("punctuality_rate_pct",)
    assert ig_miss.dimensions == ("line_id",)  # invalid dimension stripped automatically
    assert ig_miss.filters == {"region_scope": "barcelona_amb"}
    assert ig_miss.llm_usage is not None
    assert ig_miss.llm_usage.model == "gemini-3.8-flash"
    assert ig_miss.llm_usage.estimated_cost_eur > 0.0

    ig_hit = await ig_router.plan(
        "Puntualitat a Barcelona per línia i dia", Locale.CA, analyst, all_metrics
    )
    assert ig_hit.llm_usage is not None
    assert ig_hit.llm_usage.cache_status == "hit-semantic"
    assert ig_hit.llm_usage.estimated_cost_eur == 0.0

    # 4. Provider 3: Gemini 3.8 Flash Interactions API (/v1beta/interactions)
    gemini_step = 0

    def _mock_gemini(req: httpx.Request) -> httpx.Response:
        nonlocal gemini_step
        gemini_step += 1
        assert req.url == httpx.URL("https://generativelanguage.googleapis.com/v1beta/interactions")
        assert req.headers["x-goog-api-key"] == "AIzaSyTestKeyForGemini38Flash0001"
        if gemini_step == 1:
            txt = (
                "```json\n"
                + json.dumps({"route": "ABSTAIN", "abstention_code": "out_of_catalog_scope"})
                + "\n```"
            )
        else:
            txt = json.dumps(
                {
                    "route": "SANDBOX_EXPLORATORY",
                    "sandbox_sql": "SELECT line_id, severity FROM fct_incident_detection_sla LIMIT 5",
                    "limit": 5,
                }
            )
        return httpx.Response(
            200,
            json={
                "model": "gemini-3.8-flash",
                "outputs": [{"type": "text", "text": txt}],
                "usage": {"total_input_tokens": 420, "total_output_tokens": 65},
            },
        )

    gemini_router = UnifiedLlmRouter(
        det_planner,
        provider="gemini",
        api_key="AIzaSyTestKeyForGemini38Flash0001",
        telemetry=telemetry,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_gemini)),
    )
    gem_abstain = await gemini_router.plan("Preu del Bitcoin?", Locale.CA, analyst, all_metrics)
    assert gem_abstain.route is QueryRoute.ABSTAIN
    assert gem_abstain.llm_usage is not None
    assert gem_abstain.llm_usage.estimated_cost_eur > 0.0

    gem_sbx = await gemini_router.plan("Exploració d'alertes", Locale.CA, analyst, all_metrics)
    assert gem_sbx.route is QueryRoute.SANDBOX_EXPLORATORY

    # 5. Provider 4: ALIA-40b-fc-2606 OpenAI Function Calling (`tool_calls`)
    def _mock_alia(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        assert body["model"] == "BSC-LT/ALIA-40b-fc-2606"
        assert body["tools"][0]["function"]["name"] == "plan_governed_query"
        args_json = json.dumps(
            {
                "route": "GOVERNED_METRIC",
                "metrics": ["delay_minutes_per_10k_inhabitants"],
                "dimensions": ["comarca"],
                "filters": {"region_scope": ["barcelona_amb", "girona"]},
                "order_by": "delay_minutes_per_10k_inhabitants",
                "order_desc": True,
                "limit": 10,
            }
        )
        return httpx.Response(
            200,
            json={
                "model": "BSC-LT/ALIA-40b-fc-2606",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_alia_1",
                                    "type": "function",
                                    "function": {"name": "plan_governed_query", "arguments": args_json},
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 610, "completion_tokens": 88},
            },
        )

    alia_router = UnifiedLlmRouter(
        det_planner,
        provider="alia-40b",
        base_url="http://alia-vllm.local/v1",
        api_key="alia-token-xyz",
        telemetry=telemetry,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_alia)),
    )
    alia_plan = await alia_router.plan(
        "Quins són els minuts de retard per 10.000 habitants per comarca?",
        Locale.CA,
        analyst,
        all_metrics,
    )
    assert alia_plan.metrics == ("delay_minutes_per_10k_inhabitants",)
    assert alia_plan.dimensions == ("comarca",)
    assert alia_plan.filters == {"region_scope": ["barcelona_amb", "girona"]}
    assert alia_plan.llm_usage is not None
    assert alia_plan.llm_usage.estimated_cost_eur > 0.0


@pytest.mark.integration
@pytest.mark.asyncio
async def test_llm_router_resilience_fallbacks_and_verifier_gate_on_ollama_synthesis() -> None:
    catalog = SemanticCatalog(CATALOG_PATH)
    all_metrics = catalog.list_all_metrics()
    analyst = resolve_role_principal("public_analyst")
    det_planner = DeterministicCatalogPlanner()
    telemetry = OpenTelemetryGenAiAdapter(environment="ci")

    # 1. Test automatic fallback to DeterministicCatalogPlanner on HTTP 502 & invented metrics
    bad_mode = "http_502"

    def _flaky_backend(_req: httpx.Request) -> httpx.Response:
        if bad_mode == "http_502":
            return httpx.Response(502, text="bad gateway")
        if bad_mode == "invented_metric":
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {"route": "GOVERNED_METRIC", "metrics": ["non_existent_kpi"]}
                                )
                            }
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"choices": []})

    flaky_router = UnifiedLlmRouter(
        det_planner,
        provider="inferagate",
        base_url="http://inferagate.local/v1",
        telemetry=telemetry,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_flaky_backend)),
    )
    for mode in ("http_502", "invented_metric", "empty_choices"):
        bad_mode = mode
        fb_plan = await flaky_router.plan(
            "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?",
            Locale.CA,
            analyst,
            all_metrics,
        )
        assert fb_plan.route is QueryRoute.GOVERNED_METRIC
        assert fb_plan.metrics == ("weather_attributed_delay_min",)
        assert fb_plan.llm_usage is not None
        assert fb_plan.llm_usage.fallback_used is True

    # 2. Ollama Salamandra-7B end-to-end inside GovernedAnalyticalAgent:
    #    (a) Valid grounded Catalan prose passes deterministic verifier
    #    (b) Hallucinated prose number (99.91) is deterministically blocked by verifier
    #    (c) Synthesis network error falls back gracefully to canonical narrative
    from pregunta_dades.adapters.duckdb_semantic import DuckDbSemanticAdapter

    semantic_svc = SemanticQueryService(
        DuckDbSemanticAdapter(catalog, PARQUET_DIR, telemetry=telemetry),
        DbtManifestLineageAdapter(catalog, WAREHOUSE_DIR),
    )
    sandbox_adp = DuckDbSandboxAdapter(PARQUET_DIR, telemetry=telemetry)

    ollama_synth_mode = "grounded"

    def _mock_ollama(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        assert body["model"] == "salamandra-7b-instruct:q4_k_m"
        if "response_format" in body:
            plan_obj = {
                "route": "GOVERNED_METRIC",
                "metrics": ["weather_attributed_delay_min"],
                "dimensions": ["line_id"],
                "order_by": "weather_attributed_delay_min",
                "order_desc": True,
                "limit": 5,
            }
            return httpx.Response(
                200,
                json={
                    "model": "salamandra-7b-instruct:q4_k_m",
                    "choices": [{"message": {"content": json.dumps(plan_obj)}}],
                    "usage": {"prompt_tokens": 310, "completion_tokens": 52},
                },
            )

        if ollama_synth_mode == "timeout":
            raise httpx.ReadTimeout("ollama local timeout")
        if ollama_synth_mode == "hallucinated":
            prose = "La línia R1 registra 99.91 minuts inventats per Salamandra."
        else:
            # Extract exact top figure from user message JSON context so verifier confirms 100% grounding
            user_ctx = json.loads(body["messages"][1]["content"])
            top_val = user_ctx["top_rows"][0]["weather_attributed_delay_min"]
            top_line = user_ctx["top_rows"][0]["line_id"]
            prose = (
                f"Segons la capa semàntica governada, la línia {top_line} lidera amb "
                f"{top_val} minuts de retard atribuïble a la pluja."
            )
        return httpx.Response(
            200,
            json={
                "model": "salamandra-7b-instruct:q4_k_m",
                "choices": [{"message": {"content": prose}}],
                "usage": {"prompt_tokens": 220, "completion_tokens": 40},
            },
        )

    ollama_router = UnifiedLlmRouter(
        det_planner,
        provider="ollama",
        telemetry=telemetry,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_ollama)),
    )
    assert ollama_router.enabled is True
    agent = GovernedAnalyticalAgent(
        semantic_svc,
        sandbox_adp,
        planner=ollama_router,
        narrative_synthesizer=ollama_router,
        telemetry=telemetry,
    )

    ans_ok = await agent.ask(
        analyst, "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?"
    )
    assert ans_ok.badge is GovernanceBadge.GOVERNED_METRIC
    assert ans_ok.verification.passed is True
    assert ans_ok.estimated_cost_eur == 0.0  # Local Salamandra-7B costs 0 EUR
    assert "Segons la capa semàntica governada" in ans_ok.answer_text

    ollama_synth_mode = "hallucinated"
    ans_blocked = await agent.ask(
        analyst, "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?"
    )
    assert ans_blocked.badge is GovernanceBadge.ABSTAINED
    assert ans_blocked.error_code == "verification_failed"
    assert "99.91" not in ans_blocked.answer_text

    ollama_synth_mode = "timeout"
    ans_fb = await agent.ask(
        analyst, "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?"
    )
    assert ans_fb.badge is GovernanceBadge.GOVERNED_METRIC
    assert ans_fb.verification.passed is True


@pytest.mark.integration
def test_end_to_end_distributed_trace_browser_to_mcp_and_cube_zero_pii() -> None:
    exported_batches: list[dict[str, Any]] = []
    cube_traceparents: list[str] = []
    ig_traceparents: list[str] = []

    def _mock_otlp(req: httpx.Request) -> httpx.Response:
        exported_batches.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"partialSuccess": {}})

    def _mock_cube(req: httpx.Request) -> httpx.Response:
        cube_traceparents.append(req.headers.get("traceparent", ""))
        if str(req.url).endswith("/sql"):
            return httpx.Response(
                200,
                json={
                    "sql": {
                        "sql": [
                            "SELECT line_id, SUM(weather_attributed_delay_minutes) FROM fct_weather_delay_attribution GROUP BY 1",
                            ["barcelona_amb"],
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "weather_impact.line_id": "R1",
                        "weather_impact.weather_attributed_delay_min": 71.19,
                    }
                ]
            },
        )

    def _mock_inferagate(req: httpx.Request) -> httpx.Response:
        ig_traceparents.append(req.headers.get("traceparent", ""))
        plan_obj = {
            "route": "GOVERNED_METRIC",
            "metrics": ["weather_attributed_delay_min"],
            "dimensions": ["line_id"],
            "order_by": "weather_attributed_delay_min",
            "order_desc": True,
            "limit": 5,
        }
        return httpx.Response(
            200,
            headers={"X-InferaGate-Backend": "gemini-3.8-flash", "X-InferaGate-Cache": "miss"},
            json={
                "model": "fast",
                "choices": [{"message": {"content": json.dumps(plan_obj)}}],
                "usage": {"prompt_tokens": 450, "completion_tokens": 75},
            },
        )

    telemetry = OpenTelemetryGenAiAdapter(
        service_name="pregunta-dades",
        environment="ci",
        replica_id="mcp-1",
        otlp_endpoint="http://otel-collector:4318",
        otlp_http_client=httpx.Client(transport=httpx.MockTransport(_mock_otlp)),
    )
    catalog = SemanticCatalog(CATALOG_PATH)
    cube_secret = "super-secret-cube-hmac-key-never-leak-32b"
    cube_adapter = CubeSemanticAdapter(
        catalog,
        cube_api_url="http://cube.local:4000/cubejs-api/v1",
        cube_api_secret=cube_secret,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_cube)),
        telemetry=telemetry,
    )
    semantic_svc = SemanticQueryService(
        cube_adapter,
        DbtManifestLineageAdapter(catalog, WAREHOUSE_DIR),
    )
    ig_api_key = "ig-ultra-secret-gateway-key-9999"
    llm_router = UnifiedLlmRouter(
        DeterministicCatalogPlanner(),
        provider="inferagate",
        base_url="http://inferagate.local/v1",
        api_key=ig_api_key,
        telemetry=telemetry,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_inferagate)),
    )
    agent_svc = GovernedAnalyticalAgent(
        semantic_svc,
        DuckDbSandboxAdapter(PARQUET_DIR, telemetry=telemetry),
        planner=llm_router,
        narrative_synthesizer=llm_router,
        telemetry=telemetry,
        replica_id="mcp-1",
    )
    oauth_svc = OAuthJwtService(
        issuer_url="http://testserver",
        resource_audience="http://testserver/mcp",
        dev_issuer_enabled=True,
    )
    health_svc = SystemHealthService(
        service_name="pregunta-dades",
        version="0.1.0",
        environment="ci",
        phase="phase-4-llm-otel",
        probes=(DuckDbEngineProbe(WAREHOUSE_DIR / "pregunta_dades.duckdb"), SemanticCatalogProbe(catalog)),
    )
    app = build_http_app(
        health_svc,
        semantic_service=semantic_svc,
        oauth_port=oauth_svc,
        agent_port=agent_svc,
        telemetry=telemetry,
        mcp_public_url="http://testserver/mcp",
        replica_id="mcp-1",
        registry=telemetry.registry,
    )

    browser_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    browser_tp = f"00-{browser_trace_id}-00f067aa0ba902b7-01"
    bearer_jwt = oauth_svc.mint_token(resolve_role_principal("barcelona_operator"))

    with TestClient(app) as client:
        # 1. Browser `/api/v1/ask` flow with W3C `traceparent` + OAuth Bearer JWT
        ask_resp = client.post(
            "/api/v1/ask",
            headers={
                "Authorization": f"Bearer {bearer_jwt}",
                "traceparent": browser_tp,
            },
            json={
                "question": (
                    "Quina línia té més retard per pluja? (usuari anna.puig@gencat.cat DNI 39887766V)"
                )
            },
        )
        assert ask_resp.status_code == 200
        ask_body = ask_resp.json()
        assert ask_resp.headers["X-Trace-Id"] == browser_trace_id
        assert ask_body["trace_id"] == browser_trace_id
        assert ask_body["badge"] == "GOVERNED_METRIC"
        assert ask_body["estimated_cost_eur"] > 0.0

        # 2. Direct stateless MCP `2026-07-28` `/mcp` tool call sharing a second W3C trace
        mcp_trace_id = "99aabbccddeeff001122334455667788"
        mcp_resp = client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {bearer_jwt}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "MCP-Protocol-Version": "2025-11-25",
                "traceparent": f"00-{mcp_trace_id}-1122334455667788-01",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "query_metric",
                    "arguments": {
                        "metrics": ["weather_attributed_delay_min"],
                        "dimensions": ["line_id"],
                    },
                },
            },
        )
        assert mcp_resp.status_code == 200
        assert mcp_resp.headers["X-Trace-Id"] == mcp_trace_id

        metrics_text = client.get("/metrics").text

    # Verify full distributed trace propagation to both InferaGate and Cube Core!
    assert len(ig_traceparents) == 1
    assert ig_traceparents[0].startswith(f"00-{browser_trace_id}-")
    assert len(cube_traceparents) >= 4
    assert any(tp.startswith(f"00-{browser_trace_id}-") for tp in cube_traceparents)
    assert any(tp.startswith(f"00-{mcp_trace_id}-") for tp in cube_traceparents)

    # Verify all spans in browser trace share `browser_trace_id` and carry GenAI + MCP semconv
    all_exported_spans = [
        sp
        for batch in exported_batches
        for rs in batch["resourceSpans"]
        for ss in rs["scopeSpans"]
        for sp in ss["spans"]
    ]
    browser_spans = [sp for sp in all_exported_spans if sp["traceId"] == browser_trace_id]
    browser_span_names = {sp["name"] for sp in browser_spans}
    assert {
        "http.server POST /api/v1/ask",
        "gen_ai.invoke_agent",
        "gen_ai.plan",
        "mcp.tool.query_metric",
        "cube.rest/sql",
        "cube.rest/load",
        "mcp.tool.explain_lineage",
    }.issubset(browser_span_names)

    # Verify ZERO leakage of JWTs, Cube HMAC secrets, InferaGate API keys, emails, or DNIs!
    serialized_all = json.dumps(exported_batches)
    for forbidden in (
        bearer_jwt,
        cube_secret,
        ig_api_key,
        "anna.puig@gencat.cat",
        "39887766V",
        "eyJ",
    ):
        assert forbidden not in serialized_all

    # Verify Prometheus `/metrics` exposes LLM & MCP tool counters
    assert (
        'pregunta_dades_llm_requests_total{model="gemini-3.8-flash",operation="plan",provider="inferagate",status="ok"} 1.0'
        in metrics_text
    )
    assert "pregunta_dades_llm_tokens_total" in metrics_text
    assert "pregunta_dades_llm_cost_eur_total" in metrics_text
    assert (
        'pregunta_dades_mcp_tool_calls_total{replica="mcp-1",status="ok",tool_name="query_metric"}'
        in metrics_text
    )
