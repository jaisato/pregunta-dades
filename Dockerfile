# syntax=docker/dockerfile:1.7

FROM ghcr.io/astral-sh/uv:0.6.14 AS uv_bin

FROM python:3.12-slim-bookworm AS builder
COPY --from=uv_bin /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --group dbt --no-install-project

COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --group dbt --no-editable


FROM python:3.12-slim-bookworm AS runtime

RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /data/warehouse \
    && chown -R 10001:10001 /data

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PD_DUCKDB_PATH="/data/warehouse/pregunta_dades.duckdb" \
    PD_SEMANTIC_CATALOG_PATH="/app/semantic/catalog_i18n.yaml"

WORKDIR /app
COPY --from=builder --chown=10001:10001 /app/.venv /app/.venv
COPY --chown=10001:10001 dbt /app/dbt
COPY --chown=10001:10001 semantic /app/semantic
COPY --chown=10001:10001 scripts/build_warehouse.py /app/scripts/build_warehouse.py

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).read()"]

CMD ["uvicorn", "pregunta_dades.bootstrap.asgi:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
