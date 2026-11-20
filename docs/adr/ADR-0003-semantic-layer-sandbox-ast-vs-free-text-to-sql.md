# ADR-0003: Semantic Layer + Sandbox SQL AST frente a Text-to-SQL Libre Directo

- **Estado:** Aceptado
- **Fecha:** 2026-11-15
- **Autores:** Equipo `pregunta-dades`

## Contexto

Los sistemas *Text-to-SQL* libres permiten a un LLM redactar SQL arbitrario directamente contra el esquema físico del almacén de datos. En entornos analíticos reales con múltiples fuentes y dos idiomas oficiales (`ca` / `es`), este enfoque sufre fallos silenciosos: fórmulas de negocio inconsistentes, errores de agregación de ratios/promedios ponderados, asimetría léxica frente a nombres físicos de columnas en inglés y ausencia de control de acceso determinista por fila/columna.

## Opciones Evaluadas

1. **Arquitectura Híbrida Gobernada: Semantic Layer + MCP (camino principal) + Sandbox `DuckDB` `READ_ONLY` validado por AST `sqlglot` (camino exploratorio bajo *scope* `sql:sandbox`) + Verificador determinista (`verifier.py`)** *(Elegida)*
2. **Text-to-SQL libre directo sobre las tablas *Gold* sin Semantic Layer**
3. **Catálogo cerrado sin posibilidad de exploración ad-hoc**

## Decisión

Obligar al agente `LangGraph` a resolver toda consulta de KPI mediante las **25 métricas gobernadas** expuestas por el servidor MCP (`[GOVERNED_METRIC]`), restringiendo la generación de SQL libre exclusivamente a usuarios con *scope* explícito `sql:sandbox` bajo un **sandbox `DuckDB` `READ_ONLY` + validador AST `sqlglot`** (`SELECT`-only, sin acceso externo, vistas RLS y timeout de `2 s`) etiquetado siempre como `[SANDBOX_EXPLORATORY]`, y forzando abstención honesta (`[ABSTAINED]`) fuera de dominio o ante falta de permisos.

## Evidencia Empírica Medida (`evals/golden_set_v1.jsonl`, 300 casos)

Los resultados reproducibles de [`docs/eval-report.md`](../eval-report.md) confirman cuantitativamente esta decisión:

| Dimensión | Agente Gobernado (Determinista / `InferaGate + Gemini 3.8`) | Baseline Text-to-SQL Libre | Diferencia |
| :--- | :---: | :---: | :---: |
| **Execution Accuracy (`300` ítems)** | **`94,00 %`** / **`99,33 %`** | `41,33 %` | **`+52,67 pp`** (`p < 1e-12`, McNemar) |
| **Brecha bilingüe `\|Acc_ca - Acc_es\|`** | **`0,00 pp`** (`0,00 pp` en 100 pares) | `18,33 pp` (`22,00 pp` en pares) | Eliminación total de asimetría catalán |
| **Abstention F1 (*"No ho sé"*)** | **`0,880`** / **`0,985`** | `0,479` | **`0` FN** (cero alucinaciones) vs `38` FN |
| **Violaciones de Seguridad RLS/CLS** | **`0`** | **`33`** | Reducción del `100 %` de fugas |

Errores matemáticos concretos eliminados en el almacén *Gold*:
- **RFDB ponderada (`weighted_comarca_income_eur`)**: `20.971,25 €` (Semantic Layer) vs `19.655,45 €` en Free SQL (`-1.315,80 €` por `AVG` sin ponderar población).
- **Cuota meteorológica (`weather_explained_delay_share_pct`)**: `37,50 %` vs `30,87 %` (`-6,63 pp` por promediar porcentajes).
- **Puntualidad ADIF (`punctuality_rate_pct`)**: `38,33 %` (`<= 180 s AND NOT CANCELED`) vs `0,00 %` (`<= 0 min`).
- **Verificación de prosa (`verifier.py`)**: interceptó **`2`** derivas numéricas en reformulación libre con `Salamandra-7B`, evitando cifras no respaldadas.

## Consecuencias

- **Positivas:** Precisión auditable, paridad `ca`/`es` demostrada, aislamiento RLS/CLS garantizado y flexibilidad controlada para analistas avanzados con `sql:sandbox`.
- **Compromisos aceptados:** Añadir una nueva métrica oficial requiere definirla en `dbt` + `Cube Core` + `catalog_i18n.yaml`, convirtiendo el cambio de negocio en un proceso revisable en PR (lo cual es deseable en gobernanza de datos).
