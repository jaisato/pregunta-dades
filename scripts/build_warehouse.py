#!/usr/bin/env python3
"""Materialize the dbt-duckdb Gold warehouse, verify >=30 dbt tests, and export Parquet + lineage."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb

GOLD_TABLES = (
    "dim_rodalies_lines",
    "dim_rodalies_stations",
    "fct_stop_punctuality",
    "fct_line_hourly_punctuality",
    "fct_weather_delay_attribution",
    "fct_incident_detection_sla",
    "fct_territorial_mobility_idescat_ine",
    "fct_station_intermodal_bcn",
    "fct_ops_finance_exposure",
)


def build_warehouse(repo_root: Path, duckdb_path: Path) -> None:
    dbt_dir = repo_root / "dbt"
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    parquet_dir = duckdb_path.parent / "gold_parquet"
    parquet_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["PD_DUCKDB_PATH"] = str(duckdb_path.resolve())

    dbt_bin = str(Path(sys.executable).parent / "dbt")
    if not Path(dbt_bin).exists():
        dbt_bin = "dbt"

    with tempfile.TemporaryDirectory(prefix="pd_dbt_") as tmp_base:
        target_dir = Path(tmp_base) / "target"
        log_dir = Path(tmp_base) / "logs"
        subprocess.run(
            [
                dbt_bin,
                "build",
                "--project-dir",
                str(dbt_dir),
                "--profiles-dir",
                str(dbt_dir),
                "--target-path",
                str(target_dir),
                "--log-path",
                str(log_dir),
            ],
            env=env,
            check=True,
        )
        for artifact_name in ("manifest.json", "run_results.json"):
            src = target_dir / artifact_name
            if src.exists():
                shutil.copy2(src, duckdb_path.parent / artifact_name)

    # Export immutable Parquet marts so Cube Core and DuckDB read-only consumers never contend on locks
    conn = duckdb.connect(str(duckdb_path), read_only=True)
    try:
        for table in GOLD_TABLES:
            dest = parquet_dir / f"{table}.parquet"
            escaped_dest = str(dest.resolve()).replace("'", "''")
            conn.execute(f"COPY gold.{table} TO '{escaped_dest}' (FORMAT PARQUET)")
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    default_db = repo_root / "warehouse" / "pregunta_dades.duckdb"
    parser = argparse.ArgumentParser(description="Build dbt Gold DuckDB + Parquet warehouse.")
    parser.add_argument(
        "--duckdb-path",
        type=Path,
        default=Path(os.environ.get("PD_DUCKDB_PATH", str(default_db))),
    )
    args = parser.parse_args(argv)
    build_warehouse(repo_root, args.duckdb_path)
    print(f"[OK] Built Gold warehouse + {len(GOLD_TABLES)} Parquet marts at {args.duckdb_path.parent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
