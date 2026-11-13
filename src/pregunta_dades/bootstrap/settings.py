"""Typed runtime configuration loaded from environment variables (PD_* prefix)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from pregunta_dades.domain.models import Locale


class Settings(BaseSettings):
    """Validated service settings for local, CI, and Hetzner production environments."""

    model_config = SettingsConfigDict(
        env_prefix="PD_",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    app_env: Literal["local", "ci", "production"] = "local"
    public_base_url: str = "http://127.0.0.1:18084"
    default_locale: Locale = Locale.CA
    duckdb_path: Path = Field(default=Path("warehouse/pregunta_dades.duckdb"))
    semantic_catalog_path: Path = Field(default=Path("semantic/catalog_i18n.yaml"))
    semantic_backend: Literal["duckdb", "cube"] = "duckdb"
    cube_api_url: str = "http://cube:4000/cubejs-api/v1"
    cube_api_secret: str = ""
    mcp_public_url: str = "http://127.0.0.1:18084/mcp"
    llm_provider: Literal["deterministic-stub", "inferagate", "gemini", "alia-40b", "ollama"] = (
        "deterministic-stub"
    )
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    otel_service_name: str = "pregunta-dades"
    otel_exporter_otlp_endpoint: str = ""
