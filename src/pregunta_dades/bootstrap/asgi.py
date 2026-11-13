"""Uvicorn ASGI target module (`pregunta_dades.bootstrap.asgi:app`)."""

from __future__ import annotations

from pregunta_dades.bootstrap.container import create_app

app = create_app()
