# Plan de implementación aprobado — Pregunta-li a les dades (`pregunta-dades`)

Aprobado el 2026-11-13. Repositorio privado independiente (`jaisato/pregunta-dades`) en `/home/jasato/projects/pregunta-dades`.
Regla estricta de aislamiento: nunca modificar contenedores, redes, puertos ni volúmenes de otros stacks locales o remotos en la VPS de Hetzner. El estado documentado refleja únicamente lo verificado con pruebas ejecutables.

## Objetivo y arquitectura

Demostrar un agente de datos analítico bilingüe (`ca`/`es`, con soporte `en` en UI y evaluación) que elimina la alucinación de KPIs de negocio obligando al agente a consultar un **Semantic Layer gobernado** (`dbt-duckdb` + `Cube Core` Apache 2.0 con 25 métricas documentadas) a través de un **servidor MCP remoto y *stateless*** conforme a la especificación **`2026-07-28`** (`mcp>=2.3,<3`), con control de acceso **OAuth 2.1 Resource Server** a nivel de fila (RLS) y columna/métrica (CLS), trazabilidad **OpenTelemetry GenAI**, enrutado LLM compatible con **InferaGate** (Gemini principal, `ALIA-40b-fc-2606` comparativa de *function calling*, `Salamandra-7B` GGUF local para reformulación `ca`/`es`) y evaluación empírica sobre un *golden set* de **300 preguntas**.

### Despliegue e infraestructura

- **Orquestación**: Docker Engine + Docker Compose v2 multi-entorno (`compose.yaml` + `compose.local.yaml` + `compose.prod.yaml`).
- **Producción**: Despliegue aislado en `/opt/pregunta-dades` sobre una **VPS existente de Hetzner** (`create_hetzner_server = false` por defecto en Terraform), con presupuesto máximo de memoria `<= 2.20 GiB` y cero puertos HTTP/HTTPS entrantes abiertos en el host.
- **Dominio y acceso**: `https://pregunta-dades.jasato.com` gestionado en **Cloudflare** mediante **Cloudflare Zero Trust Tunnel (`cloudflared`)**, registro DNS `CNAME` proxied y **Cloudflare Access**.

## Fases y criterios de salida

| Fase | Alcance | Evidencia de salida | Estado |
| :--- | :--- | :--- | :--- |
| **0 Fundación** | Repo privado GitHub, arquitectura hexagonal (`import-linter`), `mypy --strict`, Docker local/prod, gate FinOps, CI | Clon limpio construye, pasa `make check`, levanta `make local-up` y valida `make prod-check` | completada |
| **1 Datos y Semantic Layer** | Marts Gold `dbt-duckdb` (`Rodalies` + `AEMET` + `TMB` + `Idescat` + `INE` + `Open Data BCN`, `>= 30` tests) + `Cube Core` con 25 métricas y RLS/CLS | `dbt build` al 100% (83/83 pasos) y compilación/consulta verificada de las 25 métricas por rol | completada |
| **2 Servidor MCP `2026-07-28`** | Streamable HTTP *stateless* multi-réplica, `ETag` en listas, RFC 9728 OAuth 2.1 JWKS, `list_metrics`, `query_metric`, `explain_lineage`, `preview_dimension_values` | Suite de conformidad MCP `2026-07-28` en verde (2 réplicas, 304 caching, 401/403, RLS/CLS) | completada |
| **3 Agente Gobernado + UI** | Grafo `LangGraph` gobernado, verificador numérico/anti-inyección, fallback `DuckDB` `READ_ONLY` AST `sqlglot` (`sql:sandbox`), UI trilingüe `ca`/`es`/`en` | E2E de los 3 caminos (`GOVERNED_METRIC`, `SANDBOX_EXPLORATORY`, `ABSTAINED`), paridad `ca`/`es`/`en` y UI operativa | completada |
| **4 LLMs y Observabilidad** | Adaptador `InferaGate` / Gemini (`gemini-3.8-flash`) / `ALIA-40b-fc-2606` / Ollama `Salamandra-7B` + spans OpenTelemetry GenAI + métricas Prometheus + `otel-collector` | Trazas extremo a extremo verificadas sin fugas de credenciales ni PII (`95,49 %` branch coverage) | completada |
| **5 Evaluación (300 ítems)** | `evals/golden_set_v1.jsonl` (`120 ca`, `120 es`, `60 en`; `100` pares paralelos `ca`<->`es`) vs *baseline* Text-to-SQL libre | `make eval` reproducible (`94,00 %` accuracy gobernada vs `41,33 %` SQL libre, paridad `ca/es 0,00 pp`, `0` fugas RLS/CLS, `docs/eval-report.md`) | completada |
| **6 Producción y Portfolio** | Terraform Cloudflare + Hetzner, `deploy.yml` a GHCR por digest, rollback/backup verificados, ADRs, C4, `runbook.md` y post técnico | IaC, workflow `deploy.yml`, simulacros reales de deploy/rollback/backup cifrado y documentación completa verificados; despliegue remoto listo a falta de credenciales/secretos | completada |
