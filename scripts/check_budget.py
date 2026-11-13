#!/usr/bin/env python3
"""FinOps & container security gate for pregunta-dades production deployment."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

MAX_TOTAL_MEMORY_MIB = 2252.0  # 2.20 GiB ceiling on shared Hetzner VPS
MAX_MONTHLY_EUR = 30.00
ESTIMATED_FIXED_INFRA_EUR = 0.00  # Shared existing Hetzner VPS + Cloudflare Free Tunnel/DNS
ESTIMATED_LLM_API_CAP_EUR = 22.00  # Quota-capped Gemini / InferaGate budget

_MEM_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmg]i?b?)\s*$", re.IGNORECASE)


def parse_memory_mib(raw: str | int | float) -> float:
    """Parse Docker Compose memory strings (e.g. '512m', '1.5g', bytes) into MiB."""
    if isinstance(raw, (int, float)):
        return float(raw) / (1024.0 * 1024.0)
    match = _MEM_RE.match(str(raw))
    if not match:
        raise ValueError(f"Unsupported mem_limit format: {raw!r}")
    amount = float(match.group(1))
    unit = match.group(2).lower()
    if unit.startswith("k"):
        return amount / 1024.0
    if unit.startswith("m"):
        return amount
    if unit.startswith("g"):
        return amount * 1024.0
    raise ValueError(f"Unsupported memory unit in {raw!r}")


def validate_production_spec(spec: dict[str, Any]) -> tuple[list[str], float]:
    """Return (violations, total_memory_mib) for a production Compose specification."""
    violations: list[str] = []
    services = spec.get("services")
    if not isinstance(services, dict) or not services:
        return (["No services defined in compose specification."], 0.0)

    total_mib = 0.0
    for name, svc in services.items():
        if not isinstance(svc, dict):
            violations.append(f"Service '{name}' definition is not a mapping.")
            continue

        mem_raw = svc.get("mem_limit")
        if mem_raw is None:
            violations.append(f"Service '{name}' is missing explicit 'mem_limit'.")
        else:
            try:
                total_mib += parse_memory_mib(mem_raw)
            except ValueError as exc:
                violations.append(f"Service '{name}': {exc}")

        sec_opts = svc.get("security_opt") or []
        if "no-new-privileges:true" not in sec_opts:
            violations.append(f"Service '{name}' must set security_opt 'no-new-privileges:true'.")

        ports = svc.get("ports") or []
        for port_entry in ports:
            port_str = str(port_entry)
            if not port_str.startswith("127.0.0.1:"):
                violations.append(
                    f"Service '{name}' exposes non-loopback host port '{port_str}' in production."
                )

    if total_mib > MAX_TOTAL_MEMORY_MIB:
        violations.append(
            f"Total container RAM {total_mib:.1f} MiB exceeds budget {MAX_TOTAL_MEMORY_MIB:.1f} MiB."
        )

    monthly_eur = ESTIMATED_FIXED_INFRA_EUR + ESTIMATED_LLM_API_CAP_EUR
    if monthly_eur > MAX_MONTHLY_EUR:
        violations.append(
            f"Estimated monthly spend {monthly_eur:.2f} EUR exceeds cap {MAX_MONTHLY_EUR:.2f} EUR."
        )

    return violations, total_mib


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate production Docker & FinOps budget.")
    parser.add_argument(
        "--compose-file",
        type=Path,
        default=Path("compose.prod.yaml"),
        help="Path to compose.prod.yaml (or rendered merged YAML).",
    )
    args = parser.parse_args(argv)

    raw_data = yaml.safe_load(args.compose_file.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        print("ERROR: Compose file did not parse as a YAML mapping.", file=sys.stderr)
        return 1

    violations, total_mib = validate_production_spec(raw_data)
    if violations:
        for item in violations:
            print(f"[BUDGET/SECURITY FAIL] {item}", file=sys.stderr)
        return 1

    est_eur = ESTIMATED_FIXED_INFRA_EUR + ESTIMATED_LLM_API_CAP_EUR
    print(
        f"[OK] FinOps & Security gate passed: RAM={total_mib:.0f}/{MAX_TOTAL_MEMORY_MIB:.0f} MiB, "
        f"Est. Monthly Spend={est_eur:.2f}/{MAX_MONTHLY_EUR:.2f} EUR (shared Hetzner + Cloudflare)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
