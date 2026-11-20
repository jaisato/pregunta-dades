SHELL := /usr/bin/env bash
.DEFAULT_GOAL := check

UV ?= uv

.PHONY: install bootstrap dbt-build dbt-test lint typecheck arch test cov eval prod-check backup-verify check local-up local-check local-down

install:
	$(UV) sync --frozen --all-groups || $(UV) sync --all-groups

bootstrap:
	chmod +x scripts/bootstrap_local.sh
	./scripts/bootstrap_local.sh

dbt-build:
	$(UV) run python scripts/build_warehouse.py

dbt-test: dbt-build

lint:
	$(UV) run ruff check src tests scripts evals
	$(UV) run ruff format --check src tests scripts evals

typecheck:
	$(UV) run mypy src tests scripts evals

arch:
	$(UV) run lint-imports

test:
	$(UV) run pytest

cov:
	$(UV) run pytest --cov --cov-report=term-missing

eval:
	$(UV) run python -m evals.runner --enforce-gates --output-md docs/eval-report.md --output-json evals/latest_summary.json

prod-check:
	bash -n scripts/*.sh
	$(UV) run python scripts/check_budget.py --compose-file compose.prod.yaml
	IMAGE_REF=ghcr.io/jaisato/pregunta-dades@sha256:0000000000000000000000000000000000000000000000000000000000000000 \
		CLOUDFLARE_TUNNEL_TOKEN=placeholder_token PD_CUBE_API_SECRET=placeholder_secret_minimum_32_bytes \
		docker compose -f compose.yaml -f compose.prod.yaml config >/dev/null
	docker compose -f compose.yaml -f compose.local.yaml config >/dev/null

backup-verify:
	chmod +x scripts/backup_prod.sh
	BACKUP_PASSPHRASE=local-verification-passphrase ./scripts/backup_prod.sh --backup-dir /tmp/pregunta-dades-backup-check --encrypt --verify-restore

check: dbt-build lint typecheck arch cov eval prod-check

local-up: bootstrap
	docker compose -f compose.yaml -f compose.local.yaml --env-file .env.local up -d --build

local-check:
	@for i in $$(seq 1 45); do \
		if curl -fsS http://127.0.0.1:18084/ready >/dev/null 2>&1; then \
			break; \
		fi; \
		sleep 1; \
	done
	curl -fsS http://127.0.0.1:18084/health
	@echo ""
	curl -fsS http://127.0.0.1:18084/ready
	@echo ""

local-down:
	docker compose -f compose.yaml -f compose.local.yaml down --remove-orphans
