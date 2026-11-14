(() => {
  "use strict";

  const I18N = {
    ca: {
      title: "Pregunta-li a les dades — Agent analític governat (Semantic Layer + MCP)",
      subtitle:
        "Fase 3 activa: Agent LangGraph governat, verificador numèric determinista, sandbox SQL DuckDB READ_ONLY + AST sqlglot i servidor MCP stateless (2026-07-28).",
      askHeading: "Pregunta en llenguatge natural (Català, Español o English)",
      roleLabel: "Perfil OAuth 2.1 (RBAC / RLS / CLS)",
      placeholder:
        "Ex.: Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja en hora punta del matí?",
      submit: "Consultar amb governança",
      loading: "Verificant consulta...",
      sandboxSummary: "SQL exploratori opcional (requereix scope sql:sandbox)",
      resultHeading: "Resposta Auditada",
      tabData: "Taula de Resultats",
      tabSql: "SQL Compilat + Llinatge dbt",
      tabTrace: "Traça LangGraph",
      noRows: "Cap fila retornada per a aquesta consulta.",
      noLineage: "Sense llinatge semàntic certificat (consulta exploratòria o abstenció).",
      examples: [
        {
          label: "Pluja per línia (Governat)",
          q: "Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja en hora punta del matí?",
          sql: ""
        },
        {
          label: "Devolució Xpress (CLS 403 / Finance)",
          q: "Quina és l'exposició estimada per Devolució Xpress per línia?",
          sql: ""
        },
        {
          label: "Sandbox SQL Alertes (sql:sandbox)",
          q: "Mostra al sandbox SQL els textos d'alerta d'incidències amb més latència de detecció",
          sql: ""
        },
        {
          label: "Fora de domini (Abstenció)",
          q: "Quin serà el preu de les accions a Madrid l'any 2030?",
          sql: ""
        }
      ]
    },
    es: {
      title: "Pregunta-li a les dades — Agente analítico gobernado (Semantic Layer + MCP)",
      subtitle:
        "Fase 3 activa: Agente LangGraph gobernado, verificador numérico determinista, sandbox SQL DuckDB READ_ONLY + AST sqlglot y servidor MCP stateless (2026-07-28).",
      askHeading: "Pregunta en lenguaje natural (Català, Español o English)",
      roleLabel: "Perfil OAuth 2.1 (RBAC / RLS / CLS)",
      placeholder:
        "Ej.: ¿Qué línea de Rodalies tiene más minutos de retraso atribuibles a la lluvia en hora punta de mañana?",
      submit: "Consultar con gobernanza",
      loading: "Verificando consulta...",
      sandboxSummary: "SQL exploratorio opcional (requiere scope sql:sandbox)",
      resultHeading: "Respuesta Auditada",
      tabData: "Tabla de Resultados",
      tabSql: "SQL Compilado + Linaje dbt",
      tabTrace: "Traza LangGraph",
      noRows: "Ninguna fila devuelta para esta consulta.",
      noLineage: "Sin linaje semántico certificado (consulta exploratoria o abstención).",
      examples: [
        {
          label: "Lluvia por línea (Gobernado)",
          q: "¿Qué línea de Rodalies tiene más minutos de retraso atribuibles a la lluvia en hora punta de mañana?",
          sql: ""
        },
        {
          label: "Devolución Xpress (CLS 403 / Finance)",
          q: "¿Cuál es la exposición estimada por Devolución Xpress por línea?",
          sql: ""
        },
        {
          label: "Sandbox SQL Alertas (sql:sandbox)",
          q: "Muestra en el sandbox SQL el texto literal de las alertas con mayor latencia de detección",
          sql: ""
        },
        {
          label: "Fuera de dominio (Abstención)",
          q: "¿Cuál será el precio de las acciones en Madrid en el año 2030?",
          sql: ""
        }
      ]
    },
    en: {
      title: "Pregunta-li a les dades — Governed Analytical Agent (Semantic Layer + MCP)",
      subtitle:
        "Phase 3 active: Governed LangGraph agent, deterministic numeric verifier, DuckDB READ_ONLY + sqlglot AST SQL sandbox, and stateless MCP server (2026-07-28).",
      askHeading: "Ask in natural language (Català, Español, or English)",
      roleLabel: "OAuth 2.1 Persona (RBAC / RLS / CLS)",
      placeholder:
        "E.g.: Which Rodalies line has the most delay minutes attributable to rain during the morning peak?",
      submit: "Query with governance",
      loading: "Verifying query...",
      sandboxSummary: "Optional exploratory SQL (requires sql:sandbox scope)",
      resultHeading: "Audited Answer",
      tabData: "Result Rows",
      tabSql: "Compiled SQL + dbt Lineage",
      tabTrace: "LangGraph Trace",
      noRows: "No rows returned for this query.",
      noLineage: "No certified semantic lineage (exploratory query or abstention).",
      examples: [
        {
          label: "Rain delay by line (Governed)",
          q: "Which Rodalies line has the most delay minutes attributable to rain during the morning peak?",
          sql: ""
        },
        {
          label: "Refund exposure (CLS 403 / Finance)",
          q: "What is the estimated delay refund compensation exposure by line?",
          sql: ""
        },
        {
          label: "SQL Sandbox Alerts (sql:sandbox)",
          q: "Show raw alert descriptions in the exploratory SQL sandbox ordered by detection latency",
          sql: ""
        },
        {
          label: "Out-of-domain (Abstention)",
          q: "What will stock prices in Madrid be in 2030?",
          sql: ""
        }
      ]
    }
  };

  const htmlRoot = document.documentElement;
  const bodyEl = document.body;
  let currentLang = bodyEl.getAttribute("data-initial-locale") || htmlRoot.getAttribute("lang") || "ca";
  if (!I18N[currentLang]) currentLang = "ca";
  const devIssuerEnabled = bodyEl.getAttribute("data-dev-issuer") === "true";
  const tokenCache = {};

  const elTitle = document.getElementById("ui-title");
  const elSubtitle = document.getElementById("ui-subtitle");
  const elAskHeading = document.getElementById("ask-heading");
  const elRoleLabel = document.getElementById("role-label");
  const elRoleSelect = document.getElementById("role-select");
  const elClaims = document.getElementById("active-claims");
  const elQuestion = document.getElementById("question-input");
  const elSandboxSql = document.getElementById("sandbox-sql-input");
  const elSandboxSummary = document.getElementById("sandbox-summary");
  const elChips = document.getElementById("example-chips");
  const elCatalogSummary = document.getElementById("catalog-summary");
  const elSubmit = document.getElementById("ask-submit");
  const elForm = document.getElementById("ask-form");

  const elAnswerSection = document.getElementById("answer-section");
  const elResultHeading = document.getElementById("result-heading");
  const elAnswerBadge = document.getElementById("answer-badge");
  const elAnswerNarrative = document.getElementById("answer-narrative");
  const elVerdictPills = document.getElementById("verdict-pills");
  const elRowsContainer = document.getElementById("rows-container");
  const elSqlBox = document.getElementById("compiled-sql-box");
  const elLineageList = document.getElementById("lineage-list");
  const elStepsList = document.getElementById("steps-list");
  const elTelemetry = document.getElementById("telemetry-footer");

  async function resolveBearerToken(role) {
    if (!devIssuerEnabled) return null;
    if (tokenCache[role]) return tokenCache[role];
    const resp = await fetch("/oauth/demo-token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, ttl_seconds: 3600 })
    });
    if (!resp.ok) return null;
    const data = await resp.json();
    tokenCache[role] = data;
    return data;
  }

  async function refreshPersonaMetadata() {
    const role = elRoleSelect.value;
    const tokenInfo = await resolveBearerToken(role);
    const headers = { "Accept-Language": currentLang };
    if (tokenInfo && tokenInfo.access_token) {
      headers["Authorization"] = `Bearer ${tokenInfo.access_token}`;
    }
    if (tokenInfo) {
      elClaims.textContent = "";
      const prefix = document.createTextNode("OAuth 2.1 RS256 JWT · scopes: ");
      const sc = document.createElement("code");
      sc.textContent = tokenInfo.scope;
      const mid = document.createTextNode(" · RLS: ");
      const rg = document.createElement("code");
      rg.textContent = (tokenInfo.allowed_regions || []).join(", ");
      elClaims.append(prefix, sc, mid, rg);
    }
    const url = `/api/v1/catalog?role=${encodeURIComponent(role)}&lang=${encodeURIComponent(currentLang)}`;
    const catResp = await fetch(url, { headers });
    if (catResp.ok) {
      const cat = await catResp.json();
      elCatalogSummary.textContent = `${cat.visible_metrics_count} KPIs visibles · catalog v=${cat.catalog_version}`;
    }
  }

  function renderLocale() {
    const copy = I18N[currentLang];
    htmlRoot.setAttribute("lang", currentLang);
    elTitle.textContent = copy.title;
    elSubtitle.textContent = copy.subtitle;
    elAskHeading.textContent = copy.askHeading;
    elRoleLabel.textContent = copy.roleLabel;
    elQuestion.setAttribute("placeholder", copy.placeholder);
    elSubmit.textContent = copy.submit;
    elSandboxSummary.textContent = copy.sandboxSummary;
    elResultHeading.textContent = copy.resultHeading;
    document.getElementById("tab-data").textContent = copy.tabData;
    document.getElementById("tab-sql").textContent = copy.tabSql;
    document.getElementById("tab-trace").textContent = copy.tabTrace;

    document.querySelectorAll("[data-lang-switch]").forEach((link) => {
      link.classList.toggle("active-lang", link.getAttribute("data-lang-switch") === currentLang);
    });

    elChips.textContent = "";
    copy.examples.forEach((ex) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip";
      btn.textContent = ex.label;
      btn.addEventListener("click", () => {
        elQuestion.value = ex.q;
        elSandboxSql.value = ex.sql || "";
      });
      elChips.appendChild(btn);
    });
  }

  function makePill(text, ok) {
    const span = document.createElement("span");
    span.className = ok ? "pill-ok" : "pill-warn";
    span.textContent = text;
    return span;
  }

  function renderTable(rows, emptyMsg) {
    elRowsContainer.textContent = "";
    if (!rows || rows.length === 0) {
      const p = document.createElement("p");
      p.textContent = emptyMsg;
      elRowsContainer.appendChild(p);
      return;
    }
    const cols = Object.keys(rows[0]);
    const table = document.createElement("table");
    const thead = document.createElement("thead");
    const trHead = document.createElement("tr");
    cols.forEach((c) => {
      const th = document.createElement("th");
      th.textContent = c;
      trHead.appendChild(th);
    });
    thead.appendChild(trHead);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    rows.forEach((r) => {
      const tr = document.createElement("tr");
      cols.forEach((c) => {
        const td = document.createElement("td");
        const val = r[c];
        td.textContent = val === null || val === undefined ? "" : String(val);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    elRowsContainer.appendChild(table);
  }

  function renderAnswer(data, httpStatus) {
    const copy = I18N[currentLang];
    elAnswerSection.classList.remove("hidden");
    const badge = data.badge || "ABSTAINED";
    elAnswerBadge.className = `badge badge-${badge}`;
    elAnswerBadge.textContent = httpStatus >= 400 ? `${badge} · HTTP ${httpStatus}` : badge;
    elAnswerNarrative.textContent = data.answer_text || "";

    elVerdictPills.textContent = "";
    const v = data.verification || {};
    elVerdictPills.appendChild(makePill(`Verifier: ${v.passed ? "PASS" : "BLOCKED"}`, Boolean(v.passed)));
    elVerdictPills.appendChild(makePill(`Bounds: ${v.bounds_verified ? "OK" : "FAIL"}`, Boolean(v.bounds_verified)));
    if (badge === "GOVERNED_METRIC") {
      elVerdictPills.appendChild(makePill(`SQL: ${v.sql_attached ? "OK" : "MISSING"}`, Boolean(v.sql_attached)));
      elVerdictPills.appendChild(
        makePill(`dbt Lineage: ${v.lineage_attached ? "OK" : "MISSING"}`, Boolean(v.lineage_attached))
      );
    }
    if (v.prompt_injection_neutralized) {
      elVerdictPills.appendChild(makePill("Indirect Prompt Injection Neutralized", false));
    }

    renderTable(data.rows || [], copy.noRows);
    elSqlBox.textContent = data.compiled_sql || "-- (none)";

    elLineageList.textContent = "";
    const lineages = data.lineage || [];
    if (lineages.length === 0) {
      const li = document.createElement("li");
      li.textContent = copy.noLineage;
      elLineageList.appendChild(li);
    } else {
      lineages.forEach((graph) => {
        (graph.nodes || []).forEach((node) => {
          const li = document.createElement("li");
          const kind = document.createElement("code");
          kind.textContent = node.kind;
          const strong = document.createElement("strong");
          strong.textContent = ` ${node.name} `;
          const desc = document.createTextNode(`— ${node.description}`);
          li.append(kind, strong, desc);
          if (node.license) {
            const lic = document.createElement("code");
            lic.style.marginLeft = "0.4rem";
            lic.textContent = node.license;
            li.appendChild(lic);
          }
          elLineageList.appendChild(li);
        });
      });
    }

    elStepsList.textContent = "";
    (data.steps || []).forEach((st) => {
      const li = document.createElement("li");
      const nodeCode = document.createElement("code");
      nodeCode.textContent = st.node;
      const info = document.createTextNode(` [${st.status}] · ${st.latency_ms} ms — ${st.detail}`);
      li.append(nodeCode, info);
      elStepsList.appendChild(li);
    });

    elTelemetry.textContent = "";
    [
      `Locale: ${data.locale}`,
      `Latency: ${data.total_latency_ms} ms`,
      `Est. Cost: €${Number(data.estimated_cost_eur || 0).toFixed(6)}`,
      `Replica: ${data.replica || "-"}`,
      `Trace: ${data.trace_id || "-"}`
    ].forEach((item) => {
      const span = document.createElement("span");
      span.textContent = item;
      elTelemetry.appendChild(span);
    });
  }

  function buildW3CTraceparent() {
    const bytes = new Uint8Array(24);
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(bytes);
    } else {
      for (let i = 0; i < bytes.length; i += 1) {
        bytes[i] = Math.floor(Math.random() * 256);
      }
    }
    if (bytes.slice(0, 16).every((b) => b === 0)) bytes[0] = 1;
    if (bytes.slice(16, 24).every((b) => b === 0)) bytes[16] = 1;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `00-${hex.slice(0, 32)}-${hex.slice(32, 48)}-01`;
  }

  document.querySelectorAll("[data-lang-switch]").forEach((link) => {
    link.addEventListener("click", (ev) => {
      ev.preventDefault();
      const targetLang = link.getAttribute("data-lang-switch");
      if (targetLang && I18N[targetLang]) {
        currentLang = targetLang;
        window.history.replaceState({}, "", `/?lang=${targetLang}`);
        renderLocale();
        refreshPersonaMetadata();
      }
    });
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-tab-target");
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      const panel = document.getElementById(targetId);
      if (panel) panel.classList.add("active");
    });
  });

  elRoleSelect.addEventListener("change", () => {
    refreshPersonaMetadata();
  });

  elForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const copy = I18N[currentLang];
    const question = elQuestion.value.trim();
    if (!question) return;

    elSubmit.disabled = true;
    elSubmit.textContent = copy.loading;
    try {
      const role = elRoleSelect.value;
      const tokenInfo = await resolveBearerToken(role);
      const headers = {
        "Content-Type": "application/json",
        "Accept-Language": currentLang,
        "traceparent": buildW3CTraceparent()
      };
      if (tokenInfo && tokenInfo.access_token) {
        headers["Authorization"] = `Bearer ${tokenInfo.access_token}`;
      }
      const payload = {
        question,
        role,
        sandbox_sql: elSandboxSql.value.trim() || null
      };
      const resp = await fetch("/api/v1/ask", {
        method: "POST",
        headers,
        body: JSON.stringify(payload)
      });
      const data = await resp.json();
      renderAnswer(data, resp.status);
    } finally {
      elSubmit.disabled = false;
      elSubmit.textContent = copy.submit;
    }
  });

  renderLocale();
  refreshPersonaMetadata();
})();
