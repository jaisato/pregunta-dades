# Arquitectura C4 y Modelo de Amenazas — `Pregunta-li a les dades` (`pregunta-dades`)

> Especificación arquitectónica verificada de la plataforma analítica gobernada (`ca` / `es` / `en`), diseñada bajo **Arquitectura Hexagonal** en Python 3.12, **Semantic Layer Apache 2.0** (`dbt-duckdb` + `Cube Core`), servidor **MCP `2026-07-28` remoto y *stateless***, observabilidad **OpenTelemetry GenAI** y despliegue endurecido en **VPS compartida de Hetzner + Cloudflare Zero Trust (`https://pregunta-dades.jasato.com`)**.

---

## 1. Nivel C4-1 — Contexto del Sistema

```mermaid
flowchart LR
    USR["Usuario Analista / Operador (ca / es / en)"]
    MCPCLI["Cliente MCP Externo (IDE / Inspector / Agente)"]
    CFA["Cloudflare Edge (DNS CNAME + Access + Tunnel)"]
    SYS["Pregunta-li a les dades (Agente Gobernado + MCP 2026-07-28)"]
    LLMS["Proveedores LLM (InferaGate / Gemini 3.8 Flash / ALIA-40B / Salamandra-7B)"]
    PUB["Fuentes Publicas CC BY 4.0 (Rodalies, AEMET, TMB, Idescat, INE, Open Data BCN)"]
    OTEL["Colector OTel / Observatory / Prometheus"]

    USR -->|"HTTPS + OAuth 2.1 / Cloudflare Access"| CFA
    MCPCLI -->|"POST /mcp + Bearer JWT + Service Token"| CFA
    CFA -->|"Tunel saliente QUIC/TLS"| SYS
    PUB -->|"Semillas / Snapshots Parquet -> dbt-duckdb"| SYS
    SYS -->|"Planning / Sintesis (OpenAI / Gemini Interactions)"| LLMS
    SYS -->|"OTLP HTTP JSON + /metrics"| OTEL
```

---

## 2. Nivel C4-2 — Contenedores y Frontera de Red (Hetzner + Cloudflare)

Todos los contenedores operan en una red Docker puente interna (`pd_internal`) sin **ningún puerto HTTP/HTTPS expuesto en la interfaz pública de la VPS**. El tráfico entrante entra exclusivamente a través de `cloudflared` (conexión saliente).

```mermaid
flowchart TB
    subgraph Edge["Cloudflare Edge (jasato.com)"]
        DNS["DNS CNAME Proxied (pregunta-dades.jasato.com)"]
        ACCESS["Cloudflare Access (Zero Trust Policy + Service Token)"]
    end

    subgraph VPS["VPS Compartida Hetzner (/opt/pregunta-dades) — <= 1.920 / 2.252 MiB RAM"]
        CFD["cloudflared (128 MiB, read_only, cap_drop ALL)"]
        CADDY["Caddy Reverse Proxy (128 MiB, round_robin, :8080)"]
        APP1["app / mcp-1 (384 MiB, FastAPI + LangGraph + MCP 2026-07-28)"]
        APP2["app-replica / mcp-2 (384 MiB, Replica Stateless MCP)"]
        CUBE["Cube Core v1.2.26 (512 MiB, Semantic Layer + RLS/CLS)"]
        INIT["warehouse-init (384 MiB, one-shot dbt-duckdb -> Parquet)"]
        VOL[("Volumen pd_warehouse (gold_parquet/*.parquet + manifest.json)")]
    end

    DNS --> ACCESS --> CFD --> CADDY
    CADDY -->|"round_robin / , /api/v1/* , /mcp"| APP1
    CADDY -->|"round_robin / , /api/v1/* , /mcp"| APP2
    APP1 -->|"REST + JWT securityContext"| CUBE
    APP2 -->|"REST + JWT securityContext"| CUBE
    APP1 -.->|"Solo lectura (Sandbox AST + Linaje)"| VOL
    APP2 -.->|"Solo lectura (Sandbox AST + Linaje)"| VOL
    CUBE -->|"DuckDB Parquet Read-Only"| VOL
    INIT -->|"Build determinista"| VOL
```

### Presupuesto FinOps y Memoria en Producción (`compose.prod.yaml`)

Auditado en cada PR mediante [`scripts/check_budget.py`](../scripts/check_budget.py):

| Servicio | Imagen | Memoria (`mem_limit`) | `read_only` | `cap_drop` | Puertos Host |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `warehouse-init` *(one-shot)* | `ghcr.io/jaisato/pregunta-dades@sha256:...` | `384 MiB` | Sí (`tmpfs /tmp`) | `ALL` | Ninguno |
| `cube` | `cubejs/cube:v1.2.26` | `512 MiB` | `tmpfs /tmp` | `ALL` | Ninguno |
| `app` (`mcp-1`) | `ghcr.io/jaisato/pregunta-dades@sha256:...` | `384 MiB` | Sí (`tmpfs /tmp`) | `ALL` | Ninguno |
| `app-replica` (`mcp-2`) | `ghcr.io/jaisato/pregunta-dades@sha256:...` | `384 MiB` | Sí (`tmpfs /tmp`) | `ALL` | Ninguno |
| `caddy` | `caddy:2.9.1-alpine` | `128 MiB` | Conf `:ro` | `ALL` | Ninguno |
| `cloudflared` | `cloudflare/cloudflared:2025.2.0` | `128 MiB` | Sí | `ALL` | Ninguno |
| **Total Máximo Simultáneo** | — | **`1.920 / 2.252 MiB`** | — | — | **0 puertos públicos** |

---

## 3. Nivel C4-3 — Componentes Hexagonales (`src/pregunta_dades/`)

