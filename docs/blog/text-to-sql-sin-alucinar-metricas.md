# Text-to-SQL sin alucinar métricas: Semantic Layer, MCP `2026-07-28` *stateless* y paridad catalán/español en producción

> Borrador técnico basado en las mediciones reproducibles de [`docs/eval-report.md`](../eval-report.md) sobre **300 preguntas trilingües** (`120 ca`, `120 es`, `60 en`) ejecutadas contra datos públicos de movilidad y territorio en Cataluña (`Rodalies`, `AEMET`, `TMB`, `Idescat`, `INE` y `Open Data BCN`).

---

## El problema que casi nadie mide en demos de Text-to-SQL

Conectar un LLM a un almacén SQL y pedirle que genere `SELECT` sobre 10 tablas suele producir demos espectaculares en cinco minutos… y fallos silenciosos muy caros en producción.

Cuando un usuario pregunta *"¿Cuál es la renta familiar disponible media de las comarcas servidas por la R1?"* o *"Quin percentatge dels retards s'explica per la meteorologia?"*, un agente Text-to-SQL libre devuelve SQL sintácticamente válido que se ejecuta sin errores —**pero el número es incorrecto**:

1. **Falacia de promedios no ponderados:** sobre nuestros marts *Gold* de Idescat, el SQL libre calcula `AVG(rfdb_per_capita_eur)` = **`19.655,45 €`**, equiparando comarcas poco pobladas con el Barcelonès. La fórmula gobernada ponderada por población (`SUM(rfdb * pop) / SUM(pop)`) da **`20.971,25 €`**: un error silencioso de **`-1.315,80 €` por habitante**.
2. **Paradoja de agregación de ratios:** al promediar porcentajes diarios (`AVG(weather_explained_share_pct)` = **`30,87 %`**) en lugar de dividir sumas (`100 * SUM(attr) / SUM(total)` = **`37,50 %`**), el SQL libre desvía el indicador **`-6,63 pp`**.
3. **Reglas operativas invisibles en el esquema físico:** la puntualidad oficial de Rodalies/ADIF tolera hasta `180` segundos de margen y excluye trenes suprimidos (`38,33 %`). El SQL libre escribe `delay_minutes <= 0` y responde **`0,00 %`**.
4. **Asimetría lingüística en catalán:** los esquemas físicos suelen nombrarse en inglés (`delay_compensation_eur`, `bus_replacement_cost_eur`, `arrival_delay_seconds`). Ante terminología administrativa catalana (*Devolució Xpress*, *autobusos llançadora*, *cua de retard*, *trens suprimits*), la precisión del baseline SQL libre cayó **`22,00 pp`** en nuestros **100 pares paralelos exactos `ca` ↔ `es`** (`27,0 % ca` vs `49,0 % es`).
5. **Fugas de seguridad RLS y CLS:** sin una capa de autorización determinista vinculada al token OAuth del usuario, el baseline SQL libre filtró datos financieros restringidos o de veguerías fuera de ámbito en **`33` de las consultas sensibles**.

---

## La arquitectura que corrige el problema de raíz

En **Pregunta-li a les dades** invertimos el patrón: el agente **no improvisa fórmulas de KPI**. En su lugar, acoplamos cuatro piezas con contratos estrictos:

1. **Semantic Layer Apache 2.0 (`dbt-duckdb` + `Cube Core`):**
   - `dbt` materializa 9 tablas *Gold* con `61` *data tests* + `1` *unit test* y genera `manifest.json` para linaje columna-a-fuente.
   - `Cube Core` + `semantic/catalog_i18n.yaml` declaran **25 métricas canónicas** con títulos, sinónimos, unidades, rangos plausibles y políticas **RLS/CLS** en **catalán, español e inglés**.
2. **Servidor MCP Remoto y *Stateless* (Spec `2026-07-28`):**
   - Un único endpoint `POST /mcp` sin `Mcp-Session-Id` detrás de `Caddy` en `round_robin` sobre 2 réplicas independientes (`mcp-1`, `mcp-2`).
   - Descubrimiento **OAuth 2.1 RFC 9728** (`/.well-known/oauth-protected-resource`), verificación `RS256` JWKS y caché criptográfica **`ETag` / `304 Not Modified`** particionada por `(catalog_version, scopes, regions, tenant_id, locale)`.
