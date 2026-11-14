"""Trilingual (ca/es/en) interactive analytical workspace HTML and strict-CSP JavaScript."""

from __future__ import annotations

import html
from pathlib import Path

from pregunta_dades.domain.models import Locale, LocalizedText, SystemHealthReport

WORKSPACE_APP_JS = Path(__file__).with_name("workspace.js").read_text(encoding="utf-8")

PAGE_TITLE = LocalizedText(
    ca="Pregunta-li a les dades — Agent analític governat (Semantic Layer + MCP)",
    es="Pregunta-li a les dades — Agente analítico gobernado (Semantic Layer + MCP)",
    en="Pregunta-li a les dades — Governed Analytical Agent (Semantic Layer + MCP)",
)

PAGE_SUBTITLE = LocalizedText(
    ca=(
        "Fase 3 activa: Agent LangGraph governat, verificador numèric determinista, "
        "sandbox SQL DuckDB READ_ONLY + AST sqlglot i servidor MCP stateless (2026-07-28)."
    ),
    es=(
        "Fase 3 activa: Agente LangGraph gobernado, verificador numérico determinista, "
        "sandbox SQL DuckDB READ_ONLY + AST sqlglot y servidor MCP stateless (2026-07-28)."
    ),
    en=(
        "Phase 3 active: Governed LangGraph agent, deterministic numeric verifier, "
        "DuckDB READ_ONLY + sqlglot AST SQL sandbox, and stateless MCP server (2026-07-28)."
    ),
)

_ASK_LABEL = LocalizedText(
    ca="Pregunta en llenguatge natural (Català, Español o English)",
    es="Pregunta en lenguaje natural (Català, Español o English)",
    en="Ask in natural language (Català, Español, or English)",
)

_PLACEHOLDER = LocalizedText(
    ca="Ex.: Quina línia de Rodalies té més minuts de retard atribuïbles a la pluja?",
    es="Ej.: ¿Qué línea de Rodalies tiene más minutos de retraso atribuibles a la lluvia?",
    en="E.g.: Which Rodalies line has the most delay minutes attributable to rain?",
)

_BUTTON_TEXT = LocalizedText(
    ca="Consultar amb governança",
    es="Consultar con gobernanza",
    en="Query with governance",
)

_ROLE_LABEL = LocalizedText(
    ca="Perfil OAuth 2.1 (RBAC / RLS / CLS)",
    es="Perfil OAuth 2.1 (RBAC / RLS / CLS)",
    en="OAuth 2.1 Persona (RBAC / RLS / CLS)",
)


