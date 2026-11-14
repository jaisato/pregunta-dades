"""OAuth 2.1 TokenVerifier bridge and request-scoped MCP context extraction (tenant, locale, trace)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from mcp.server import ServerRequestContext
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken

from pregunta_dades.application.ports import OAuthTokenPort
from pregunta_dades.domain.errors import UnauthorizedMetricAccessError
from pregunta_dades.domain.models import Locale, RegionScope, Scope, SecurityPrincipal

_W3C_TRACEPARENT_RE = re.compile(
    r"^[0-9a-f]{2}-(?P<trace_id>[0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$",
    re.IGNORECASE,
)


def extract_trace_id(traceparent: str | None) -> str:
    """Extract the 32-hex trace_id from W3C `traceparent`, or mint a fresh trace identifier."""
    if traceparent:
        match = _W3C_TRACEPARENT_RE.match(traceparent.strip())
        if match:
            trace_id = match.group("trace_id").lower()
            if trace_id != "0" * 32:
                return trace_id
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class McpCallContext:
    """Per-request governance context reconstructed purely from HTTP headers + verified JWT."""

    principal: SecurityPrincipal
    locale: Locale
    trace_id: str
    protocol_version: str


class OAuthMcpTokenVerifier:
    """Adapts `OAuthTokenPort` to the official MCP SDK `TokenVerifier` protocol."""

    def __init__(self, oauth_port: OAuthTokenPort) -> None:
        self._oauth = oauth_port

    async def verify_token(self, token: str) -> AccessToken | None:
        principal = await self._oauth.verify_access_token(token)
        if principal is None:
            return None
        return AccessToken(
            token=token,
            client_id=principal.subject,
            subject=principal.subject,
            resource=self._oauth.resource_audience,
            scopes=sorted(s.value for s in principal.scopes),
            claims={
                "iss": self._oauth.issuer_url,
                "name": principal.display_name,
                "tenant_id": principal.tenant_id,
                "allowed_regions": sorted(r.value for r in principal.allowed_regions),
            },
        )


def principal_from_access_token(access_token: AccessToken) -> SecurityPrincipal:
    """Reconstruct an immutable `SecurityPrincipal` from a verified MCP `AccessToken`."""
    claims = access_token.claims or {}
    valid_scopes = {s.value for s in Scope}
    valid_regions = {r.value for r in RegionScope}

    scopes = frozenset(Scope(s) for s in access_token.scopes if s in valid_scopes)
    raw_regions = claims.get("allowed_regions") or []
    regions = frozenset(RegionScope(str(r)) for r in raw_regions if str(r) in valid_regions)
    subject = access_token.subject or access_token.client_id
    display_name = str(claims.get("name") or subject)
    tenant_id = str(claims.get("tenant_id") or "default")
    return SecurityPrincipal(
        subject=subject,
        display_name=display_name,
        tenant_id=tenant_id,
        scopes=scopes,
        allowed_regions=regions,
    )


def context_from_mcp_request(
    ctx: ServerRequestContext[Any],
    *,
    default_locale: Locale = Locale.CA,
    fallback_principal: SecurityPrincipal | None = None,
) -> McpCallContext:
    """Extract authenticated principal, locale, and W3C trace ID from a stateless MCP request."""
    request = ctx.request
    if request is None:
        if fallback_principal is None:
            raise UnauthorizedMetricAccessError("*", ("metrics:read",))
        return McpCallContext(
            principal=fallback_principal,
            locale=default_locale,
            trace_id=extract_trace_id(None),
            protocol_version="2026-07-28",
        )

    user = request.scope.get("user")
    if not isinstance(user, AuthenticatedUser):
        raise UnauthorizedMetricAccessError("*", ("metrics:read",))

    principal = principal_from_access_token(user.access_token)
    raw_locale = request.headers.get("x-locale") or request.headers.get("accept-language")
    locale = Locale.from_raw(raw_locale, default=default_locale)
    trace_id = extract_trace_id(request.headers.get("traceparent"))
    protocol_version = request.headers.get("mcp-protocol-version") or "2026-07-28"
    return McpCallContext(
        principal=principal,
        locale=locale,
        trace_id=trace_id,
        protocol_version=protocol_version,
    )
