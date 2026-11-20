# ADR-0001: Semantic Layer con `dbt-duckdb` + `Cube Core` (Apache 2.0) frente a `dbt MetricFlow`

- **Estado:** Aceptado
- **Fecha:** 2026-11-13
- **Autores:** Equipo `pregunta-dades`

## Contexto

El objetivo principal de **Pregunta-li a les dades** es erradicar la alucinación de definiciones de negocio (fórmulas de puntualidad ADIF, promedios ponderados de renta RFDB, atribución meteorológica y exposición financiera) mediante una **capa semántica gobernada** que compile SQL determinista, aplique seguridad por fila y columna (**RLS/CLS**) a partir de claims OAuth 2.1, y sea desplegable en un entorno *self-hosted* con licencia abierta permisiva y huella de memoria acotada (`<= 2.20 GiB`).

## Opciones Evaluadas

1. **`dbt-core` + `dbt-duckdb` + `Cube Core` (Apache 2.0)** *(Elegida)*
2. **`dbt-metricflow`** (BSL 1.1)
3. **Consultas SQL embebidas en Python sin motor semántico declarativo**

## Decisión

Adoptar **`dbt-duckdb`** para la materialización *Gold*, tests de calidad (`61` *data tests* + `1` *unit test*) y linaje (`manifest.json`), combinado con **`Cube Core` (`cubejs/cube:v1.2.26`)** sobre los ficheros Parquet *Gold* como motor semántico declarativo de las **25 métricas gobernadas**, complementado por el catálogo trilingüe [`semantic/catalog_i18n.yaml`](../../semantic/catalog_i18n.yaml) y un adaptador directo `DuckDbSemanticAdapter` con idéntica semántica para CI hermética sin contenedores.

## Justificación

- **Licencia y soberanía:** `Cube Core` es **Apache 2.0** sin restricciones de uso en servicios alojados; `dbt-metricflow` usa licencia **BSL 1.1**, incompatible con un producto *open-core* libre de restricciones comerciales.
- **Ecosistema Python 3.12 moderno:** `dbt-metricflow` arrastraba restricciones de versiones incompatibles con `mcp>=2.3` y `pydantic>=2.14`. Desacoplar `Cube Core` como contenedor dedicado (`512 MiB`) elimina conflictos de dependencias Python.
- **RLS y CLS nativos por `securityContext`:** `semantic/cube.js` permite inyectar `allowed_regions` y `scopes` en `queryRewrite`, aplicando una segunda barrera defensiva independiente del código Python.
- **Sin bloqueos DuckDB:** Exportar los 9 marts *Gold* a `warehouse/gold_parquet/*.parquet` permite lecturas concurrentes sin contención de *write-locks* entre `Cube Core`, el agente y el sandbox exploratorio.

## Consecuencias

- **Positivas:** Compilación SQL transparente, doble defensa RLS/CLS, cero conflictos de dependencias Python y linaje columna-a-fuente directo desde `dbt/target/manifest.json`.
- **Compromisos aceptados:** Mantener sincronizados los esquemas declarativos de `semantic/model/cubes/` y `semantic/catalog_i18n.yaml` (mitigado por la suite `tests/integration/test_semantic_and_lineage.py` que verifica las 25 métricas en cada PR).
