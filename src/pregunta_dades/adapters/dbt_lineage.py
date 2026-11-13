"""dbt manifest.json lineage adapter resolving governed metrics back to public data sources."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from pregunta_dades.adapters.semantic_catalog import SemanticCatalog
from pregunta_dades.domain import (
    LineageGraph,
    LineageNode,
    Locale,
    Scope,
    SecurityPrincipal,
    UnauthorizedMetricAccessError,
)

_SEED_PROVENANCE: dict[str, tuple[str, str]] = {
    "raw_rodalies_lines": ("Renfe Operadora GTFS Static", "CC BY 4.0"),
    "raw_rodalies_stations": ("ADIF / Renfe Stations Catalog", "CC BY 4.0"),
    "raw_stop_arrivals": ("Renfe Cercanías/Rodalies GTFS-RT (trip_updates.pb)", "CC BY 4.0"),
    "raw_weather_hourly": ("AEMET OpenData Hourly Observations", "AEMET OpenData Attribution"),
    "raw_line_incidents": ("Renfe Rodalies + TMB iTransit Alerts", "CC BY 4.0"),
    "raw_idescat_comarca_demographics": ("Idescat — Estadística Oficial de Catalunya", "CC BY 4.0"),
    "raw_ine_ridership_monthly": ("INE — Estadística de Transporte de Viajeros", "INE Free Reuse"),
    "raw_opendatabcn_intermodal": ("Ajuntament de Barcelona — Open Data BCN", "CC BY 4.0"),
    "raw_ops_finance_exposure": (
        "Internal Governed Finance Ledger (Synthetic)",
        "Restricted CLS (metrics:finance)",
    ),
}


class DbtManifestLineageAdapter:
    """Resolves metric -> Cube -> dbt Gold -> dbt Staging -> Source provenance."""

    def __init__(self, catalog: SemanticCatalog, warehouse_dir: Path) -> None:
        self._catalog = catalog
        self._warehouse_dir = warehouse_dir

    def _resolve_sync(self, principal: SecurityPrincipal, metric_name: str, locale: Locale) -> LineageGraph:
        if not principal.has_scope(Scope.LINEAGE_READ):
            raise UnauthorizedMetricAccessError(metric_name, ("lineage:read",))

        binding = self._catalog.get_binding(metric_name)
        principal.ensure_metric_access(binding.spec)

        nodes: list[LineageNode] = [
            LineageNode(
                node_id=f"metric.{binding.spec.name}",
                kind="metric",
                name=binding.spec.name,
                description=binding.spec.description.for_locale(locale),
            ),
            LineageNode(
                node_id=f"cube.{binding.cube}",
                kind="cube",
                name=binding.cube_measure,
                description=f"Cube Core governed measure ({binding.sql_expr})",
            ),
        ]

        manifest_path = self._warehouse_dir / "manifest.json"
        run_results_path = self._warehouse_dir / "run_results.json"
        if not manifest_path.exists():
            nodes.append(
                LineageNode(
                    node_id=f"dbt_model.{binding.dbt_model}",
                    kind="dbt_model",
                    name=binding.dbt_model,
                    description="Gold dbt analytical mart",
                )
            )
            return LineageGraph(
                metric_name=metric_name,
                nodes=tuple(nodes),
                dbt_tests_passed=0,
            )

        manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_nodes: dict[str, Any] = manifest.get("nodes") or {}
        parent_map: dict[str, list[str]] = manifest.get("parent_map") or {}
        child_map: dict[str, list[str]] = manifest.get("child_map") or {}

        target_uid: str | None = None
        for uid, node_meta in manifest_nodes.items():
            if node_meta.get("resource_type") == "model" and node_meta.get("name") == binding.dbt_model:
                target_uid = uid
                break

        visited_uids: list[str] = []
        if target_uid is not None:
            queue = [target_uid]
            seen: set[str] = set()
            while queue:
                curr = queue.pop(0)
                if curr in seen:
                    continue
                seen.add(curr)
                visited_uids.append(curr)
                for parent_uid in parent_map.get(curr, []):
                    queue.append(parent_uid)

        for uid in visited_uids:
            meta_obj = manifest_nodes.get(uid) or {}
            res_type = str(meta_obj.get("resource_type", ""))
            node_name = str(meta_obj.get("name", uid))
            if res_type == "model":
                model_meta = meta_obj.get("meta") or {}
                lic = model_meta.get("license")
                nodes.append(
                    LineageNode(
                        node_id=uid,
                        kind="dbt_model",
                        name=node_name,
                        description=str(meta_obj.get("description") or f"dbt model {node_name}"),
                        license_name=str(lic) if lic else None,
                    )
                )
            elif res_type == "seed":
                agency, lic_str = _SEED_PROVENANCE.get(node_name, ("Governed Seed Dataset", "CC BY 4.0"))
                nodes.append(
                    LineageNode(
                        node_id=uid,
                        kind="source",
                        name=node_name,
                        description=agency,
                        license_name=lic_str,
                    )
                )

        # Count passed dbt tests directly attached to any upstream model in this lineage subgraph
        attached_test_uids: set[str] = set()
        for uid in visited_uids:
            for child_uid in child_map.get(uid, []):
                if child_uid.startswith(("test.", "unit_test.")):
                    attached_test_uids.add(child_uid)

        passed_tests = len(attached_test_uids)
        if run_results_path.exists():
            run_results: dict[str, Any] = json.loads(run_results_path.read_text(encoding="utf-8"))
            passed_uids = {
                str(r.get("unique_id"))
                for r in (run_results.get("results") or [])
                if r.get("status") == "pass"
            }
            if passed_uids:
                passed_tests = len(attached_test_uids & passed_uids)

        return LineageGraph(
            metric_name=metric_name,
            nodes=tuple(nodes),
            dbt_tests_passed=passed_tests,
        )

    async def explain_lineage(
        self, principal: SecurityPrincipal, metric_name: str, locale: Locale
    ) -> LineageGraph:
        return await asyncio.to_thread(self._resolve_sync, principal, metric_name, locale)
