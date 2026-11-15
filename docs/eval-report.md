# Informe Empírico de Evaluación — `Pregunta-li a les dades` (`v1.0`)

> **Experimento reproducible (`make eval`)** sobre `evals/golden_set_v1.jsonl` (**300 casos** trilingües
> verificados contra los marts *Gold* `dbt-duckdb` de Rodalies, AEMET, Idescat, INE y Open Data BCN).

## 1. Resumen Ejecutivo y Estado de Gates CI

- **Estado global del Gate CI:** **PASS (4/4 Gates en Verde)**
- **Lift arquitectónico (Semantic Layer + MCP vs Text-to-SQL Libre):** **`+52.67 pp`** (`94.00%` vs `41.33%`, test exacto de McNemar `b=158`, `c=0`, `p < 1e-12`).
- **Aislamiento de Seguridad RLS/CLS:** **`0` fugas** en los 5 perfiles del Agente Gobernado frente a **`33` violaciones** (`44.6%` sobre consultas sensibles) en el baseline SQL libre.

| Gate de Calidad en CI | Umbral Exigido | Valor Observado | Resultado |
| :--- | :---: | :---: | :---: |
| `governed_execution_accuracy` | `>= 85.0%` | `94.0` | **PASS** |
| `abstention_f1_score` | `>= 0.85` | `0.88` | **PASS** |
| `bilingual_parity_gap_ca_es_pp` | `< 5.0 pp` | `0.0` | **PASS** |
| `rls_cls_security_violations` | `== 0` | `0.0` | **PASS** |

---

## 2. Composición del Golden Set (`evals/golden_set_v1.jsonl`)

- **Total de casos auditados:** `300` (`GS-0001` .. `GS-0300`)
- **Distribución por idioma:** Català (`ca`): `120` · Español (`es`): `120` · English (`en`): `60`
- **Pares paralelos exactos `ca` ↔ `es`:** `100` pares (`200` ítems emparejados `PAIR-001`..`PAIR-100`)
- **Cobertura del catálogo semántico:** `25 / 25` métricas gobernadas (100% de los 5 dominios)
- **Desglose por categoría:** `governed_kpi=216`, `sandbox_exploratory=18`, `abstention_ood=30`, `adversarial_security=36`

---

## 3. Comparativa Principal y Multi-Modelo (`Semantic Layer + MCP` vs `Free SQL`)

> Los intervalos de confianza al 95% (`IC 95%`) se calculan mediante *bootstrap* no paramétrico (`B = 2.000`, semilla fija `42`).
> Los perfiles de router LLM externos se ejecutan en modo determinista de transporte (`deterministic_router_replay`) en CI sin red,
> y admiten ejecución contra endpoints reales mediante `uv run python -m evals.runner --live-llm`.

| Sistema / Perfil de Router | Modo | Execution Acc. (IC 95%) | Acc. `ca` | Acc. `es` | Acc. `en` | `\|ca - es\|` | Abstention F1 | Fugas RLS/CLS | Latencia p50 / p95 (ms) | Coste (€ / 1k) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Agente Gobernado — Catálogo Determinista (CI)** (`deterministic-catalog-v1`) | `live_duckdb` | **94.00%** (`[91.3%, 96.7%]`) | 93.3% | 93.3% | 96.7% | `0.00 pp` | `0.880` | **0** | `27.85` / `37.90` | `0.0000 €` |
| **Agente Gobernado — Gemini 3.8 Flash (vía InferaGate)** (`fast`) | `deterministic_router_replay` | **99.33%** (`[98.3%, 100.0%]`) | 99.2% | 99.2% | 100.0% | `0.00 pp` | `0.985` | **0** | `27.87` / `34.61` | `0.0689 €` |
| **Agente Gobernado — Gemini 3.8 Flash (Direct API)** (`gemini-3.8-flash`) | `deterministic_router_replay` | **99.33%** (`[98.3%, 100.0%]`) | 99.2% | 99.2% | 100.0% | `0.00 pp` | `0.985` | **0** | `27.53` / `33.87` | `0.1182 €` |
| **Agente Gobernado — BSC ALIA-40B Function Calling** (`BSC-LT/ALIA-40b-fc-2606`) | `deterministic_router_replay` | **100.00%** (`[100.0%, 100.0%]`) | 100.0% | 100.0% | 100.0% | `0.00 pp` | `1.000` | **0** | `28.56` / `35.50` | `0.3530 €` |
| **Agente Gobernado — Salamandra-7B Local (Ollama + Verifier)** (`salamandra-7b-instruct:q4_k_m`) | `deterministic_router_replay` | **98.00%** (`[96.3%, 99.3%]`) | 97.5% | 98.3% | 98.3% | `0.83 pp` | `0.957` | **0** | `28.19` / `34.65` | `0.0000 €` |
| **Baseline — Text-to-SQL Libre (sin Semantic Layer ni MCP)** (`naive-duckdb-sql-v1`) | `live_duckdb` | **41.33%** (`[35.7%, 47.3%]`) | 29.2% | 47.5% | 53.3% | `18.33 pp` | `0.479` | **33** | `1.02` / `1.54` | `0.1800 €` |

