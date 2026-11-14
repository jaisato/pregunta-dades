"""Declarative semantic catalog loader, SHA-256 versioning, and trilingual metric lookup."""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from pregunta_dades.domain import (
    ComponentHealth,
    InvalidMetricQueryError,
    LocalizedText,
    MetricNotFoundError,
    MetricSpec,
    MetricValueBounds,
    Scope,
    SecurityPrincipal,
)


def _fold_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@dataclass(frozen=True, slots=True)
class DimensionBinding:
    """Physical binding for a governed dimension."""

    name: str
    description: LocalizedText
    source_table: str
    column: str


@dataclass(frozen=True, slots=True)
class MetricBinding:
    """MetricSpec paired with Cube and DuckDB execution bindings."""

    spec: MetricSpec
    cube: str
    cube_measure: str
    dbt_model: str
    sql_expr: str
    time_column: str | None


class SemanticCatalog:
    """Immutable in-memory catalog of governed metrics and dimensions."""

    def __init__(self, catalog_path: Path) -> None:
        raw_bytes = catalog_path.read_bytes()
        self._catalog_version = hashlib.sha256(raw_bytes).hexdigest()[:16]
        doc = yaml.safe_load(raw_bytes.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"Invalid semantic catalog YAML at {catalog_path}")

        self._dimensions: dict[str, DimensionBinding] = {}
        raw_dims = doc.get("dimensions") or {}
        if isinstance(raw_dims, dict):
            for dim_name, dim_cfg in raw_dims.items():
                desc = dim_cfg["description"]
                self._dimensions[str(dim_name)] = DimensionBinding(
                    name=str(dim_name),
                    description=LocalizedText(
                        ca=str(desc["ca"]),
                        es=str(desc["es"]),
                        en=str(desc["en"]),
                    ),
                    source_table=str(dim_cfg["source_table"]),
                    column=str(dim_cfg["column"]),
                )

        self._metrics: dict[str, MetricBinding] = {}
        raw_metrics = doc.get("metrics") or []
        if not isinstance(raw_metrics, list) or not raw_metrics:
            raise ValueError("Semantic catalog must define at least one metric.")

        for item in raw_metrics:
            self._register_metric(item)

    def _register_metric(self, item: dict[str, Any]) -> None:
        name = str(item["name"])
        title = item["title"]
        desc = item["description"]
        scopes = frozenset(Scope(str(s)) for s in item.get("required_scopes", ["metrics:read"]))
        bounds = MetricValueBounds(
            min_value=float(item["min_value"]) if item.get("min_value") is not None else None,
            max_value=float(item["max_value"]) if item.get("max_value") is not None else None,
        )
        spec = MetricSpec(
            name=name,
            domain=str(item["domain"]),
            title=LocalizedText(
                ca=str(title["ca"]),
                es=str(title["es"]),
                en=str(title["en"]),
            ),
            description=LocalizedText(
                ca=str(desc["ca"]),
                es=str(desc["es"]),
                en=str(desc["en"]),
            ),
            unit=str(item["unit"]),
            allowed_dimensions=tuple(str(d) for d in item.get("allowed_dimensions", [])),
            allowed_granularities=tuple(str(g) for g in item.get("allowed_granularities", [])),
            required_scopes=scopes,
            bounds=bounds,
            synonyms=tuple(str(syn) for syn in item.get("synonyms", [])),
        )
        time_col_raw = item.get("time_column")
        self._metrics[name] = MetricBinding(
            spec=spec,
            cube=str(item["cube"]),
            cube_measure=str(item["cube_measure"]),
            dbt_model=str(item["dbt_model"]),
            sql_expr=str(item["sql_expr"]),
            time_column=str(time_col_raw) if time_col_raw else None,
        )

    @property
    def catalog_version(self) -> str:
        return self._catalog_version

    @property
    def total_metrics_count(self) -> int:
        return len(self._metrics)

    def list_all_metrics(self) -> tuple[MetricSpec, ...]:
        return tuple(binding.spec for binding in self._metrics.values())

    def get_binding(self, metric_name: str) -> MetricBinding:
        binding = self._metrics.get(metric_name)
        if binding is None:
            raise MetricNotFoundError(metric_name)
        return binding

    def get_dimension(self, dimension_name: str) -> DimensionBinding:
        dim = self._dimensions.get(dimension_name)
        if dim is None:
            raise InvalidMetricQueryError(
                f"Dimension '{dimension_name}' is not registered in the governed catalog."
            )
        return dim

    def list_visible_metrics(
        self,
        principal: SecurityPrincipal,
        *,
        domain: str | None = None,
        search: str | None = None,
    ) -> tuple[MetricSpec, ...]:
        principal_has_read = principal.has_scope(Scope.METRICS_READ)
        if not principal_has_read:
            return ()

        needle = _fold_text(search.strip()) if search and search.strip() else None
        matched: list[MetricSpec] = []
        for binding in self._metrics.values():
            spec = binding.spec
            if not principal.can_access_metric(spec):
                continue
            if domain and spec.domain != domain:
                continue
            if needle:
                haystack = " ".join(
                    (
                        spec.name,
                        spec.domain,
                        spec.title.ca,
                        spec.title.es,
                        spec.title.en,
                        spec.description.ca,
                        spec.description.es,
                        spec.description.en,
                        *spec.synonyms,
                    )
                )
                if needle not in _fold_text(haystack):
                    continue
            matched.append(spec)
        return tuple(matched)


class SemanticCatalogProbe:
    """Readiness probe verifying the governed metric catalog has >= 25 metrics."""

    def __init__(self, catalog: SemanticCatalog) -> None:
        self._catalog = catalog

    @property
    def component_name(self) -> str:
        return "semantic_catalog"

    async def check(self) -> ComponentHealth:
        count = self._catalog.total_metrics_count
        healthy = count >= 25
        return ComponentHealth(
            name=self.component_name,
            healthy=healthy,
            latency_ms=0.05,
            detail=f"{count} governed metrics loaded (v={self._catalog.catalog_version})",
        )
