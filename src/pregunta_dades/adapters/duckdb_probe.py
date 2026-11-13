"""DuckDB readiness probe verifying local analytical engine availability."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import duckdb

from pregunta_dades.domain.models import ComponentHealth


class DuckDbEngineProbe:
    """Checks that DuckDB can open the analytical database (or an isolated in-memory session)."""

    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path

    @property
    def component_name(self) -> str:
        return "duckdb_engine"

    def _check_sync(self) -> ComponentHealth:
        started = time.perf_counter()
        target = ":memory:"
        read_only = False
        if self._database_path.exists():
            target = str(self._database_path)
            read_only = True

        conn = duckdb.connect(database=target, read_only=read_only)
        try:
            row = conn.execute("SELECT 1, version()").fetchone()
        finally:
            conn.close()

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        if row is None or int(row[0]) != 1:
            return ComponentHealth(
                name=self.component_name,
                healthy=False,
                latency_ms=elapsed_ms,
                detail="unexpected DuckDB probe result",
            )
        mode = "gold_file_readonly" if read_only else "engine_ready_awaiting_seed"
        return ComponentHealth(
            name=self.component_name,
            healthy=True,
            latency_ms=elapsed_ms,
            detail=f"DuckDB {row[1]} ({mode})",
        )

    async def check(self) -> ComponentHealth:
        return await asyncio.to_thread(self._check_sync)
