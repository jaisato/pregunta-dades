"""Stateless MCP 2026-07-28 gateway middleware: cryptographic list ETag/304, tenant & scope guards."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, Final

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.shared.inbound import InboundLadderRejection, classify_inbound_request
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as AsgiScope

from pregunta_dades.application.semantic import SemanticQueryService
from pregunta_dades.domain.models import Locale
from pregunta_dades.entrypoints.mcp.auth import extract_trace_id

_CACHEABLE_RPC_METHODS: Final = frozenset(
    {"tools/list", "resources/list", "resources/templates/list", "prompts/list"}
)
_VARY_HEADER: Final = "Authorization, MCP-Protocol-Version, Mcp-Method, Mcp-Name, X-Locale, X-Tenant-Id"


def compute_mcp_list_etag(
    *,
    catalog_version: str,
    scopes: list[str],
    allowed_regions: list[str],
    tenant_id: str,
    locale: Locale,
    rpc_method: str,
    tool_name: str,
    canonical_args: Mapping[str, Any],
) -> str:
    """Compute a strong, role-isolated SHA-256 ETag for MCP 2026-07-28 list responses."""
    material = json.dumps(
        {
            "catalog_version": catalog_version,
            "scopes": sorted(scopes),
            "regions": sorted(allowed_regions),
            "tenant_id": tenant_id,
            "locale": locale.value,
            "method": rpc_method,
            "tool": tool_name,
            "args": dict(canonical_args),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f'"pd-{digest}"'


_ENCODING_SUFFIXES: Final = ("-gzip", "-zstd", "-br", "-deflate")


def _if_none_match_hits(header_value: str | None, target_etag: str) -> bool:
    if not header_value:
        return False
    for candidate in header_value.split(","):
        cleaned = candidate.strip()
        if cleaned == "*":
            return True
        if cleaned.startswith("W/"):
            cleaned = cleaned[2:].strip()
        if cleaned == target_etag:
            return True
        if cleaned.startswith('"') and cleaned.endswith('"'):
            inner = cleaned[1:-1]
            for suffix in _ENCODING_SUFFIXES:
                if inner.endswith(suffix) and f'"{inner[: -len(suffix)]}"' == target_etag:
                    return True
    return False


def _append_missing_headers(
    headers: list[tuple[bytes, bytes]], extra: list[tuple[bytes, bytes]]
) -> list[tuple[bytes, bytes]]:
    present = {name.lower() for name, _ in headers}
    merged = list(headers)
    for name, value in extra:
        if name.lower() not in present:
            merged.append((name, value))
    return merged


class ReplicaAndTraceMiddleware:
    """Outermost ASGI wrapper attaching `X-MCP-Replica` and `X-Trace-Id` to all MCP responses."""

    def __init__(self, app: ASGIApp, *, replica_id: str) -> None:
        self._app = app
        self._replica_id = replica_id

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        raw_tp = next(
            (v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == b"traceparent"),
            None,
        )
        trace_id = extract_trace_id(raw_tp)

        async def wrapped_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = _append_missing_headers(
                    list(message.get("headers") or []),
                    [
                        (b"x-mcp-replica", self._replica_id.encode("latin-1")),
                        (b"x-trace-id", trace_id.encode("ascii")),
                    ],
                )
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, wrapped_send)


class McpStatelessGatewayMiddleware:
    """Enforces tenant header binding, OAuth step-up scopes, and ETag/304 caching on `/mcp`."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        semantic_service: SemanticQueryService,
        default_locale: Locale,
        replica_id: str,
        resource_metadata_url: str,
    ) -> None:
        self._app = app
        self._semantic = semantic_service
        self._default_locale = default_locale
        self._replica_id = replica_id
        self._resource_metadata_url = resource_metadata_url

    async def _send_forbidden(
        self,
        send: Send,
        *,
        error: str,
        description: str,
        required_scope: str | None = None,
        trace_id: str,
    ) -> None:
        parts = [f'error="{error}"', f'error_description="{description}"']
        if required_scope:
            parts.append(f'scope="{required_scope}"')
        parts.append(f'resource_metadata="{self._resource_metadata_url}"')
        www_auth = f"Bearer {', '.join(parts)}"
        payload = json.dumps({"error": error, "error_description": description}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                    (b"www-authenticate", www_auth.encode("latin-1")),
                    (b"x-mcp-replica", self._replica_id.encode("latin-1")),
                    (b"x-trace-id", trace_id.encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        req = Request(scope, receive)
        trace_id = extract_trace_id(req.headers.get("traceparent"))
        user = scope.get("user")
        if not isinstance(user, AuthenticatedUser):
            await self._app(scope, receive, send)
            return

        token = user.access_token
        claims = token.claims or {}
        token_tenant = str(claims.get("tenant_id") or "default")
        header_tenant = req.headers.get("x-tenant-id")
        if header_tenant and header_tenant.strip() and header_tenant.strip() != token_tenant:
            await self._send_forbidden(
                send,
                error="insufficient_scope",
                description="X-Tenant-Id header does not match authenticated token tenant_id",
                trace_id=trace_id,
            )
            return

        if req.method != "POST":
            await self._app(scope, receive, send)
            return

        body_bytes = await req.body()
        body_sent = False

        async def replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return await receive()

        decoded: Any = None
        try:
            decoded = json.loads(body_bytes)
        except ValueError:
            decoded = None

        etag_to_attach: str | None = None
        if isinstance(decoded, dict) and "id" in decoded:
            rpc_method = str(decoded.get("method") or "")
            raw_params = decoded.get("params")
            params_dict = raw_params if isinstance(raw_params, dict) else {}

            # Enforce OAuth 2.1 step-up scope 403 for lineage endpoints when token lacks lineage:read
            touches_lineage = (
                rpc_method == "tools/call" and params_dict.get("name") == "explain_lineage"
            ) or (rpc_method == "resources/read" and str(params_dict.get("uri") or "").endswith("/lineage"))
            if touches_lineage and "lineage:read" not in token.scopes:
                await self._send_forbidden(
                    send,
                    error="insufficient_scope",
                    description="Required scope: lineage:read",
                    required_scope="lineage:read",
                    trace_id=trace_id,
                )
                return

            tool_name = str(params_dict.get("name") or "") if rpc_method == "tools/call" else ""
            is_cacheable = rpc_method in _CACHEABLE_RPC_METHODS or (
                rpc_method == "tools/call" and tool_name == "list_metrics"
            )
            if is_cacheable:
                pv = req.headers.get("mcp-protocol-version")
                envelope_valid = True
                if pv is not None and pv not in HANDSHAKE_PROTOCOL_VERSIONS:
                    verdict = classify_inbound_request(decoded, headers=dict(req.headers))
                    if isinstance(verdict, InboundLadderRejection):
                        envelope_valid = False

                if envelope_valid:
                    raw_args = params_dict.get("arguments")
                    args_map = raw_args if isinstance(raw_args, dict) else {}
                    arg_locale = args_map.get("locale")
                    raw_loc = (
                        str(arg_locale)
                        if isinstance(arg_locale, str)
                        else (req.headers.get("x-locale") or req.headers.get("accept-language"))
                    )
                    resolved_locale = Locale.from_raw(raw_loc, default=self._default_locale)
                    canonical_args = {
                        str(k): v for k, v in args_map.items() if k in ("domain", "search", "locale")
                    }
                    etag_to_attach = compute_mcp_list_etag(
                        catalog_version=self._semantic.catalog_version,
                        scopes=list(token.scopes),
                        allowed_regions=[str(r) for r in (claims.get("allowed_regions") or [])],
                        tenant_id=token_tenant,
                        locale=resolved_locale,
                        rpc_method=rpc_method,
                        tool_name=tool_name,
                        canonical_args=canonical_args,
                    )
                    if _if_none_match_hits(req.headers.get("if-none-match"), etag_to_attach):
                        not_modified = Response(
                            status_code=304,
                            headers={
                                "ETag": etag_to_attach,
                                "Cache-Control": "private, max-age=60, must-revalidate",
                                "Vary": _VARY_HEADER,
                                "X-MCP-Replica": self._replica_id,
                                "X-Trace-Id": trace_id,
                            },
                        )
                        await not_modified(scope, replay_receive, send)
                        return

        async def wrapped_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                extra: list[tuple[bytes, bytes]] = [
                    (b"x-mcp-replica", self._replica_id.encode("latin-1")),
                    (b"x-trace-id", trace_id.encode("ascii")),
                ]
                if etag_to_attach is not None and message.get("status") == 200:
                    extra.extend(
                        [
                            (b"etag", etag_to_attach.encode("ascii")),
                            (b"cache-control", b"private, max-age=60, must-revalidate"),
                            (b"vary", _VARY_HEADER.encode("ascii")),
                        ]
                    )
                headers = _append_missing_headers(list(message.get("headers") or []), extra)
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, replay_receive, wrapped_send)
