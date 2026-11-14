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
    replica_id: str = "mcp-1"
    oauth_issuer_url: str = ""
    oauth_jwks_url: str = ""
    oauth_dev_issuer_enabled: bool | None = None
    oauth_dev_rsa_private_key_b64: str = ""
    mcp_allowed_hosts: tuple[str, ...] = ("*",)
    llm_provider: Literal["deterministic-stub", "inferagate", "gemini", "alia-40b", "ollama"] = (
        "deterministic-stub"
    )
    llm_model: str = ""
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_api_key: str = ""
    llm_timeout_seconds: float = 8.0
    llm_reformulate_narrative: bool | None = None
    otel_service_name: str = "pregunta-dades"
    otel_exporter_otlp_endpoint: str = ""
    otel_exporter_otlp_headers: str = ""

    @property
    def effective_oauth_issuer_url(self) -> str:
        """Return configured OAuth 2.1 issuer URL or fall back to `public_base_url`."""
        configured = self.oauth_issuer_url.strip()
        return configured.rstrip("/") if configured else self.public_base_url.rstrip("/")

    @property
    def effective_dev_issuer_enabled(self) -> bool:
        """Enable local RS256 demo token minting only outside `production` unless overridden."""
        if self.oauth_dev_issuer_enabled is not None:
            return self.oauth_dev_issuer_enabled
        return self.app_env != "production"