def render_workspace_html(
    *,
    locale: Locale,
    report: SystemHealthReport,
    replica_id: str,
    dev_issuer_enabled: bool,
) -> str:
    """Render the server-side accessible HTML shell hydrated by `/ui/app.js` under strict CSP."""
    title = html.escape(PAGE_TITLE.for_locale(locale))
    subtitle = html.escape(PAGE_SUBTITLE.for_locale(locale))
    ask_label = html.escape(_ASK_LABEL.for_locale(locale))
    placeholder = html.escape(_PLACEHOLDER.for_locale(locale))
    btn_text = html.escape(_BUTTON_TEXT.for_locale(locale))
    role_label = html.escape(_ROLE_LABEL.for_locale(locale))
    status_badge = "READY" if report.ready else "DEGRADED"

    rows_html = "".join(
        f"<tr><td><code>{html.escape(c.name)}</code></td>"
        f"<td>{'OK' if c.healthy else 'FAIL'}</td>"
        f"<td>{c.latency_ms:.2f} ms</td>"
        f"<td>{html.escape(c.detail)}</td></tr>"
        for c in report.components
    )

    dev_flag = "true" if dev_issuer_enabled else "false"
    sandbox_ph = (
        "SELECT line_id, COUNT(*) AS alerts FROM fct_incident_detection_sla "
        "GROUP BY line_id ORDER BY alerts DESC"
    )
    return (
        f'<!doctype html>\n<html lang="{locale.value}">\n'
        f"<head>\n"
        f'  <meta charset="utf-8">\n'
        f'  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{title}</title>\n"
        f"  <style>\n"
        "    :root {\n"
        "      --bg: #f8fafc; --surface: #ffffff; --border: #e2e8f0; --text: #0f172a;\n"
        "      --muted: #475569; --primary: #0f4c81; --primary-hover: #0c3b66;\n"
        "      --gov-bg: #dcfce7; --gov-fg: #166534; --sbx-bg: #fef3c7; --sbx-fg: #92400e;\n"
        "      --abs-bg: #ffe4e6; --abs-fg: #9f1239;\n"
        "    }\n"
        "    * { box-sizing: border-box; }\n"
        "    body {\n"
        "      font-family: system-ui, -apple-system, sans-serif;\n"
        "      max-width: 1080px; margin: 1.75rem auto; padding: 0 1.25rem 3rem;\n"
        "      color: var(--text); background: var(--bg); line-height: 1.5;\n"
        "    }\n"
        "    header {\n"
        "      display: flex; flex-wrap: wrap; justify-content: space-between;\n"
        "      align-items: center; gap: 0.75rem; border-bottom: 1px solid #cbd5e1;\n"
        "      padding-bottom: 1rem;\n"
        "    }\n"
        "    .badge {\n"
        "      display: inline-block; padding: 0.25rem 0.7rem; border-radius: 999px;\n"
        "      font-weight: 700; font-size: 0.8rem; background: var(--gov-bg);\n"
        "      color: var(--gov-fg);\n"
        "    }\n"
        "    .badge-GOVERNED_METRIC { background: var(--gov-bg); color: var(--gov-fg); }\n"
        "    .badge-SANDBOX_EXPLORATORY { background: var(--sbx-bg); color: var(--sbx-fg); }\n"
        "    .badge-ABSTAINED { background: var(--abs-bg); color: var(--abs-fg); }\n"
        "    nav a {\n"
        "      margin-left: 0.45rem; text-decoration: none; color: var(--primary);\n"
        "      font-weight: 600; padding: 0.25rem 0.55rem; border-radius: 0.375rem;\n"
        "      border: 1px solid transparent;\n"
        "    }\n"
        "    nav a.active-lang { border-color: var(--primary); background: #e0f2fe; }\n"
        "    .card {\n"
        "      background: var(--surface); border: 1px solid var(--border);\n"
        "      border-radius: 0.75rem; padding: 1.25rem; margin-top: 1.15rem;\n"
        "    }\n"
        "    h1 { font-size: 1.45rem; margin: 0 0 0.4rem; }\n"
        "    h2 { font-size: 1.1rem; margin: 0 0 0.65rem; }\n"
        "    .meta-links { font-size: 0.88rem; color: var(--muted); margin: 0.5rem 0 0; }\n"
        "    .controls-grid { display: grid; grid-template-columns: 1fr; gap: 0.9rem; }\n"
        "    @media (min-width: 740px) {\n"
        "      .controls-grid { grid-template-columns: 1.2fr 1.8fr; align-items: end; }\n"
        "    }\n"
        "    label { display: block; font-weight: 600; font-size: 0.9rem; margin-bottom: 0.35rem; }\n"
        "    select, textarea, input[type='text'] {\n"
        "      width: 100%; font: inherit; padding: 0.6rem 0.75rem;\n"
        "      border: 1px solid #cbd5e1; border-radius: 0.5rem; background: #fff;\n"
        "    }\n"
        "    textarea { min-height: 4.5rem; margin-top: 0.85rem; resize: vertical; }\n"
        "    .claims-box {\n"
        "      font-size: 0.83rem; color: var(--muted); background: #f1f5f9;\n"
        "      padding: 0.55rem 0.75rem; border-radius: 0.5rem; border: 1px solid var(--border);\n"
        "    }\n"
        "    .chips { display: flex; flex-wrap: wrap; gap: 0.45rem; margin: 0.75rem 0; }\n"
        "    .chip {\n"
        "      font: inherit; font-size: 0.82rem; background: #f1f5f9; color: #1e293b;\n"
        "      border: 1px solid #cbd5e1; border-radius: 999px; padding: 0.3rem 0.75rem;\n"
        "      cursor: pointer;\n"
        "    }\n"
        "    .actions-row {\n"
        "      display: flex; flex-wrap: wrap; justify-content: space-between;\n"
        "      align-items: center; gap: 0.75rem; margin-top: 0.75rem;\n"
        "    }\n"
        "    .btn-primary {\n"
        "      background: var(--primary); color: #fff; border: none; border-radius: 0.5rem;\n"
        "      padding: 0.65rem 1.2rem; font-weight: 600; cursor: pointer;\n"
        "    }\n"
        "    details.sandbox-drawer { margin-top: 0.75rem; font-size: 0.88rem; color: var(--muted); }\n"
        "    details.sandbox-drawer summary { cursor: pointer; font-weight: 600; color: var(--primary); }\n"
        "    .tabs {\n"
        "      display: flex; gap: 0.5rem; border-bottom: 1px solid var(--border); margin-top: 1rem;\n"
        "    }\n"
        "    .tab-btn {\n"
        "      background: none; border: none; border-bottom: 2px solid transparent;\n"
        "      padding: 0.5rem 0.85rem; font: inherit; font-weight: 600;\n"
        "      color: var(--muted); cursor: pointer;\n"
        "    }\n"
        "    .tab-btn.active { color: var(--primary); border-bottom-color: var(--primary); }\n"
        "    .tab-panel { display: none; padding-top: 0.9rem; }\n"
        "    .tab-panel.active { display: block; }\n"
        "    table { width: 100%; border-collapse: collapse; margin-top: 0.6rem; font-size: 0.88rem; }\n"
        "    th, td { text-align: left; padding: 0.5rem 0.6rem; border-bottom: 1px solid var(--border); }\n"
        "    code { background: #f1f5f9; padding: 0.12rem 0.35rem; border-radius: 0.25rem; }\n"
        "    pre.sql-box {\n"
        "      background: #0f172a; color: #e2e8f0; padding: 0.9rem; border-radius: 0.5rem;\n"
        "      overflow-x: auto; font-size: 0.84rem;\n"
        "    }\n"
        "    .lineage-list, .step-list { list-style: none; padding: 0; margin: 0.5rem 0 0; }\n"
        "    .lineage-list li, .step-list li {\n"
        "      padding: 0.5rem 0.7rem; border: 1px solid var(--border); border-radius: 0.5rem;\n"
        "      margin-bottom: 0.45rem; background: #f8fafc; font-size: 0.87rem;\n"
        "    }\n"
        "    .verdict-row { display: flex; flex-wrap: wrap; gap: 0.5rem; margin: 0.65rem 0; }\n"
        "    .pill-ok {\n"
        "      background: #dcfce7; color: #166534; padding: 0.18rem 0.55rem;\n"
        "      border-radius: 0.35rem; font-size: 0.82rem; font-weight: 600;\n"
        "    }\n"
        "    .pill-warn {\n"
        "      background: #fee2e2; color: #991b1b; padding: 0.18rem 0.55rem;\n"
        "      border-radius: 0.35rem; font-size: 0.82rem; font-weight: 600;\n"
        "    }\n"
        "    .telemetry-footer {\n"
        "      margin-top: 0.85rem; padding-top: 0.65rem; border-top: 1px solid var(--border);\n"
        "      font-size: 0.82rem; color: var(--muted); display: flex; flex-wrap: wrap; gap: 1rem;\n"
        "    }\n"
        "    .hidden { display: none; }\n"
        "  </style>\n"
        '  <script src="/ui/app.js" defer></script>\n'
        "</head>\n"
        f'<body data-initial-locale="{locale.value}" data-dev-issuer="{dev_flag}">\n'
        "  <header>\n"
        "    <div>\n"
        f"      <strong>pregunta-dades</strong> · <code>v{html.escape(report.version)}</code>\n"
        f'      <span class="badge">{status_badge} · {html.escape(report.phase)} · '
        f"{html.escape(replica_id)}</span>\n"
        "    </div>\n"
        '    <nav aria-label="Language selector">\n'
        '      <a href="/?lang=ca" data-lang-switch="ca">Català</a>\n'
        '      <a href="/?lang=es" data-lang-switch="es">Español</a>\n'
        '      <a href="/?lang=en" data-lang-switch="en">English</a>\n'
        "    </nav>\n"
        "  </header>\n"
        '  <section class="card">\n'
        f'    <h1 id="ui-title">{title}</h1>\n'
        f'    <p id="ui-subtitle">{subtitle}</p>\n'
        '    <p class="meta-links">\n'
        f"      Environment: <code>{html.escape(report.environment)}</code> ·\n"
        f"      Replica: <code>{html.escape(replica_id)}</code> ·\n"
        "      MCP: <code>POST /mcp</code> ·\n"
        "      REST: <code>POST /api/v1/ask</code> ·\n"
        '      OAuth Metadata: <a href="/.well-known/oauth-protected-resource">'
        "<code>RFC 9728</code></a> ·\n"
        '      API Docs: <a href="/docs"><code>/docs</code></a> ·\n'
        '      Readiness: <a href="/ready"><code>/ready</code></a>\n'
        "    </p>\n"
        "  </section>\n"
        '  <section class="card" aria-labelledby="ask-heading">\n'
        f'    <h2 id="ask-heading">{ask_label}</h2>\n'
        '    <form id="ask-form">\n'
        '      <div class="controls-grid">\n'
        "        <div>\n"
        f'          <label for="role-select" id="role-label">{role_label}</label>\n'
        '          <select id="role-select" name="role">\n'
        '            <option value="public_analyst">'
        "Analista Públic / Público (metrics:read · ALL)</option>\n"
        '            <option value="barcelona_operator">'
        "Operador Regional BCN (RLS barcelona_amb)</option>\n"
        '            <option value="girona_operator">'
        "Operador Regional Girona (RLS girona)</option>\n"
        '            <option value="ops_admin">'
        "Admin Operacions (metrics:finance + sql:sandbox)</option>\n"
        "          </select>\n"
        "        </div>\n"
        '        <div class="claims-box" id="active-claims" aria-live="polite">\n'
        "          OAuth 2.1 RS256 · scopes: <code>metrics:read lineage:read</code> · "
        "RLS: <code>all</code>\n"
        "        </div>\n"
        "      </div>\n"
        '      <label for="question-input" class="hidden">Question</label>\n'
        f'      <textarea id="question-input" name="question" '
        f'placeholder="{placeholder}" required></textarea>\n'
        '      <div class="chips" id="example-chips" aria-label="Example questions"></div>\n'
        '      <details class="sandbox-drawer">\n'
        '        <summary id="sandbox-summary">'
        "SQL exploratori opcional (requereix scope sql:sandbox)</summary>\n"
        '        <input type="text" id="sandbox-sql-input" name="sandbox_sql" '
        f'placeholder="{sandbox_ph}">\n'
        "      </details>\n"
        '      <div class="actions-row">\n'
        '        <span id="catalog-summary"></span>\n'
        f'        <button type="submit" class="btn-primary" id="ask-submit">{btn_text}</button>\n'
        "      </div>\n"
        "    </form>\n"
        "  </section>\n"
        '  <section class="card hidden" id="answer-section" aria-live="polite">\n'
        '    <div class="actions-row">\n'
        '      <h2 id="result-heading" style="margin: 0;">Resposta Auditada</h2>\n'
        '      <span id="answer-badge" class="badge">GOVERNED_METRIC</span>\n'
        "    </div>\n"
        '    <p id="answer-narrative"></p>\n'
        '    <div id="verdict-pills" class="verdict-row"></div>\n'
        '    <div class="tabs" role="tablist">\n'
        '      <button type="button" class="tab-btn active" data-tab-target="panel-data" '
        'id="tab-data">Dades</button>\n'
        '      <button type="button" class="tab-btn" data-tab-target="panel-sql" '
        'id="tab-sql">SQL Compilat + Llinatge dbt</button>\n'
        '      <button type="button" class="tab-btn" data-tab-target="panel-trace" '
        'id="tab-trace">Traça LangGraph</button>\n'
        "    </div>\n"
        '    <div id="panel-data" class="tab-panel active" role="tabpanel">\n'
        '      <div id="rows-container"></div>\n'
        "    </div>\n"
        '    <div id="panel-sql" class="tab-panel" role="tabpanel">\n'
        '      <pre class="sql-box" id="compiled-sql-box">--</pre>\n'
        '      <ul class="lineage-list" id="lineage-list"></ul>\n'
        "    </div>\n"
        '    <div id="panel-trace" class="tab-panel" role="tabpanel">\n'
        '      <ul class="step-list" id="steps-list"></ul>\n'
        "    </div>\n"
        '    <div class="telemetry-footer" id="telemetry-footer"></div>\n'
        "  </section>\n"
        '  <section class="card">\n'
        "    <h2>Runtime Probes</h2>\n"
        "    <table>\n"
        "      <thead><tr><th>Component</th><th>Status</th><th>Latency</th>"
        "<th>Detail</th></tr></thead>\n"
        f"      <tbody>{rows_html}</tbody>\n"
        "    </table>\n"
        "  </section>\n"
        "</body>\n"
        "</html>"
    )