Las dependencias entre paquetes se verifican automáticamente en CI con `import-linter` (`3/3` contratos *KEPT*):

```mermaid
flowchart LR
    subgraph Boot["bootstrap (Composition Root)"]
        CONT["container.py + settings.py + asgi.py"]
    end

    subgraph Entry["entrypoints (Driving Adapters)"]
        HTTP["http/app.py + ui.py (FastAPI + UI ca/es/en)"]
        MCP["mcp/server.py + tools.py + auth.py + etag.py"]
        CLI["cli/main.py (Typer CLI)"]
    end

    subgraph Agent["agent (Orquestacion LangGraph)"]
        GRAPH["graph.py (6 nodos stateless)"]
        PLAN["planner.py + prompts.py"]
        VER["verifier.py (Cotas, Grounding, Anti-Injection)"]
    end

    subgraph App["application (Casos de Uso y Puertos)"]
        PORTS["ports.py (Protocolos)"]
        SEM["semantic.py (SemanticQueryService)"]
        HLTH["health.py (SystemHealthService)"]
    end

    subgraph Domain["domain (Nucleo Puro Sin Infra)"]
        MOD["models.py + errors.py"]
    end

    subgraph Adapt["adapters (Driven Adapters)"]
        CUBE_A["cube_semantic.py + duckdb_semantic.py"]
        CAT["semantic_catalog.py + dbt_lineage.py"]
        SBX["duckdb_sandbox.py (sqlglot AST + RLS)"]
        AUTH["auth_jwt.py (OAuth 2.1 RS256 JWKS)"]
        LLM["llm_router.py (InferaGate/Gemini/ALIA/Ollama)"]
        OTEL_A["telemetry.py (OTel GenAI + PII Scrubber)"]
    end

    CONT --> Entry & Agent & Adapt & App
    Entry --> App & Domain
    Agent --> App & Domain
    Adapt --> App & Domain
    App --> Domain
```

### Grafo de Ejecución del Agente (`LangGraph`)

1. **`guardrail_i18n`**: detecta idioma (`ca`/`es`/`en`), bloquea consultas fuera de dominio, PII o intentos de evasión de permisos.
2. **`planner`**: resuelve intención hacia una métrica canónica del catálogo (`GOVERNED_METRIC`), consulta exploratoria (`SANDBOX_EXPLORATORY`) o abstención (`ABSTAINED`) vía `UnifiedLlmRouter` o catálogo determinista.
3. **`mcp_executor` / `sandbox_sql_fallback` / `abstain`**:
   - **Camino gobernado**: ejecuta `query_metric` + `explain_lineage` propagando `SecurityPrincipal` (`RLS` + `CLS`).
   - **Camino exploratorio**: exige *scope* explícito `sql:sandbox`, valida AST con `sqlglot` (`SELECT`-only), aplica vistas RLS y timeout de `2 s`.
4. **`verifier`**: audita rangos `MetricValueBounds`, neutraliza *prompt injection* indirecta en texto de alertas, y valida que toda cifra de la respuesta narrativa exista exactamente en el *payload* ejecutado.
5. **`synthesizer`**: redacta respuesta trilingüe citada con insignia (`GOVERNED_METRIC`, `SANDBOX_EXPLORATORY` o `ABSTAINED`), SQL compilado, linaje `dbt` y atribuciones `CC BY 4.0`.

---

## 4. Modelo de Amenazas (STRIDE) y Controles Implementados

| Amenaza (STRIDE) | Vector de Ataque | Control Implementado y Verificado | Evidencia |
| :--- | :--- | :--- | :--- |
| **S — Spoofing** | Suplantación de rol en `/mcp` o falsificación de *audience* JWT | OAuth 2.1 Resource Server (`RS256` JWKS), vinculación estricta de audiencia RFC 8707, descubrimiento RFC 9728 y Cloudflare Access en el borde | `tests/mcp/test_mcp_conformity_2026_07_28.py` |
| **T — Tampering** | SQL Injection en filtros MCP o escritura/exfiltración en sandbox (`COPY`, `ATTACH`, `read_parquet`, `httpfs`) | Consultas gobernadas parametrizadas en Cube/DuckDB + validador AST `sqlglot` (`SELECT`-only), `SET enable_external_access = false` y `lock_configuration = true` | `tests/unit/test_duckdb_sandbox_and_verifier.py` |
| **R — Repudiation** | Disputas sobre origen de un KPI o manipulación de cifras por un LLM | Trazas W3C `traceparent` de extremo a extremo, SQL compilado obligatorio, linaje `dbt` `manifest.json` y verificador numérico determinista (`verifier.py`) | `tests/unit/test_llm_router_and_telemetry.py` |
| **I — Information Disclosure** | Fuga CLS (`ops_finance`), fuga RLS (otra veguería) o PII en logs/spans | Doble barrera RLS/CLS (aplicación + `semantic/cube.js`), `ETag` particionado por `(scopes, regions, tenant_id)` y expurgado automático de DNI/IBAN/JWT/API keys en `telemetry.py` | `docs/eval-report.md` (**`0` fugas en 300 casos vs `33` en SQL libre**) |
| **D — Denial of Service** | Consultas analíticas pesadas o explosión de RAM en VPS compartida | `LIMIT` máximo acotado, *timeout* estricto de `2 s` en sandbox DuckDB, `mem_limit` en cada servicio (`<= 1.920 MiB`) y caché `ETag`/`304` + InferaGate | `scripts/check_budget.py` |
| **E — Elevation of Privilege** | Escape de contenedor o *prompt injection* indirecta desde texto de alertas | Runtime non-root (`uid 10001`), `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true` y sanitización de texto no confiable en `verifier.py` | `compose.prod.yaml`, `Dockerfile` |
