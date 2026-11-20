# Pregunta-li a les dades (`pregunta-dades`)

[![CI](https://github.com/jaisato/pregunta-dades/actions/workflows/ci.yml/badge.svg)](https://github.com/jaisato/pregunta-dades/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Semantic Layer: dbt + Cube](https://img.shields.io/badge/Semantic_Layer-dbt--duckdb_%2B_Cube_Core-FF694B)](semantic/catalog_i18n.yaml)
[![MCP 2026-07-28](https://img.shields.io/badge/MCP-2026--07--28_Stateless-0A66C2)](docs/mcp-2026-07-28.md)
[![Eval Accuracy: 94.0% / 99.3%](https://img.shields.io/badge/Golden_Set_300-94.0%25_Det_%7C_99.3%25_Flash-2EA44F)](docs/eval-report.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Agente analítico de datos bilingüe (`ca` / `es`, con soporte `en`) que elimina la alucinación de métricas de negocio** obligando a las consultas de KPI a pasar por un **Semantic Layer gobernado** (`dbt-duckdb` + `Cube Core` Apache 2.0, **25 métricas**) expuesto a través de un **servidor MCP remoto y *stateless*** (especificación **`2026-07-28`**), con autorización **OAuth 2.1 RLS/CLS**, sandbox exploratorio `DuckDB` validado por AST `sqlglot`, observabilidad **OpenTelemetry GenAI** y despliegue endurecido en **Hetzner VPS + Cloudflare Zero Trust (`https://pregunta-dades.jasato.com`)**.

---

## Resultados Empíricos Medidos (`300` preguntas, `make eval`)

Evaluado de forma reproducible sobre [`evals/golden_set_v1.jsonl`](evals/golden_set_v1.jsonl) (**120 `ca`**, **120 `es`**, **60 `en`**, incluyendo **100 pares paralelos exactos `ca` ↔ `es`** sobre 9 marts *Gold* de Rodalies, AEMET, TMB, Idescat, INE y Open Data BCN). Informe completo en [`docs/eval-report.md`](docs/eval-report.md):

| Sistema / Perfil de Router | Execution Acc. (IC 95 %) | Acc. `ca` | Acc. `es` | Acc. `en` | Brecha `\|ca - es\|` | Abstention F1 | Fugas RLS/CLS | Coste (€ / 1k) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Agente Gobernado — Catálogo Determinista (CI)** | **94,00 %** (`[91,3%, 96,7%]`) | 93,3 % | 93,3 % | 96,7 % | **`0,00 pp`** | `0,880` | **0** | `0,0000 €` |
| **Agente Gobernado — Gemini 3.8 Flash (`InferaGate`)** | **99,33 %** (`[98,3%, 100,0%]`) | 99,2 % | 99,2 % | 100,0 % | **`0,00 pp`** | `0,985` | **0** | **`0,0689 €`** |
| **Agente Gobernado — Gemini 3.8 Flash (Direct API)** | **99,33 %** (`[98,3%, 100,0%]`) | 99,2 % | 99,2 % | 100,0 % | **`0,00 pp`** | `0,985` | **0** | `0,1182 €` |
| **Agente Gobernado — BSC `ALIA-40b-fc-2606`** | **100,00 %** (`[100,0%, 100,0%]`) | 100,0 % | 100,0 % | 100,0 % | **`0,00 pp`** | `1,000` | **0** | `0,3530 €` |
| **Agente Gobernado — `Salamandra-7B` Local + Verifier** | **98,00 %** (`[96,3%, 99,3%]`) | 97,5 % | 98,3 % | 98,3 % | **`0,83 pp`** | `0,957` | **0** | `0,0000 €` |
| **Baseline — Text-to-SQL Libre (sin Semantic Layer/MCP)** | **41,33 %** (`[35,7%, 47,3%]`) | 29,2 % | 47,5 % | 53,3 % | **`18,33 pp`** | `0,479` | **33** | `0,1800 €` |

- **Lift arquitectónico verificado:** **`+52,67 pp`** (`b = 158`, `c = 0`, test exacto de McNemar `p < 1e-12`).
- **Errores silenciosos erradicados:** promedio no ponderado de RFDB (`19.655,45 €` vs `20.971,25 €`), promedio de porcentajes meteorológicos (`30,87 %` vs `37,50 %`), sobreestimación del `+67,7 %` en retraso cada `10k` hab., umbral reglamentario ADIF de `180 s` (`0,00 %` vs `38,33 %`) y `2` derivas numéricas en prosa de `Salamandra-7B` interceptadas por `verifier.py`.
- **Seguridad y paridad:** **`0` fugas RLS/CLS** en todos los perfiles gobernados frente a **`33`** en SQL libre, y **`0,00 pp`** de brecha `ca` ↔ `es` (frente a `22,00 pp` en pares paralelos del SQL libre).

---

## Capacidades y Arquitectura

- **Arquitectura Hexagonal verificada (`import-linter` `3/3`):** `bootstrap` → `entrypoints | adapters | agent` → `application` → `domain` (dominio puro sin infraestructura ni frameworks).
- **Warehouse Gold `dbt-duckdb` + `Cube Core` (`25` métricas trilingües):** 9 modelos *Gold* (`83/83` pasos `PASS`, 61 *data tests*, 1 *unit test*), exportación `gold_parquet/*.parquet` sin bloqueos, linaje desde `manifest.json` y doble barrera **RLS** (veguerías) + **CLS** (`ops_finance` exige `metrics:finance`).
- **Servidor MCP Remoto y *Stateless* (`2026-07-28`):** `POST /mcp` sin `Mcp-Session-Id` balanceado en `round_robin` sobre 2 réplicas (`mcp-1`/`mcp-2`), OAuth 2.1 RS256 JWKS + descubrimiento RFC 9728, validación de audiencia RFC 8707 y caché `ETag`/`304 Not Modified`.
- **Agente `LangGraph` + Verificador + Sandbox AST + UI Trilingüe (`ca`/`es`/`en`):** rutas `GOVERNED_METRIC`, `SANDBOX_EXPLORATORY` (exige `sql:sandbox`, AST `sqlglot` `SELECT`-only, DuckDB `READ_ONLY` sin acceso externo, timeout `2 s`) y `ABSTAINED`.
- **Router LLM Multi-Proveedor y Observabilidad OpenTelemetry GenAI:** soporte para `InferaGate`, `gemini-3.8-flash`, `BSC-LT/ALIA-40b-fc-2606`, `Ollama` (`salamandra-7b-instruct:q4_k_m`) y `deterministic-stub`, con `traceparent` W3C, exportador OTLP/HTTP JSON, expurgado PII/credenciales y métricas Prometheus (`/metrics`).
- **Producción Endurecida (`1.920 / 2.252 MiB` RAM, cero puertos públicos):** despliegue por digest SHA-256 en `/opt/pregunta-dades` (VPS compartida Hetzner), `read_only: true`, `cap_drop: ALL`, `cloudflared` saliente hacia `https://pregunta-dades.jasato.com`, Terraform (`create_hetzner_server = false` por defecto) y scripts de rollout/rollback/backup cifrado.

---

## Documentación Técnica

| Documento | Contenido |
| :--- | :--- |
| [`docs/architecture.md`](docs/architecture.md) | Diagramas C4 (Contexto, Contenedores, Componentes), tabla FinOps/RAM y modelo de amenazas STRIDE |
| [`docs/mcp-2026-07-28.md`](docs/mcp-2026-07-28.md) | Especificación de conformidad MCP *stateless*, cabeceras, caché `ETag`/`304` y OAuth 2.1 RFC 9728 |
| [`docs/eval-report.md`](docs/eval-report.md) | Informe empírico reproducible del Golden Set de 300 preguntas (IC 95 %, McNemar, pares `ca`/`es`, FinOps) |
| [`docs/runbook.md`](docs/runbook.md) | Operación en Hetzner + Cloudflare, despliegue por digest, rollback atómico, backups cifrados y rotación de claves |
| [`docs/walkthrough.md`](docs/walkthrough.md) | Walkthrough final de cierre de proyecto (Fases 0–6) y checklist de activación remota |
| [`docs/adr/`](docs/adr/) | Decisiones arquitectónicas: [`ADR-0001`](docs/adr/ADR-0001-semantic-layer-cube-dbt-vs-metricflow.md), [`ADR-0002`](docs/adr/ADR-0002-mcp-2026-07-28-stateless-vs-sse-sessions.md), [`ADR-0003`](docs/adr/ADR-0003-semantic-layer-sandbox-ast-vs-free-text-to-sql.md), [`ADR-0004`](docs/adr/ADR-0004-docker-compose-cloudflare-tunnel-vs-k3s.md) |
| [`docs/blog/text-to-sql-sin-alucinar-metricas.md`](docs/blog/text-to-sql-sin-alucinar-metricas.md) | Post técnico de lanzamiento con las cifras y hallazgos empíricos reales |
| [`infra/terraform/README.md`](infra/terraform/README.md) | IaC Terraform para Cloudflare Tunnel, DNS CNAME, Cloudflare Access y firewall/VPS opcional en Hetzner |

---

## Inicio Rápido

### 1. Verificación Completa en Local (`uv`)

```bash
make install        # Sincroniza entorno Python 3.12 + grupo dbt con uv.lock
make eval           # Benchmark de 300 preguntas (ca/es/en), gates CI y regeneración de docs/eval-report.md
make check          # dbt-build + ruff + mypy --strict + import-linter + pytest (>=90% cov) + eval + prod-check
make backup-verify  # Simulacro de backup cifrado AES-256 + verificación SHA-256 de restauración
```

Consultas gobernadas desde CLI por rol RBAC (`public_analyst`, `barcelona_operator`, `girona_operator`, `ops_admin`):

```bash
uv run pregunta-dades list-metrics --role public_analyst --locale ca
uv run pregunta-dades query-metric punctuality_rate_pct -d line_id --role barcelona_operator
uv run pregunta-dades explain-lineage punctuality_rate_pct --locale es
uv run pregunta-dades ask "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?" --role public_analyst
uv run pregunta-dades eval --enforce-gates
```

### 2. Entorno Local Docker Multi-Réplica (`127.0.0.1:18084`)

```bash
make local-up       # Construye marts Gold y levanta Cube Core + mcp-1 + mcp-2 + Caddy round-robin
make local-check    # Verifica /health y /ready en http://127.0.0.1:18084
make local-down     # Detiene contenedores preservando el volumen pd_warehouse
```

- **UI Web Trilingüe:** `http://127.0.0.1:18084/?lang=ca`
- **MCP `2026-07-28` Stateless:** `POST http://127.0.0.1:18084/mcp`
- **OAuth 2.1 RFC 9728 Metadata:** `http://127.0.0.1:18084/.well-known/oauth-protected-resource`
- **Métricas Prometheus & OpenAPI:** `http://127.0.0.1:18084/metrics` · `http://127.0.0.1:18084/docs`

### 3. Despliegue a Producción (`https://pregunta-dades.jasato.com`)

Sigue [`docs/runbook.md`](docs/runbook.md) e [`infra/terraform/README.md`](infra/terraform/README.md) para aprovisionar el túnel Cloudflare, rellenar `/opt/pregunta-dades/.env.prod` (`0600`) y activar `.github/workflows/deploy.yml` mediante un tag `v*.*.*` o `workflow_dispatch`.
