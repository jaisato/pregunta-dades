"""Bootstrap composition root package."""

from __future__ import annotations

from pregunta_dades.bootstrap.container import Container, build_container, create_app
from pregunta_dades.bootstrap.settings import Settings

__all__ = ["Container", "Settings", "build_container", "create_app"]