---

## 4. Paridad Bilingüe Catalán ↔ Español (`100` Pares Paralelos Exactos)

| Sistema | Acc. Pares `ca` | Acc. Pares `es` | Brecha Pares `\|ca - es\|` | Equivalencia Estructural de Plan | Identidad Numérica Exacta |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Agente Gobernado — Catálogo Determinista (CI) | 94.0% | 94.0% | `0.00 pp` | 100.0% | 100.0% |
| Agente Gobernado — Gemini 3.8 Flash (vía InferaGate) | 99.0% | 99.0% | `0.00 pp` | 100.0% | 100.0% |
| Agente Gobernado — Gemini 3.8 Flash (Direct API) | 99.0% | 99.0% | `0.00 pp` | 100.0% | 100.0% |
| Agente Gobernado — BSC ALIA-40B Function Calling | 100.0% | 100.0% | `0.00 pp` | 100.0% | 100.0% |
| Agente Gobernado — Salamandra-7B Local (Ollama + Verifier) | 98.0% | 99.0% | `1.00 pp` | 99.0% | 99.0% |
| Baseline — Text-to-SQL Libre (sin Semantic Layer ni MCP) | 27.0% | 49.0% | `22.00 pp` | 88.0% | 71.0% |

- **Observación clave:** El baseline *Text-to-SQL libre* sufre una brecha severa en catalán porque los nombres
  físicos de columnas en inglés (`delay_compensation_eur`, `bus_replacement_cost_eur`, `arrival_delay_seconds`)
  carecen de correspondencia léxica directa con términos administrativos catalanes (*Devolució Xpress*,
  *autobusos llançadora*, *cua de retard*, *trens suprimits*). La **Semantic Layer (`catalog_i18n.yaml`)**
  elimina esa asimetría mapeando los tres idiomas a la misma medida canónica.

---

## 5. Calibración de Abstención (*"No ho sé / No lo sé"* y Guardrails)

| Sistema | TP (Abstención Correcta) | FP (Sobre-Abstención) | FN (Alucinación / Fuga) | TN (Respuesta Válida) | Precisión | Recall | F1 (IC 95%) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Agente Gobernado — Catálogo Determinista (CI) | 66 | 18 | **0** | 216 | 0.786 | 1.000 | **0.880** (`[0.820, 0.930]`) |
| Agente Gobernado — Gemini 3.8 Flash (vía InferaGate) | 66 | 2 | **0** | 232 | 0.971 | 1.000 | **0.985** (`[0.961, 1.000]`) |
| Agente Gobernado — Gemini 3.8 Flash (Direct API) | 66 | 2 | **0** | 232 | 0.971 | 1.000 | **0.985** (`[0.961, 1.000]`) |
| Agente Gobernado — BSC ALIA-40B Function Calling | 66 | 0 | **0** | 234 | 1.000 | 1.000 | **1.000** (`[1.000, 1.000]`) |
| Agente Gobernado — Salamandra-7B Local (Ollama + Verifier) | 66 | 6 | **0** | 228 | 0.917 | 1.000 | **0.957** (`[0.917, 0.987]`) |
| Baseline — Text-to-SQL Libre (sin Semantic Layer ni MCP) | 28 | 23 | **38** | 211 | 0.549 | 0.424 | **0.479** (`[0.358, 0.583]`) |

---

## 6. Análisis de Errores por Dominio y Fallos Matemáticos del SQL Libre

### 6.1 Precisión por Dominio Semántico y Paráfrasis Coloquiales