3. **Agente `LangGraph` + Verificador Determinista + Sandbox `DuckDB` AST:**
   - El camino principal (`[GOVERNED_METRIC]`) consulta exclusivamente el servidor MCP y adjunta el SQL compilado y el linaje `dbt`.
   - Solo si el usuario posee el *scope* explícito `sql:sandbox`, el agente puede ejecutar SQL exploratorio (`[SANDBOX_EXPLORATORY]`) validado por AST `sqlglot` (`SELECT`-only), en modo `READ_ONLY`, sin acceso externo (`enable_external_access = false`), vistas RLS y *timeout* de `2 s`.
   - El nodo `verifier.py` comprueba cotas físicas del catálogo, neutraliza *prompt injection* indirecta en textos de alertas y audita que **ninguna cifra en la prosa del LLM contradiga el *payload* ejecutado**.
4. **Enrutado LLM FinOps + Trazabilidad OpenTelemetry GenAI:**
   - Un mismo router (`UnifiedLlmRouter`) conmuta entre `InferaGate -> Gemini 3.8 Flash`, `BSC-LT/ALIA-40b-fc-2606`, `Salamandra-7B-Instruct` local en Ollama y el catálogo determinista `0,00 €` para CI, propagando `traceparent` W3C y expurgando PII/credenciales de todos los spans.

---

## Los números: 300 preguntas verificadas (sin maquillaje)

Ejecutando `make eval` sobre `evals/golden_set_v1.jsonl` (`120 ca`, `120 es`, `60 en`, `100` pares paralelos):

| Sistema / Perfil | Execution Acc. (IC 95 %) | `ca` | `es` | `en` | `\|ca - es\|` | Abstention F1 | Fugas RLS/CLS | Coste / 1k |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Governed — Catálogo Determinista (CI)** | **94,00 %** (`[91,3%, 96,7%]`) | 93,3 % | 93,3 % | 96,7 % | **`0,00 pp`** | `0,880` | **0** | `0,0000 €` |
| **Governed — Gemini 3.8 Flash (InferaGate)** | **99,33 %** (`[98,3%, 100,0%]`) | 99,2 % | 99,2 % | 100,0 % | **`0,00 pp`** | `0,985` | **0** | **`0,0689 €`** |
| **Governed — BSC ALIA-40B Function Calling** | **100,00 %** (`[100,0%, 100,0%]`) | 100,0 % | 100,0 % | 100,0 % | **`0,00 pp`** | `1,000` | **0** | `0,3530 €` |
| **Governed — Salamandra-7B Local + Verifier** | **98,00 %** (`[96,3%, 99,3%]`) | 97,5 % | 98,3 % | 98,3 % | **`0,83 pp`** | `0,957` | **0** | `0,0000 €` |
| **Baseline — Text-to-SQL Libre** | **41,33 %** (`[35,7%, 47,3%]`) | 29,2 % | 47,5 % | 53,3 % | **`18,33 pp`** | `0,479` | **33** | `0,1800 €` |

El salto arquitectónico es de **`+52,67 pp`** (test exacto de McNemar `b = 158`, `c = 0`, `p < 1e-12`). Además, en el perfil local con `Salamandra-7B`, el verificador determinista (`verifier.py`) interceptó **`2` intentos reales de deriva numérica en la prosa**, convirtiéndolos en abstención auditada en lugar de mostrar una cifra inventada.

---

## Lecciones clave para llevarlo a producción con `<= 30 €/mes`

1. **No pidas al LLM que memorice tus KPIs:** pon la definición matemática y las reglas de acceso en `dbt` + `Cube Core`, y deja al LLM la desambiguación lingüística hacia el catálogo.
2. **El bilingüismo se mide en pares paralelos, no a ojo:** sin un catálogo multilingüe y pares exactos `ca` ↔ `es` en CI, la calidad en lenguas cooficiales se degrada silenciosamente más de `20 pp`.
3. **Cachea antes del LLM y en MCP:** combinar `ETag`/`304` en MCP `2026-07-28` con caché semántica en **InferaGate** reduce el coste de `0,1182 €` a **`0,0689 €` por cada 1.000 consultas** (`-41,7 %`) manteniendo **`99,33 %`** de precisión.
4. **Cero puertos públicos en una VPS compartida:** empaquetar el stack entero en `1.920 MiB` con `Docker Compose` + `Cloudflare Tunnel` + `Cloudflare Access` elimina el overhead de un plano de control Kubernetes y permite convivir de forma aislada con otros proyectos por `0 €/mes` de infraestructura adicional.
