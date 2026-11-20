# Walkthrough Técnico de Cierre — `Pregunta-li a les dades` (`pregunta-dades`)

> Registro verificable de la implementación completa (Fases 0–6) en `/home/jasato/projects/pregunta-dades`, vinculado al repositorio privado [`jaisato/pregunta-dades`](https://github.com/jaisato/pregunta-dades).

---

## 1. Mapa de Entregables Verificados por Fase

| Fase | Estado | Hitos Clave y Evidencias |
| :--- | :---: | :--- |
| **Fase 0 — Fundación y Docker** | Completada | Arquitectura hexagonal (`import-linter` `3/3` contratos), `pyproject.toml` (`uv`, Python 3.12, `ruff`, `mypy --strict`), `Dockerfile` multi-stage non-root (`uid 10001`), `compose.yaml` + `compose.local.yaml` + `compose.prod.yaml`, gate FinOps (`scripts/check_budget.py`) y `.github/workflows/ci.yml`. |
| **Fase 1 — Datos Gold y Semantic Layer** | Completada | Pipeline `dbt-duckdb` (`83/83` pasos `PASS`: 9 marts *Gold*, 61 *data tests*, 1 *unit test*), exportación `warehouse/gold_parquet/*.parquet` + `manifest.json`, `Cube Core` (`semantic/cube.js` con RLS/CLS) y catálogo trilingüe de **25 métricas gobernadas** (`semantic/catalog_i18n.yaml`). |
| **Fase 2 — Servidor MCP `2026-07-28`** | Completada | Endpoint `POST /mcp` 100 % *stateless* (`mcp==2.3.0`), multi-réplica `mcp-1`/`mcp-2` detrás de Caddy `round_robin`, OAuth 2.1 RS256 JWKS + RFC 9728, `ETag`/`304 Not Modified`, propagación `traceparent` y especificación [`docs/mcp-2026-07-28.md`](mcp-2026-07-28.md). |
| **Fase 3 — Agente `LangGraph` + UI** | Completada | Grafo de 6 nodos (`guardrail_i18n` → `planner` → `mcp_executor`/`sandbox_sql`/`abstain` → `verifier` → `synthesizer`), sandbox `DuckDB` `READ_ONLY` + AST `sqlglot`, verificador numérico/anti-inyección y UI web interactiva trilingüe (`ca`/`es`/`en`) bajo CSP estricta. |
| **Fase 4 — Router LLM y OTel GenAI** | Completada | `UnifiedLlmRouter` (`InferaGate`, Gemini `gemini-3.8-flash`, `BSC-LT/ALIA-40b-fc-2606`, Ollama `salamandra-7b-instruct:q4_k_m`, `deterministic-stub`) + `OpenTelemetryGenAiAdapter` con expurgado PII/credenciales, exportador OTLP/HTTP JSON y métricas Prometheus (`/metrics`). |
| **Fase 5 — Golden Set 300 y Benchmark** | Completada | `evals/golden_set_v1.jsonl` (`120 ca`, `120 es`, `60 en`; `100` pares paralelos), `FreeSqlBaselineAgent`, runner estadístico (`bootstrap` IC 95 %, McNemar `p < 1e-12`), gate en CI (`4/4 PASS`) e informe [`docs/eval-report.md`](eval-report.md). |
| **Fase 6 — IaC, Hardening y Portfolio** | Completada *(código e IaC listos; despliegue remoto bajo demanda)* | Terraform Hetzner + Cloudflare (`infra/terraform/`, `create_hetzner_server = false`), `compose.prod.yaml` por digest `IMAGE_REF`, `.github/workflows/deploy.yml`, `deploy_prod.sh`, `rollback_prod.sh`, `backup_prod.sh` verificados en simulacro, [`docs/architecture.md`](architecture.md), ADRs `0001`–`0004`, [`docs/runbook.md`](runbook.md) y post técnico en [`docs/blog/text-to-sql-sin-alucinar-metricas.md`](blog/text-to-sql-sin-alucinar-metricas.md). |

---

## 2. Resumen de Verificaciones Automatizadas Ejecutadas

- **Almacén Gold (`dbt-duckdb`):** `83 / 83` pasos `PASS` (9 semillas, 9 modelos *staging*, 9 marts *Gold*, 61 *data tests*, 1 *unit test*).
- **Calidad estática y tipado:** `ruff check`, `ruff format --check` y `mypy --strict` sobre `src`, `tests`, `scripts` y `evals` con `0` errores.
- **Arquitectura hexagonal (`import-linter`):** `3` contratos *KEPT*, `0` *BROKEN*.
- **Tests y cobertura (`pytest --cov`):** 100 % de tests unitarios, integración, conformidad MCP `2026-07-28`, benchmark y simulacros operativos Fase 6 en verde con **`> 95 %` de cobertura de ramas** (umbral exigido `>= 90 %`).
- **Benchmark Empírico (`make eval`, 300 casos):**
  - Agente Gobernado Determinista: **`94,00 %`** (`[91,3%, 96,7%]`), paridad `ca/es = 0,00 pp`, Abstention F1 = `0,880`, **`0`** fugas RLS/CLS.
  - Agente Gobernado `InferaGate + Gemini 3.8 Flash`: **`99,33 %`**, `0,00 pp` brecha `ca/es`, **`0,0689 € / 1k`**.
  - Baseline Text-to-SQL Libre: **`41,33 %`**, `18,33 pp` brecha `ca/es` (`22,00 pp` en pares), **`33`** fugas RLS/CLS.
- **FinOps & Hardening Producción:** `scripts/check_budget.py` = **`1.920 / 2.252 MiB` RAM** (`22,00 / 30,00 €/mes`), cero puertos públicos en `compose.prod.yaml`, sintaxis `bash -n` verificada en todos los scripts, simulacro real de `deploy_prod.sh --dry-run` + `rollback_prod.sh --dry-run` y cifrado AES-256 + verificación de restauración en `backup_prod.sh --encrypt --verify-restore`.

---

## 3. Pasos Finales para Activar Producción Remota (`https://pregunta-dades.jasato.com`)

> Por política de seguridad, no se ha ejecutado ningún `terraform apply` ni conexión SSH remota sin tu confirmación y credenciales reales.

1. **Crear túnel y Access en Cloudflare:** copiar `infra/terraform/terraform.tfvars.example` a `infra/terraform/terraform.tfvars`, completar `cloudflare_api_token`, `cloudflare_account_id`, `cloudflare_zone_id` y `allowed_access_emails`, y ejecutar `terraform init && terraform plan && terraform apply` (manteniendo `create_hetzner_server = false`).
2. **Preparar `.env.prod` en la VPS Hetzner:** crear `/opt/pregunta-dades/.env.prod` (`chmod 600`) a partir de `.env.prod.example` con `CLOUDFLARE_TUNNEL_TOKEN`, `PD_CUBE_API_SECRET` y tu proveedor LLM.
3. **Cargar GitHub Secrets (`Environment: production`):** `HETZNER_HOST`, `HETZNER_USER`, `HETZNER_SSH_PRIVATE_KEY`, `HETZNER_KNOWN_HOSTS`, `GHCR_READ_TOKEN`, `CF_ACCESS_CLIENT_ID` y `CF_ACCESS_CLIENT_SECRET`.
4. **Publicar y desplegar:** crear tag `git tag v1.0.0 && git push origin v1.0.0` (o disparar `.github/workflows/deploy.yml` desde GitHub Actions).
