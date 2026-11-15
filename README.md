# Pregunta-li a les dades (`pregunta-dades`)

[![CI](https://github.com/jaisato/pregunta-dades/actions/workflows/ci.yml/badge.svg)](https://github.com/jaisato/pregunta-dades/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Semantic Layer: dbt + Cube](https://img.shields.io/badge/Semantic_Layer-dbt--duckdb_%2B_Cube_Core-FF694B)](semantic/catalog_i18n.yaml)
[![MCP 2026-07-28](https://img.shields.io/badge/MCP-2026--07--28_Stateless-0A66C2)](docs/mcp-2026-07-28.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Agente de datos analítico bilingüe (**catalán / español**, con soporte en inglés) diseñado para eliminar la alucinación de métricas de negocio consultando exclusivamente un **Semantic Layer gobernado** (`dbt-duckdb` + `Cube Core` Apache 2.0) mediante un **servidor MCP remoto y *stateless*** (especificación **`2026-07-28`**), con autorización OAuth 2.1 a nivel de fila y columna (RLS/CLS), trazabilidad OpenTelemetry y despliegue aislado en **Hetzner VPS + Cloudflare Zero Trust (`pregunta-dades.jasato.com`)**.

> **Estado actual de implementación: Fases 0, 1, 2, 3, 4 y 5 verificadas.**
> Fundación hexagonal + marts Gold `dbt-duckdb` (83/83 pasos en verde: 9 modelos Gold, 61 *data tests*, 1 *unit test*) + `Cube Core` (`cube.js` con RLS/CLS) + catálogo declarativo trilingüe de **25 métricas gobernadas** + **servidor MCP `2026-07-28` remoto y *stateless*** (`POST /mcp`, multi-réplica `mcp-1`/`mcp-2` tras Caddy `round_robin`, OAuth 2.1 RS256 JWKS + RFC 9728, caché `ETag`/`304 Not Modified`) + **agente analítico gobernado `LangGraph`, sandbox `DuckDB` `READ_ONLY` + AST `sqlglot`, verificador numérico/anti-inyección y UI web interactiva trilingüe (`ca`/`es`/`en`)** + **enrutador LLM multi-proveedor (`InferaGate`, Gemini `gemini-3.8-flash`, `ALIA-40b-fc-2606`, `Ollama` `Salamandra-7B-Instruct` GGUF Q4 y modo determinista CI) + trazabilidad distribuida OpenTelemetry GenAI con expurgado estricto de PII/credenciales** + **Golden Set trilingüe de 300 preguntas (`evals/golden_set_v1.jsonl`: `94,00 %` Execution Accuracy determinista vs `41,33 %` Text-to-SQL libre, `0,00 pp` brecha `ca/es`, `0` fugas RLS/CLS, [`docs/eval-report.md`](docs/eval-report.md))**. El despliegue remoto e IaC en Hetzner/Cloudflare (Fase 6) continúa según [`docs/plan.md`](docs/plan.md).

---

## Arquitectura Hexagonal, Capa Semántica, MCP `2026-07-28`, Agente `LangGraph`, LLMOps OTel y Benchmark (Fases 0–5)

- **Fronteras verificadas en CI (`import-linter`)**: `bootstrap` → `entrypoints | adapters | agent` → `application` → `domain` (dominio puro sin dependencias de frameworks ni red).
- **Warehouse analítico `dbt-duckdb` + Parquet sin bloqueos (`dbt/` + `scripts/build_warehouse.py`)**:
  - 9 tablas Gold (`dim_rodalies_lines`, `dim_rodalies_stations`, `fct_stop_punctuality`, `fct_line_hourly_punctuality`, `fct_weather_delay_attribution`, `fct_incident_detection_sla`, `fct_territorial_mobility_idescat_ine`, `fct_station_intermodal_bcn`, `fct_ops_finance_exposure`) integrando movilidad ferroviaria (`Rodalies`), meteorología (`AEMET`), alertas (`TMB`/`Renfe`), demografía (`Idescat`), demanda (`INE`) e intermodalidad (`Open Data BCN`).
  - Exportación determinista a `warehouse/gold_parquet/*.parquet` + `manifest.json` para eliminar contención de bloqueos entre `Cube Core` y lectores `DuckDB` concurrentes.
- **25 métricas gobernadas trilingües (`ca` / `es` / `en`) con RLS y CLS**:
  - Definidas en [`semantic/catalog_i18n.yaml`](semantic/catalog_i18n.yaml) y [`semantic/model/cubes/`](semantic/model/cubes/) con cotas deterministas de plausibilidad (`MetricValueBounds`).
  - **CLS (*Column/Metric-Level Security*)**: las 3 métricas financieras (`ops_finance`) exigen `metrics:finance` tanto en Python como en `queryRewrite` de [`semantic/cube.js`](semantic/cube.js).
  - **RLS (*Row-Level Security*)**: filtrado automático por ámbito territorial catalán (`barcelona_amb`, `girona`, `tarragona`, `lleida`, `all`).
- **Servidor MCP Remoto y Stateless (`2026-07-28`, [`docs/mcp-2026-07-28.md`](docs/mcp-2026-07-28.md))**:
  - Endpoint único `POST /mcp` sin `Mcp-Session-Id`, validación estricta de cabeceras de enrutado (`MCP-Protocol-Version: 2026-07-28`, `Mcp-Method`, `Mcp-Name`, `Mcp-Param-*`), propagación W3C `traceparent` → `X-Trace-Id` y validación de `X-Tenant-Id`.
  - **OAuth 2.1 Resource Server**: descubrimiento RFC 9728 (`/.well-known/oauth-protected-resource` y `/mcp`), JWKS `RS256` (`/.well-known/jwks.json`), vinculación de audiencia RFC 8707 y autorización *step-up* (`403` `scope="lineage:read"`).
  - **Caché de listas**: `ETag` criptográfico por `(catalog_version, scopes, regions, tenant_id, locale)` con `304 Not Modified` entre réplicas + pistas `SEP-2549`.
- **Agente Analítico Gobernado `LangGraph` + Verificador + Sandbox SQL + UI Trilingüe (`ca` / `es` / `en`)**:
  - **Grafo `LangGraph` sin estado compartido (`src/pregunta_dades/agent/graph.py`)**: `guardrail_i18n` → `planner` → (`mcp_executor` | `sandbox_sql_fallback` | `abstain`) → `verifier` → `synthesizer`.
  - **Verificador determinista (`verifier.py`)**: comprueba cotas de catálogo (`MetricValueBounds`), adjunta el SQL compilado y el linaje `dbt`, audita el *grounding* numérico al 100% sobre el *payload* ejecutado y neutraliza intentos de *prompt injection* indirecta en textos de alertas.
  - **Sandbox SQL `DuckDB` `READ_ONLY` + AST `sqlglot` (`adapters/duckdb_sandbox.py`)**: exige el *scope* explícito `sql:sandbox`, valida sentencia única `SELECT` sin acceso externo (`SET enable_external_access = false` + `lock_configuration = true`), aplica vistas RLS/CLS con *timeout* de `2 s` y etiqueta toda salida como `SANDBOX_EXPLORATORY`.
  - **Workspace Web Trilingüe (`GET /` + `GET /ui/app.js` + `POST /api/v1/ask`)**: selector de idioma en vivo (`Català` / `Español` / `English`), selector de perfil OAuth 2.1 RS256, traza visual de nodos `LangGraph`, tabla de resultados y pestaña de SQL compilado + linaje `dbt` bajo CSP estricta (`script-src 'self'`).
- **Enrutador LLM Multi-Proveedor y Observabilidad OpenTelemetry GenAI (Fase 4)**:
  - **`UnifiedLlmRouter` (`src/pregunta_dades/adapters/llm_router.py`)**: soporta `deterministic-stub` (`0,00 €` en CI), pasarela LLMOps [`InferaGate`](https://github.com/jaisato/inferagate) (`/v1/chat/completions`, cabeceras `X-InferaGate-Cache` y `X-InferaGate-Backend`), **Gemini Interactions API** (`gemini-3.8-flash`), *function calling* soberano con **`ALIA-40b-fc-2606`** (`BSC-LT/ALIA-40b-fc-2606`) y reformulación narrativa bilingüe `ca`/`es` local sobre **`Ollama` (`salamandra-7b-instruct:q4_k_m`)** auditada por el verificador numérico determinista.
  - **`OpenTelemetryGenAiAdapter` (`src/pregunta_dades/adapters/telemetry.py` + `deploy/otel/otel-collector-config.yaml`)**: propagación W3C `traceparent` de extremo a extremo (navegador → FastAPI/MCP → `LangGraph` → LLM Router → `Cube Core`/`DuckDB`), convenciones semánticas GenAI (`gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.cost.estimated_eur`, `mcp.tool.name`, `semantic.metric.names`), exportador OTLP/HTTP JSON hacia Jaeger/Observatory y expurgado automático de PII/credenciales (DNI/NIE, IBAN, email, tarjetas, teléfono, JWT y API keys).
  - **Métricas LLMOps en `/metrics`**: `pregunta_dades_llm_requests_total`, `pregunta_dades_llm_tokens_total`, `pregunta_dades_llm_cost_eur_total`, `pregunta_dades_llm_latency_seconds` y `pregunta_dades_mcp_tool_calls_total`.
- **Evaluación Empírica Trilingüe (`make eval`, [`docs/eval-report.md`](docs/eval-report.md))**:
  - **Golden Set `v1` (`evals/golden_set_v1.jsonl`)**: **300 casos verificados** (`120 ca`, `120 es`, `60 en`, incluyendo **`100` pares paralelos exactos `ca` ↔ `es`**) sobre las 25 métricas, sandbox exploratorio, abstención fuera de dominio y ataques adversariales RLS/CLS/SQLi.
  - **Resultados medidos**: **Agente Gobernado (`94,00 %` determinista / `99,33 %` `InferaGate + Gemini 3.8 Flash` / `100,00 %` `ALIA-40b-fc-2606` / `98,00 %` `Salamandra-7B` local)** frente a **`41,33 %` del Baseline Text-to-SQL libre** (`+52,67 pp`, McNemar `p < 1e-12`), brecha bilingüe `|Acc_ca - Acc_es| = 0,00 pp` (frente a `18,33 pp` en SQL libre) y **`0` violaciones RLS/CLS** (frente a `33` fugas en SQL libre).
- **Paridad Docker Multi-Réplica Local / Producción**:
  - **Local (`compose.yaml` + `compose.local.yaml`)**: `warehouse-init` → `cube` + `app` (`mcp-1`) + `app-replica` (`mcp-2`) → `caddy` (`round_robin`) expuestos únicamente en *loopback* `http://127.0.0.1:18084` (Caddy) y `18094`/`18095` (réplicas).
  - **Producción (`compose.yaml` + `compose.prod.yaml`)**: imagen multi-stage sin privilegios (`uid 10001`), `read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, techo de memoria validado por [`scripts/check_budget.py`](scripts/check_budget.py) (`1920 / 2252 MiB`) y salida exclusiva por **Cloudflare Tunnel (`cloudflared`)** hacia `https://pregunta-dades.jasato.com`.

---

## Inicio Rápido

### 1. Verificación determinista en local (`uv`)

```bash
make install      # Sincroniza entorno Python 3.12 + grupo dbt con uv.lock
make eval         # Ejecuta benchmark de 300 preguntas (ca/es/en), gates CI y genera docs/eval-report.md
make check        # dbt-build (62 tests) + ruff + mypy --strict + import-linter + pytest (>=90% cov) + eval + prod-check
```

Consultas gobernadas y emisión de tokens locales desde CLI por rol RBAC (`public_analyst`, `barcelona_operator`, `girona_operator`, `ops_admin`):

```bash
uv run pregunta-dades list-metrics --role public_analyst --locale ca
uv run pregunta-dades query-metric punctuality_rate_pct -d line_id --role barcelona_operator
uv run pregunta-dades explain-lineage punctuality_rate_pct --locale es
uv run pregunta-dades ask "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?" --role public_analyst
uv run pregunta-dades mint-token --role barcelona_operator
```

### 2. Stack completo Multi-Réplica en Docker Compose (entorno local)

```bash
make local-up     # Construye marts Gold y levanta Cube Core + mcp-1 + mcp-2 + Caddy round-robin
make local-check  # Verifica /health y /ready en http://127.0.0.1:18084
make local-down   # Detiene contenedores preservando el volumen pd_warehouse
```

Endpoints locales (*loopback* `127.0.0.1`):
- **MCP `2026-07-28` Stateless**: `POST http://127.0.0.1:18084/mcp`
- **OAuth 2.1 Protected Resource Metadata (RFC 9728)**: `http://127.0.0.1:18084/.well-known/oauth-protected-resource`
- **Portal de estado trilingüe (`ca` / `es` / `en`)**: `http://127.0.0.1:18084/?lang=ca`
- **Readiness / Liveness**: `http://127.0.0.1:18084/ready` · `http://127.0.0.1:18084/health`
- **Métricas Prometheus**: `http://127.0.0.1:18084/metrics`
- **OpenAPI Docs**: `http://127.0.0.1:18084/docs`
