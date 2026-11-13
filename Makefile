SHELL := /usr/bin/env bash
.DEFAULT_GOAL := check

UV ?= uv

.PHONY: install bootstrap lint typecheck arch test cov prod-check check local-up local-check local-down

install:
	$(UV) sync --frozen || $(UV) sync

bootstrap:
	chmod +x scripts/bootstrap_local.sh
	./scripts/bootstrap_local.sh

lint:
	$(UV) run ruff check src tests scripts
	$(UV) run ruff format --check src tests scripts

typecheck:
	$(UV) run mypy src tests scripts

arch:
	$(UV) run lint-imports

test:
	$(UV) run pytest

cov:
	$(UV) run pytest --cov --cov-report=term-missing

prod-check:
	$(UV) run python scripts/check_budget.py --compose-file compose.prod.yaml
	IMAGE_TAG=sha-ci-check CLOUDFLARE_TUNNEL_TOKEN=placeholder_token \
		docker compose -f compose.yaml -f compose.prod.yaml config >/dev/null
	docker compose -f compose.yaml -f compose.local.yaml config >/dev/null

check: lint typecheck arch cov prod-check

local-up: bootstrap
	docker compose -f compose.yaml -f compose.local.yaml --env-file .env.local up -d --build

local-check:
	@for i in $$(seq 1 30); do \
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
