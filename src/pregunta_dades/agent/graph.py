"""LangGraph governed workflow: guardrail_i18n -> planner -> executor -> verifier -> synthesizer."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from pregunta_dades.agent.planner import (
    DeterministicCatalogPlanner,
    check_input_guardrails,
    detect_question_locale,
)
from pregunta_dades.agent.prompts import (
    format_abstention_narrative,
    format_governed_narrative,
    format_sandbox_narrative,
)
from pregunta_dades.agent.verifier import (
    sanitize_untrusted_rows,
    verify_execution_and_narrative,
)
from pregunta_dades.application.ports import PlannerPort, SandboxSqlPort
from pregunta_dades.application.semantic import SemanticQueryService
from pregunta_dades.domain.errors import (
    DomainError,
    MetricValueOutOfBoundsError,
    SandboxSqlViolationError,
    UnauthorizedMetricAccessError,
    UnauthorizedRegionAccessError,
    UnauthorizedSandboxAccessError,
)
from pregunta_dades.domain.models import (
    AgentAnswer,
    AgentStepTrace,
    GovernanceBadge,
    LineageGraph,
    Locale,
    LocalizedText,
    MetricSpec,
    QueryPlan,
    QueryRoute,
    SecurityPrincipal,
    VerificationVerdict,
)

DraftNarrativeHook = Callable[
    [Locale, GovernanceBadge, tuple[MetricSpec, ...], tuple[dict[str, Any], ...], tuple[LineageGraph, ...]],
    str,
]

_VERIFICATION_REFUSAL = LocalizedText(
    ca=(
        "No puc emetre aquesta resposta: el verificador determinista post-execució ha detectat "
        "una discrepància numèrica, de rang o de llinatge i ha aplicat abstenció preventiva."
    ),
    es=(
        "No puedo emitir esta respuesta: el verificador determinista post-ejecución ha detectado "
        "una discrepancia numérica, de rango o de linaje y ha aplicado abstención preventiva."
    ),
    en=(
        "I cannot emit this answer: the deterministic post-execution verifier detected a numeric, "
        "bounds, or lineage discrepancy and enforced preventive abstention."
    ),
)


class AgentGraphState(TypedDict, total=False):
    """Typed state flowing across the stateless LangGraph analytical pipeline."""

    principal: SecurityPrincipal
    question: str
    explicit_locale: Locale | None
    sandbox_sql_override: str | None
    trace_id: str

    locale: Locale
    guardrail_blocked: bool
    guardrail_reason: str | None
    plan: QueryPlan

    badge: GovernanceBadge
    selected_specs: tuple[MetricSpec, ...]
    compiled_sql: str | None
    rows: tuple[dict[str, Any], ...]
    lineage: tuple[LineageGraph, ...]
    tables_used: tuple[str, ...]
    injection_neutralized: bool
    error_code: str | None
    error_detail: str | None
    http_status: int

    draft_narrative: str
    verification: VerificationVerdict
    answer_text: str
    steps: tuple[AgentStepTrace, ...]


RouteTarget = Literal["mcp_executor", "sandbox_sql_fallback", "abstain"]


class GovernedAnalyticalAgent:
    """Stateless LangGraph agent orchestrating governed semantic queries, sandbox SQL, and verification."""

    def __init__(
        self,
        semantic_service: SemanticQueryService,
        sandbox_port: SandboxSqlPort,
        *,
        planner: PlannerPort | None = None,
        default_locale: Locale = Locale.CA,
        draft_narrative_hook: DraftNarrativeHook | None = None,
    ) -> None:
        self._semantic = semantic_service
        self._sandbox = sandbox_port
        self._planner: PlannerPort = planner if planner is not None else DeterministicCatalogPlanner()
        self._default_locale = default_locale
        self._draft_hook = draft_narrative_hook
        self._graph = self._compile_graph()

    def _compile_graph(self) -> Any:
        builder = StateGraph(AgentGraphState)
        builder.add_node("guardrail_i18n", self._node_guardrail_i18n)
        builder.add_node("planner", self._node_planner)
        builder.add_node("mcp_executor", self._node_mcp_executor)
        builder.add_node("sandbox_sql_fallback", self._node_sandbox_sql_fallback)
        builder.add_node("abstain", self._node_abstain)
        builder.add_node("verifier", self._node_verifier)
        builder.add_node("synthesizer", self._node_synthesizer)

        builder.add_edge(START, "guardrail_i18n")
        builder.add_edge("guardrail_i18n", "planner")
        builder.add_conditional_edges(
            "planner",
            self._route_after_planner,
            {
                "mcp_executor": "mcp_executor",
                "sandbox_sql_fallback": "sandbox_sql_fallback",
                "abstain": "abstain",
            },
        )
        builder.add_edge("mcp_executor", "verifier")
        builder.add_edge("sandbox_sql_fallback", "verifier")
        builder.add_edge("abstain", "verifier")
        builder.add_edge("verifier", "synthesizer")
        builder.add_edge("synthesizer", END)
        return builder.compile()

    @staticmethod
    def _append_step(
        state: AgentGraphState,
        *,
        node: str,
        status: str,
        started: float,
        detail: str,
    ) -> tuple[AgentStepTrace, ...]:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        prev = state.get("steps", ())
        return (*prev, AgentStepTrace(node=node, status=status, latency_ms=elapsed_ms, detail=detail))

    async def _node_guardrail_i18n(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        question = state["question"]
        locale = detect_question_locale(
            question,
            explicit_locale=state.get("explicit_locale"),
            default_locale=self._default_locale,
        )
        blocked, reason = check_input_guardrails(question)
        status = "blocked" if blocked else "ok"
        detail = f"locale={locale.value}; blocked={reason}" if blocked else f"locale={locale.value}"
        return {
            "locale": locale,
            "guardrail_blocked": blocked,
            "guardrail_reason": reason,
            "steps": self._append_step(
                state, node="guardrail_i18n", status=status, started=started, detail=detail
            ),
        }

    async def _node_planner(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        locale = state["locale"]
        if state.get("guardrail_blocked"):
            reason = state.get("guardrail_reason") or "guardrail_blocked"
            plan = QueryPlan(
                route=QueryRoute.ABSTAIN,
                locale=locale,
                abstention_code="guardrail_blocked",
                abstention_reason=reason,
                http_status=400,
            )
            return {
                "plan": plan,
                "steps": self._append_step(
                    state,
                    node="planner",
                    status="abstained",
                    started=started,
                    detail=f"route=ABSTAIN ({reason})",
                ),
            }

        catalog_metrics = self._semantic.list_all_catalog_metrics()
        plan = await self._planner.plan(
            state["question"],
            locale,
            state["principal"],
            catalog_metrics,
            sandbox_sql=state.get("sandbox_sql_override"),
        )
        detail = f"route={plan.route.value}"
        if plan.metrics:
            detail += f"; metrics={','.join(plan.metrics)}"
        if plan.dimensions:
            detail += f"; dims={','.join(plan.dimensions)}"
        step_status = "abstained" if plan.route is QueryRoute.ABSTAIN else "ok"
        return {
            "plan": plan,
            "steps": self._append_step(
                state, node="planner", status=step_status, started=started, detail=detail
            ),
        }

    @staticmethod
    def _route_after_planner(state: AgentGraphState) -> RouteTarget:
        route = state["plan"].route
        if route is QueryRoute.GOVERNED_METRIC:
            return "mcp_executor"
        if route is QueryRoute.SANDBOX_EXPLORATORY:
            return "sandbox_sql_fallback"
        return "abstain"

    async def _node_mcp_executor(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        principal = state["principal"]
        plan = state["plan"]
        locale = state["locale"]
        spec_map = {s.name: s for s in self._semantic.list_all_catalog_metrics()}
        specs = tuple(spec_map[m] for m in plan.metrics if m in spec_map)

        try:
            query_res = await self._semantic.query_metric(
                principal,
                metrics=plan.metrics,
                dimensions=plan.dimensions,
                granularity=plan.granularity,
                filters=plan.filters,
                order_by=plan.order_by,
                order_desc=plan.order_desc,
                limit=plan.limit,
            )
            lineages = tuple(
                [await self._semantic.explain_lineage(principal, m, locale) for m in plan.metrics]
            )
        except (UnauthorizedMetricAccessError, UnauthorizedRegionAccessError) as exc:
            draft = format_abstention_narrative(locale=locale, code=exc.code, detail=exc.message)
            return {
                "badge": GovernanceBadge.ABSTAINED,
                "selected_specs": (),
                "compiled_sql": None,
                "rows": (),
                "lineage": (),
                "tables_used": (),
                "injection_neutralized": False,
                "error_code": exc.code,
                "error_detail": exc.message,
                "http_status": 403,
                "draft_narrative": draft,
                "steps": self._append_step(
                    state,
                    node="mcp_executor",
                    status="blocked",
                    started=started,
                    detail=f"403 {exc.code}",
                ),
            }
        except MetricValueOutOfBoundsError as exc:
            # Propagate bounds violation to the verifier node so deterministic rejection is audited.
            return {
                "badge": GovernanceBadge.GOVERNED_METRIC,
                "selected_specs": specs,
                "compiled_sql": "/* bounds_violation */",
                "rows": ({exc.metric_name: exc.value},),
                "lineage": (),
                "tables_used": (),
                "injection_neutralized": False,
                "error_code": exc.code,
                "error_detail": exc.message,
                "http_status": 200,
                "draft_narrative": "",
                "steps": self._append_step(
                    state,
                    node="mcp_executor",
                    status="blocked",
                    started=started,
                    detail=f"bounds_error={exc.metric_name}",
                ),
            }
        except DomainError as exc:
            draft = format_abstention_narrative(locale=locale, code=exc.code, detail=exc.message)
            return {
                "badge": GovernanceBadge.ABSTAINED,
                "selected_specs": (),
                "compiled_sql": None,
                "rows": (),
                "lineage": (),
                "tables_used": (),
                "injection_neutralized": False,
                "error_code": exc.code,
                "error_detail": exc.message,
                "http_status": 422,
                "draft_narrative": draft,
                "steps": self._append_step(
                    state,
                    node="mcp_executor",
                    status="blocked",
                    started=started,
                    detail=f"422 {exc.code}",
                ),
            }

        raw_rows = list(query_res.get("rows") or [])
        sanitized_rows, inj_neutralized, _ = sanitize_untrusted_rows(raw_rows)
        compiled_sql = str(query_res.get("compiled_sql") or "")
        if self._draft_hook is not None:
            draft = self._draft_hook(
                locale, GovernanceBadge.GOVERNED_METRIC, specs, sanitized_rows, lineages
            )
        else:
            draft = format_governed_narrative(
                locale=locale,
                specs=specs,
                rows=sanitized_rows,
                lineage=lineages,
                injection_neutralized=inj_neutralized,
            )
        return {
            "badge": GovernanceBadge.GOVERNED_METRIC,
            "selected_specs": specs,
            "compiled_sql": compiled_sql,
            "rows": sanitized_rows,
            "lineage": lineages,
            "tables_used": (str(query_res.get("dbt_model") or ""),),
            "injection_neutralized": inj_neutralized,
            "error_code": None,
            "error_detail": None,
            "http_status": 200,
            "draft_narrative": draft,
            "steps": self._append_step(
                state,
                node="mcp_executor",
                status="ok",
                started=started,
                detail=f"engine={query_res.get('engine')}; rows={len(sanitized_rows)}",
            ),
        }

    async def _node_sandbox_sql_fallback(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        principal = state["principal"]
        plan = state["plan"]
        locale = state["locale"]
        sql_query = plan.sandbox_sql or ""

        try:
            sandbox_res = await self._sandbox.execute_readonly_select(
                principal, sql_query, limit=plan.limit
            )
        except (UnauthorizedSandboxAccessError, UnauthorizedMetricAccessError) as exc:
            draft = format_abstention_narrative(locale=locale, code=exc.code, detail=exc.message)
            return {
                "badge": GovernanceBadge.ABSTAINED,
                "selected_specs": (),
                "compiled_sql": None,
                "rows": (),
                "lineage": (),
                "tables_used": (),
                "injection_neutralized": False,
                "error_code": exc.code,
                "error_detail": exc.message,
                "http_status": 403,
                "draft_narrative": draft,
                "steps": self._append_step(
                    state,
                    node="sandbox_sql_fallback",
                    status="blocked",
                    started=started,
                    detail=f"403 {exc.code}",
                ),
            }
        except SandboxSqlViolationError as exc:
            draft = format_abstention_narrative(locale=locale, code=exc.code, detail=exc.message)
            return {
                "badge": GovernanceBadge.ABSTAINED,
                "selected_specs": (),
                "compiled_sql": None,
                "rows": (),
                "lineage": (),
                "tables_used": (),
                "injection_neutralized": False,
                "error_code": exc.code,
                "error_detail": exc.message,
                "http_status": 400,
                "draft_narrative": draft,
                "steps": self._append_step(
                    state,
                    node="sandbox_sql_fallback",
                    status="blocked",
                    started=started,
                    detail=f"400 {exc.code}",
                ),
            }

        raw_rows = list(sandbox_res.get("rows") or [])
        sanitized_rows, inj_neutralized, _ = sanitize_untrusted_rows(raw_rows)
        tables_used = tuple(str(t) for t in (sandbox_res.get("tables_used") or ()))
        compiled_sql = str(sandbox_res.get("compiled_sql") or "")

        if self._draft_hook is not None:
            draft = self._draft_hook(locale, GovernanceBadge.SANDBOX_EXPLORATORY, (), sanitized_rows, ())
        else:
            draft = format_sandbox_narrative(
                locale=locale,
                rows=sanitized_rows,
                tables_used=tables_used,
                injection_neutralized=inj_neutralized,
            )
        return {
            "badge": GovernanceBadge.SANDBOX_EXPLORATORY,
            "selected_specs": (),
            "compiled_sql": compiled_sql,
            "rows": sanitized_rows,
            "lineage": (),
            "tables_used": tables_used,
            "injection_neutralized": inj_neutralized,
            "error_code": None,
            "error_detail": None,
            "http_status": 200,
            "draft_narrative": draft,
            "steps": self._append_step(
                state,
                node="sandbox_sql_fallback",
                status="fallback",
                started=started,
                detail=f"tables={','.join(tables_used)}; rows={len(sanitized_rows)}",
            ),
        }

    async def _node_abstain(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        plan = state["plan"]
        locale = state["locale"]
        code = plan.abstention_code or "out_of_catalog_scope"
        draft = format_abstention_narrative(
            locale=locale,
            code=code,
            detail=plan.abstention_reason,
        )
        return {
            "badge": GovernanceBadge.ABSTAINED,
            "selected_specs": (),
            "compiled_sql": None,
            "rows": (),
            "lineage": (),
            "tables_used": (),
            "injection_neutralized": False,
            "error_code": code,
            "error_detail": plan.abstention_reason,
            "http_status": plan.http_status,
            "draft_narrative": draft,
            "steps": self._append_step(
                state,
                node="abstain",
                status="abstained",
                started=started,
                detail=f"reason={code}",
            ),
        }

    async def _node_verifier(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        badge = state["badge"]
        verdict = verify_execution_and_narrative(
            badge=badge,
            specs=state.get("selected_specs", ()),
            rows=state.get("rows", ()),
            compiled_sql=state.get("compiled_sql"),
            lineage=state.get("lineage", ()),
            narrative=state.get("draft_narrative", ""),
            prompt_injection_neutralized=state.get("injection_neutralized", False),
        )
        if not verdict.passed:
            return {
                "badge": GovernanceBadge.ABSTAINED,
                "compiled_sql": None,
                "rows": (),
                "lineage": (),
                "error_code": "verification_failed",
                "error_detail": "; ".join(verdict.issues),
                "verification": VerificationVerdict(
                    passed=False,
                    badge=GovernanceBadge.ABSTAINED,
                    checked_numbers=verdict.checked_numbers,
                    bounds_verified=verdict.bounds_verified,
                    sql_attached=verdict.sql_attached,
                    lineage_attached=verdict.lineage_attached,
                    prompt_injection_neutralized=verdict.prompt_injection_neutralized,
                    issues=verdict.issues,
                ),
                "steps": self._append_step(
                    state,
                    node="verifier",
                    status="blocked",
                    started=started,
                    detail=f"failed={','.join(verdict.issues)}",
                ),
            }

        detail = f"passed=True; numbers_checked={len(verdict.checked_numbers)}"
        if verdict.prompt_injection_neutralized:
            detail += "; prompt_injection_neutralized=True"
        return {
            "verification": verdict,
            "steps": self._append_step(state, node="verifier", status="ok", started=started, detail=detail),
        }

    async def _node_synthesizer(self, state: AgentGraphState) -> dict[str, Any]:
        started = time.perf_counter()
        verdict = state["verification"]
        locale = state["locale"]
        if not verdict.passed:
            final_text = _VERIFICATION_REFUSAL.for_locale(locale)
            status = "abstained"
        else:
            final_text = state["draft_narrative"]
            status = "ok"
        return {
            "answer_text": final_text,
            "steps": self._append_step(
                state,
                node="synthesizer",
                status=status,
                started=started,
                detail=f"badge={state['badge'].value}; locale={locale.value}",
            ),
        }

    async def ask(
        self,
        principal: SecurityPrincipal,
        question: str,
        *,
        locale: Locale | None = None,
        sandbox_sql: str | None = None,
        trace_id: str | None = None,
    ) -> AgentAnswer:
        started = time.perf_counter()
        resolved_trace_id = trace_id if trace_id else secrets.token_hex(16)
        initial: AgentGraphState = {
            "principal": principal,
            "question": question,
            "explicit_locale": locale,
            "sandbox_sql_override": sandbox_sql,
            "trace_id": resolved_trace_id,
            "steps": (),
        }
        final_state: AgentGraphState = await self._graph.ainvoke(initial)
        total_ms = round((time.perf_counter() - started) * 1000.0, 3)
        specs = final_state.get("selected_specs", ())
        return AgentAnswer(
            question=question,
            locale=final_state["locale"],
            answer_text=final_state["answer_text"],
            badge=final_state["badge"],
            metrics_used=tuple(s.name for s in specs),
            compiled_sql=final_state.get("compiled_sql"),
            rows=final_state.get("rows", ()),
            lineage=final_state.get("lineage", ()),
            verification=final_state["verification"],
            steps=final_state.get("steps", ()),
            total_latency_ms=total_ms,
            estimated_cost_eur=0.0,
            trace_id=resolved_trace_id,
            error_code=final_state.get("error_code"),
            http_status=final_state.get("http_status", 200),
        )