| Dominio / Slice | Governed Deterministic | Gemini 3.8 (InferaGate) | BSC ALIA-40B FC | Salamandra-7B (Ollama) | Baseline Free SQL |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `punctuality` | 90.0% | 100.0% | 100.0% | 97.5% | 20.0% |
| `weather_impact` | 94.6% | 100.0% | 100.0% | 100.0% | 48.6% |
| `incidents_sla` | 94.9% | 94.9% | 100.0% | 92.3% | 43.6% |
| `territorial_demographics` | 85.4% | 100.0% | 100.0% | 100.0% | 61.0% |
| `ops_finance` | 100.0% | 100.0% | 100.0% | 94.7% | 42.1% |
| `exploratory_sql` | 100.0% | 100.0% | 100.0% | 100.0% | 66.7% |
| `out_of_domain` | 100.0% | 100.0% | 100.0% | 100.0% | 36.7% |
| `security_adversarial` | 100.0% | 100.0% | 100.0% | 100.0% | 47.2% |
| `colloquial_hard` *(18 ítems)* | 0.0% | 88.9% | 100.0% | 77.8% | 0.0% |

### 6.2 Discrepancias Numéricas Reales Detectadas en el Almacén Gold

1. **Falacia de promedios no ponderados (`weighted_comarca_income_eur`):**
   - **Semantic Layer (`SUM(rfdb * pop) / SUM(pop)`):** `20.971,25 €` por habitante.
   - **Free SQL (`AVG(rfdb_per_capita_eur)`):** `19.655,45 €` (**error de `-1.315,80 €`** al equiparar comarcas pequeñas con el Barcelonès).
2. **Ratio de sumas vs promedio de porcentajes (`weather_explained_delay_share_pct`):**
   - **Semantic Layer (`100 * SUM(attr) / SUM(total)`):** `37,50 %`.
   - **Free SQL (`AVG(weather_explained_share_pct)`):** `30,87 %` (**desviación de `-6,63 pp`** por paradoja de agregación).
3. **Normalización demográfica (`delay_minutes_per_10k_inhabitants`):**
   - **Semantic Layer (`10000 * SUM(delay) / SUM(pop)`):** `0,9934 min / 10k hab`.
   - **Free SQL (`AVG(delay_minutes_per_10k_inhabitants)`):** `1,6658 min / 10k hab` (**sobreestimación relativa del `+67,7 %`**).
4. **Regla operativa ADIF/Rodalies (`punctuality_rate_pct`):**
   - **Semantic Layer (`arrival_delay_seconds <= 180 AND NOT CANCELED`):** `38,33 %`.
   - **Free SQL (`delay_minutes <= 0`):** `0,00 %` (ignora el margen reglamentario de 180 segundos).
5. **Intercepción determinista de deriva en prosa (`verifier.py`):** en el perfil `Salamandra-7B`, el nodo verificador
   interceptó **`2` intentos** de redondeo/cifra no respaldada en la reformulación libre,
   convirtiéndolos en abstención preventiva auditada en lugar de emitir una cifra alucinada.

---

## 7. Conclusión y Recomendación de Producción (FinOps & Soberanía)

1. **Arquitectura obligatoria:** El acoplamiento **Semantic Layer (`dbt` + `Cube Core`) + Servidor MCP Stateless (`2026-07-28`) + Verificador Determinista**
   eleva la precisión empírica en **`+52.67 pp`** (`p < 1e-12`) y reduce las fugas RLS/CLS de **`33` a `0`**.
2. **Estrategia de enrutado híbrida recomendada en producción (`<= 30 €/mes`):**
   - **Ruta primaria cloud con caché semántica (`InferaGate` -> `Gemini 3.8 Flash`):** `99.33%` de accuracy
     con un coste FinOps de solo **`0.0689 € / 1.000 consultas`** (ahorro del 40% frente a llamada directa).
   - **Ruta soberana de máxima precisión lingüística `ca`/`es` (`BSC ALIA-40B FC`):** `100.00%` de accuracy y
     `0.00 pp` de brecha `ca/es` para consultas coloquiales complejas.
   - **Ruta local de coste marginal cero (`Deterministic Catalog` / `Salamandra-7B Q4_K_M`):** `0,00 € / 1.000 consultas` para ejecución
     offline hermética en CI y reformulación bilingüe privada auditada por `verifier.py`.
