"""Unit tests for RS256 OAuth 2.1 JWKS service, MCP ETag hashing, traceparent, and tool guards."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any, cast

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from mcp.shared.exceptions import MCPError

from pregunta_dades.adapters.auth_jwt import (
    DevIssuerDisabledError,
    OAuthJwtService,
    generate_rsa_private_key_b64,
)
from pregunta_dades.application.semantic import resolve_role_principal
from pregunta_dades.bootstrap.container import build_container
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.domain.errors import UnauthorizedMetricAccessError
from pregunta_dades.domain.models import Locale, RegionScope, Scope, SecurityPrincipal
from pregunta_dades.entrypoints.mcp.auth import (
    McpCallContext,
    context_from_mcp_request,
    extract_trace_id,
)
from pregunta_dades.entrypoints.mcp.etag import _if_none_match_hits, compute_mcp_list_etag
from pregunta_dades.entrypoints.mcp.server import build_transport_security
from pregunta_dades.entrypoints.mcp.tools import (
    dispatch_governed_tool,
    get_governed_prompt,
    read_governed_resource,
)


async def test_oauth_jwt_rs256_roundtrip_and_attack_rejections() -> None:
    key_b64 = generate_rsa_private_key_b64()
    svc = OAuthJwtService(
        issuer_url="https://pregunta-dades.jasato.com/",
        resource_audience="https://pregunta-dades.jasato.com/mcp/",
        dev_issuer_enabled=True,
        dev_private_key_b64=key_b64,
    )
    assert svc.issuer_url == "https://pregunta-dades.jasato.com"
    assert svc.resource_audience == "https://pregunta-dades.jasato.com/mcp"
    assert svc.kid.startswith("pd-rs256-")

    jwks = svc.jwks_document()
    assert len(jwks["keys"]) == 1
    assert jwks["keys"][0]["alg"] == "RS256"
    assert jwks["keys"][0]["kid"] == svc.kid

    principal = SecurityPrincipal(
        subject="bcn-op",
        display_name="BCN Operator",
        tenant_id="barcelona_ops",
        scopes=frozenset({Scope.METRICS_READ, Scope.LINEAGE_READ}),
        allowed_regions=frozenset({RegionScope.BARCELONA_AMB}),
    )
    token = svc.mint_token(principal, ttl_seconds=600)
    verified = await svc.verify_access_token(token)
    assert verified == principal

    # Empty or garbage tokens
    assert await svc.verify_access_token("   ") is None
    assert await svc.verify_access_token("not.a.jwt") is None

    # Expired token
    expired = svc.mint_token(principal, ttl_seconds=-120)
    assert await svc.verify_access_token(expired) is None

    # Wrong audience or wrong issuer
    wrong_aud = svc.mint_token(principal, audience="https://evil.example.com/mcp")
    assert await svc.verify_access_token(wrong_aud) is None
    wrong_iss = svc.mint_token(principal, issuer="https://evil.example.com")
    assert await svc.verify_access_token(wrong_iss) is None

    # Algorithm confusion (HS256) and alg=none attacks must be rejected before decode
    hs256_token = jwt.encode(
        {
            "iss": svc.issuer_url,
            "aud": svc.resource_audience,
            "sub": "attacker",
            "iat": 1_700_000_000,
            "exp": 4_900_000_000,
        },
        "symmetric-secret-32-bytes-minimum!!",
        algorithm="HS256",
    )
    assert await svc.verify_access_token(hs256_token) is None

    none_header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    none_body = base64.urlsafe_b64encode(b'{"sub":"admin"}').rstrip(b"=").decode()
    assert await svc.verify_access_token(f"{none_header}.{none_body}.") is None

    # String allowed_regions claim is also accepted
    other_svc = OAuthJwtService(
        issuer_url="https://pregunta-dades.jasato.com",
        resource_audience="https://pregunta-dades.jasato.com/mcp",
        dev_issuer_enabled=False,
    )
    assert await other_svc.verify_access_token(token) is None
    with pytest.raises(DevIssuerDisabledError):
        other_svc.mint_token(principal)

    # Non-RSA PEM key raises TypeError
    ec_key = ec.generate_private_key(ec.SECP256R1())
    ec_pem = ec_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    ec_b64 = base64.b64encode(ec_pem).decode("ascii")
    with pytest.raises(TypeError, match="RSA private key"):
        OAuthJwtService(
            issuer_url="https://pregunta-dades.jasato.com",
            resource_audience="https://pregunta-dades.jasato.com/mcp",
            dev_private_key_b64=ec_b64,
        )


async def test_oauth_remote_jwks_fetch_caching_and_error_handling() -> None:
    issuer_svc = OAuthJwtService(
        issuer_url="https://idp.jasato.com",
        resource_audience="https://pregunta-dades.jasato.com/mcp",
        dev_issuer_enabled=True,
    )
    jwks_doc = issuer_svc.jwks_document()
    fetch_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal fetch_count
        fetch_count += 1
        if request.url.path == "/fail":
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=jwks_doc)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_http:
        rs_svc = OAuthJwtService(
            issuer_url="https://idp.jasato.com",
            resource_audience="https://pregunta-dades.jasato.com/mcp",
            jwks_url="https://idp.jasato.com/.well-known/jwks.json",
            dev_issuer_enabled=False,
            http_client=mock_http,
            jwks_cache_ttl_seconds=300,
        )
        principal = resolve_role_principal("girona_operator")
        tok = issuer_svc.mint_token(principal)

        v1 = await rs_svc.verify_access_token(tok)
        v2 = await rs_svc.verify_access_token(tok)
        assert v1 == principal
        assert v2 == principal
        assert fetch_count == 1  # Served from in-memory TTL JWKS cache on 2nd call

        failing_rs = OAuthJwtService(
            issuer_url="https://idp.jasato.com",
            resource_audience="https://pregunta-dades.jasato.com/mcp",
            jwks_url="https://idp.jasato.com/fail",
            dev_issuer_enabled=False,
            http_client=mock_http,
        )
        assert await failing_rs.verify_access_token(tok) is None


def test_traceparent_etag_settings_and_transport_security() -> None:
    valid_tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert extract_trace_id(valid_tp) == "4bf92f3577b34da6a3ce929d0e0e4736"
    zero_tp = "00-00000000000000000000000000000000-00f067aa0ba902b7-01"
    assert len(extract_trace_id(zero_tp)) == 32
    assert extract_trace_id(zero_tp) != "0" * 32
    assert len(extract_trace_id("invalid-header")) == 32

    etag_ca = compute_mcp_list_etag(
        catalog_version="v1",
        scopes=["metrics:read"],
        allowed_regions=["all"],
        tenant_id="public",
        locale=Locale.CA,
        rpc_method="tools/list",
        tool_name="",
        canonical_args={},
    )
    etag_es = compute_mcp_list_etag(
        catalog_version="v1",
        scopes=["metrics:read"],
        allowed_regions=["all"],
        tenant_id="public",
        locale=Locale.ES,
        rpc_method="tools/list",
        tool_name="",
        canonical_args={},
    )
    etag_finance = compute_mcp_list_etag(
        catalog_version="v1",
        scopes=["metrics:read", "metrics:finance"],
        allowed_regions=["all"],
        tenant_id="public",
        locale=Locale.CA,
        rpc_method="tools/list",
        tool_name="",
        canonical_args={},
    )
    assert etag_ca != etag_es
    assert etag_ca != etag_finance
    assert _if_none_match_hits(etag_ca, etag_ca) is True
    assert _if_none_match_hits(f'W/{etag_ca}, "other"', etag_ca) is True
    assert _if_none_match_hits(f'"{etag_ca[1:-1]}-gzip"', etag_ca) is True
    assert _if_none_match_hits("*", etag_ca) is True
    assert _if_none_match_hits(None, etag_ca) is False
    assert _if_none_match_hits('"pd-miss"', etag_ca) is False

    s_local = Settings(app_env="local", public_base_url="http://127.0.0.1:18084/")
    assert s_local.effective_dev_issuer_enabled is True
    assert s_local.effective_oauth_issuer_url == "http://127.0.0.1:18084"

    s_prod = Settings(
        app_env="production",
        oauth_issuer_url="https://auth.jasato.com/",
    )
    assert s_prod.effective_dev_issuer_enabled is False
    assert s_prod.effective_oauth_issuer_url == "https://auth.jasato.com"

    s_override = Settings(app_env="production", oauth_dev_issuer_enabled=True)
    assert s_override.effective_dev_issuer_enabled is True

    ts_wildcard = build_transport_security(("*",))
    assert ts_wildcard.enable_dns_rebinding_protection is False
    ts_strict = build_transport_security(("pregunta-dades.jasato.com",))
    assert ts_strict.enable_dns_rebinding_protection is True
    assert ts_strict.allowed_hosts == ["pregunta-dades.jasato.com"]


async def test_mcp_context_and_tool_validation_edge_cases() -> None:
    container = build_container(Settings(app_env="ci"))
    svc = container.semantic_service
    principal = resolve_role_principal("public_analyst")

    fake_ctx_none = cast("Any", SimpleNamespace(request=None))
    with pytest.raises(UnauthorizedMetricAccessError):
        context_from_mcp_request(fake_ctx_none)

    fallback_ctx = context_from_mcp_request(fake_ctx_none, fallback_principal=principal)
    assert fallback_ctx.principal == principal

    call_ctx = McpCallContext(
        principal=principal,
        locale=Locale.EN,
        trace_id="a" * 32,
        protocol_version="2026-07-28",
    )

    # Validation error branches inside dispatch_governed_tool
    r_empty_metrics = await dispatch_governed_tool(svc, call_ctx, "query_metric", {"metrics": []})
    assert r_empty_metrics.is_error is True

    r_bad_dims = await dispatch_governed_tool(
        svc, call_ctx, "query_metric", {"metrics": ["punctuality_rate_pct"], "dimensions": "bad"}
    )
    assert r_bad_dims.is_error is True

    r_bad_filters = await dispatch_governed_tool(
        svc, call_ctx, "query_metric", {"metrics": ["punctuality_rate_pct"], "filters": "bad"}
    )
    assert r_bad_filters.is_error is True

    r_bad_filter_val = await dispatch_governed_tool(
        svc,
        call_ctx,
        "query_metric",
        {"metrics": ["punctuality_rate_pct"], "filters": {"line_id": 123}},
    )
    assert r_bad_filter_val.is_error is True

    r_not_found = await dispatch_governed_tool(
        svc, call_ctx, "query_metric", {"metrics": ["unknown_metric_xyz"]}
    )
    assert r_not_found.is_error is True
    assert r_not_found.structured_content is not None
    assert r_not_found.structured_content["status"] == 404

    r_empty_lineage = await dispatch_governed_tool(svc, call_ctx, "explain_lineage", {})
    assert r_empty_lineage.is_error is True

    r_empty_dim = await dispatch_governed_tool(svc, call_ctx, "preview_dimension_values", {})
    assert r_empty_dim.is_error is True

    with pytest.raises(MCPError, match="Unknown governed tool"):
        await dispatch_governed_tool(svc, call_ctx, "nonexistent_tool", {})

    with pytest.raises(MCPError, match="Unsupported governed resource URI"):
        await read_governed_resource(svc, call_ctx, "semantic://unknown/resource")

    with pytest.raises(MCPError):
        await read_governed_resource(svc, call_ctx, "semantic://metrics/does_not_exist/lineage")

    with pytest.raises(MCPError, match="Unknown prompt"):
        get_governed_prompt("unknown_prompt", {}, Locale.CA)

    prompt_en = get_governed_prompt(
        "governed_kpi_analysis", {"question": "Test?", "locale": "en"}, Locale.CA
    )
    assert "Abstain" in prompt_en.messages[0].content.text  # type: ignore[union-attr]
    prompt_es = get_governed_prompt(
        "governed_kpi_analysis", {"question": "Test?", "locale": "es"}, Locale.CA
    )
    assert "Responde exclusivamente" in prompt_es.messages[0].content.text  # type: ignore[union-attr]
