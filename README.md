# Pregunta-li a les dades (`pregunta-dades`)

[![CI](https://github.com/jaisato/pregunta-dades/actions/workflows/ci.yml/badge.svg)](https://github.com/jaisato/pregunta-dades/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![MCP 2026-07-28](https://img.shields.io/badge/MCP-2026--07--28_Stateless-0A66C2)](docs/plan.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Agente de datos analítico bilingüe (**catalán / español**, con soporte en inglés) diseñado para eliminar la alucinación de métricas de negocio consultando exclusivamente un **Semantic Layer gobernado** (`dbt-duckdb` + `Cube Core` Apache 2.0) mediante un **servidor MCP remoto y *stateless*** (especificación **`2026-07-28`**), con autorización OAuth 2.1 a nivel de fila y columna (RLS/CLS), trazabilidad OpenTelemetry y despliegue aislado en **Hetzner VPS + Cloudflare Zero Trust (`pregunta-dades.jasato.com`)**.

> **Estado actual de implementación: Fase 0 (Fundación verificada).**
> El pipeline `dbt-duckdb` + `Cube` (Fase 1), el servidor MCP `2026-07-28` (Fase 2), el grafo gobernado `LangGraph` + UI analítica (Fase 3), la instrumentación LLM/OTel (Fase 4), el *golden set* de 300 preguntas (Fase 5) y el despliegue remoto en Hetzner/Cloudflare (Fase 6) están planificados en [`docs/plan.md`](docs/plan.md).

---

## Arquitectura Hexagonal y Garantías (Fase 0)

- **Fronteras verificadas en CI (`import-linter`)**: `bootstrap` → `entrypoints | adapters | agent` → `application` → `domain` (dominio puro sin dependencias de frameworks ni red).
- **Tipado y calidad estrictos**: `mypy --strict` + plugin Pydantic, `ruff`, `pytest` + `hypothesis` con requisito de cobertura de ramas **`>= 90 %`**.
- **Paridad Docker Local / Producción**:
  - **Local (`compose.yaml` + `compose.local.yaml`)**: expone únicamente en *loopback* `http://127.0.0.1:18084` (proxy interno Caddy) y `http://127.0.0.1:18094` (app directa), preservando volúmenes y sin colisionar con otros stacks locales.
  - **Producción (`compose.yaml` + `compose.prod.yaml`)**: imagen multi-stage sin privilegios (`uid 10001`), `read_only: true`, `cap_drop: ALL`, `no-new-privileges:true`, techo de memoria validado por [`scripts/check_budget.py`](scripts/check_budget.py) (`<= 2.20 GiB`) y salida exclusiva por **Cloudflare Tunnel (`cloudflared`)** hacia `https://pregunta-dades.jasato.com` sin abrir puertos entrantes en la VPS de Hetzner.

---

## Inicio Rápido

### 1. Verificación determinista en local (`uv`)

```bash
make install      # Sincroniza entorno Python 3.12 con uv.lock
make check        # ruff + mypy --strict + import-linter + pytest (>=90% branch cov) + prod-check
```

### 2. Stack completo en Docker Compose (entorno local)

```bash
make local-up     # Genera .env.local (0600) y levanta Caddy + App sobre red interna aislada
make local-check  # Verifica /health y /ready en http://127.0.0.1:18084
make local-down   # Detiene contenedores preservando el volumen pd_warehouse
```

Endpoints locales (*loopback* `127.0.0.1`):
- **Portal de estado trilingüe (`ca` / `es` / `en`)**: `http://127.0.0.1:18084/?lang=ca`
- **Readiness / Liveness**: `http://127.0.0.1:18084/ready` · `http://127.0.0.1:18084/health`
- **Métricas Prometheus**: `http://127.0.0.1:18084/metrics`
- **OpenAPI Docs**: `http://127.0.0.1:18084/docs`
