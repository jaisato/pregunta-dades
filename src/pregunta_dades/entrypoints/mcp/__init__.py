"""MCP 2026-07-28 stateless entrypoint package."""

from pregunta_dades.entrypoints.mcp.etag import compute_mcp_list_etag
from pregunta_dades.entrypoints.mcp.server import build_mcp_http_app, build_mcp_server

__all__ = [
    "build_mcp_http_app",
    "build_mcp_server",
    "compute_mcp_list_etag",
]
