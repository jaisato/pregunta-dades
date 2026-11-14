"""MCP 2026-07-28 conformity suite: multi-replica statelessness, headers, ETag/304, and OAuth 2.1 RS."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from mcp.client.caching import CacheConfig
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import HEADER_MISMATCH
from starlette.types import Receive, Send
from starlette.types import Scope as AsgiScope
from typer.testing import CliRunner

from pregunta_dades.adapters.auth_jwt import generate_rsa_private_key_b64
from pregunta_dades.bootstrap.container import build_container, create_app
from pregunta_dades.bootstrap.settings import Settings
from pregunta_dades.domain.models import RegionScope, Scope, SecurityPrincipal
from pregunta_dades.entrypoints.cli.main import build_cli

REPO_ROOT = Path(__file__).resolve().parents[2]
DUCKDB_PATH = REPO_ROOT / "warehouse" / "pregunta_dades.duckdb"
CATALOG_PATH = REPO_ROOT / "semantic" / "catalog_i18n.yaml"
PUBLIC_URL = "http://127.0.0.1:18084"
MCP_URL = f"{PUBLIC_URL}/mcp"


def _envelope_2026(
    req_id: int,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged_params: dict[str, Any] = dict(params or {})
    merged_params["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "conformity-suite", "version": "1.0.0"},
    }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": merged_params,
    }


def _mcp_headers(
    token: str,
    method: str,
    *,
    name: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if name is not None:
        headers["Mcp-Name"] = name
    if extra:
        headers.update(extra)
    return headers


@pytest.mark.integration
async def test_multi_replica_zero_session_affinity_and_etag_304() -> None:
    shared_key = generate_rsa_private_key_b64()
    cfg_1 = Settings(
        app_env="ci",
        replica_id="mcp-1",
        public_base_url=PUBLIC_URL,
        mcp_public_url=MCP_URL,
        duckdb_path=DUCKDB_PATH,
        semantic_catalog_path=CATALOG_PATH,
        semantic_backend="duckdb",
        oauth_dev_rsa_private_key_b64=shared_key,
    )
    cfg_2 = Settings(
        app_env="ci",
        replica_id="mcp-2",
        public_base_url=PUBLIC_URL,
        mcp_public_url=MCP_URL,
        duckdb_path=DUCKDB_PATH,
        semantic_catalog_path=CATALOG_PATH,
        semantic_backend="duckdb",
        oauth_dev_rsa_private_key_b64=shared_key,
    )
    app_1 = create_app(cfg_1)
    app_2 = create_app(cfg_2)

    async with (
        app_1.router.lifespan_context(app_1),
        app_2.router.lifespan_context(app_2),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app_1), base_url=PUBLIC_URL) as c1,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app_2), base_url=PUBLIC_URL) as c2,
    ):
        # Mint tokens on replica 1 and use them transparently across replica 1 AND replica 2
        tok_bcn = (await c1.post("/oauth/demo-token", json={"role": "barcelona_operator"})).json()[
            "access_token"
        ]
        tok_gir = (await c1.post("/oauth/demo-token", json={"role": "girona_operator"})).json()[
            "access_token"
        ]
        tok_pub = (await c2.post("/oauth/demo-token", json={"role": "public_analyst"})).json()[
            "access_token"
        ]
        tok_adm = (await c2.post("/oauth/demo-token", json={"role": "ops_admin"})).json()["access_token"]

        # 1. tools/list on mcp-1 -> 200 OK + strong ETag + SEP-2549 cache hints + NO Mcp-Session-Id
        r_list_1 = await c1.post(
            "/mcp",
            headers=_mcp_headers(tok_bcn, "tools/list", extra={"X-Locale": "ca"}),
            json=_envelope_2026(1, "tools/list"),
        )
        assert r_list_1.status_code == 200
        assert r_list_1.headers["x-mcp-replica"] == "mcp-1"
        assert "mcp-session-id" not in {k.lower() for k in r_list_1.headers}
        etag_bcn = r_list_1.headers["etag"]
        assert etag_bcn.startswith('"pd-')
        body_list_1 = r_list_1.json()["result"]
        assert len(body_list_1["tools"]) == 4
        assert body_list_1["ttlMs"] == 300_000
        assert body_list_1["cacheScope"] == "private"

        # 2. Conditional tools/list on mcp-2 with If-None-Match from mcp-1 -> 304 Not Modified!
        r_list_2 = await c2.post(
            "/mcp",
            headers=_mcp_headers(
                tok_bcn,
                "tools/list",
                extra={"X-Locale": "ca", "If-None-Match": etag_bcn},
            ),
            json=_envelope_2026(2, "tools/list"),
        )
        assert r_list_2.status_code == 304
        assert r_list_2.headers["x-mcp-replica"] == "mcp-2"
        assert r_list_2.content == b""

        # 3. Role isolation: ops_admin presenting barcelona_operator's ETag gets 200 (cache miss), NOT 304
        r_list_adm = await c2.post(
            "/mcp",
            headers=_mcp_headers(
                tok_adm,
                "tools/list",
                extra={"X-Locale": "ca", "If-None-Match": etag_bcn},
            ),
            json=_envelope_2026(3, "tools/list"),
        )
        assert r_list_adm.status_code == 200
        assert r_list_adm.headers["etag"] != etag_bcn

        # 4. list_metrics tool call on mcp-1 (22 metrics for public_analyst vs 25 for ops_admin) + 304 on mcp-2
        r_cat_pub = await c1.post(
            "/mcp",
            headers=_mcp_headers(
                tok_pub,
                "tools/call",
                name="list_metrics",
                extra={"Mcp-Param-Locale": "es"},
            ),
            json=_envelope_2026(
                4,
                "tools/call",
                {"name": "list_metrics", "arguments": {"locale": "es"}},
            ),
        )
        assert r_cat_pub.status_code == 200
        assert r_cat_pub.json()["result"]["structuredContent"]["count"] == 22
        etag_cat_pub = r_cat_pub.headers["etag"]

        r_cat_pub_304 = await c2.post(
            "/mcp",
            headers=_mcp_headers(
                tok_pub,
                "tools/call",
                name="list_metrics",
                extra={"Mcp-Param-Locale": "es", "If-None-Match": etag_cat_pub},
            ),
            json=_envelope_2026(
                5,
                "tools/call",
                {"name": "list_metrics", "arguments": {"locale": "es"}},
            ),
        )
        assert r_cat_pub_304.status_code == 304
        assert r_cat_pub_304.headers["x-mcp-replica"] == "mcp-2"

        # 5. Territorial RLS across replicas: barcelona_operator on mcp-1 vs girona_operator on mcp-2
        traceparent = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        r_q_bcn = await c1.post(
            "/mcp",
            headers=_mcp_headers(
                tok_bcn,
                "tools/call",
                name="query_metric",
                extra={"traceparent": traceparent, "X-Tenant-Id": "cat-transit-amb"},
            ),
            json=_envelope_2026(
                6,
                "tools/call",
                {
                    "name": "query_metric",
                    "arguments": {
                        "metrics": ["punctuality_rate_pct"],
                        "dimensions": ["region_scope"],
                    },
                },
            ),
        )
        assert r_q_bcn.status_code == 200
        assert r_q_bcn.headers["x-trace-id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
        sc_bcn = r_q_bcn.json()["result"]["structuredContent"]
        assert sc_bcn["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
        assert sc_bcn["governance_badge"] == "GOVERNED_METRIC"
        assert [row["region_scope"] for row in sc_bcn["rows"]] == ["barcelona_amb"]

        r_q_gir = await c2.post(
            "/mcp",
            headers=_mcp_headers(tok_gir, "tools/call", name="query_metric"),
            json=_envelope_2026(
                7,
                "tools/call",
                {
                    "name": "query_metric",
                    "arguments": {
                        "metrics": ["punctuality_rate_pct"],
                        "dimensions": ["region_scope"],
                    },
                },
            ),
        )
        assert r_q_gir.status_code == 200
        assert r_q_gir.headers["x-mcp-replica"] == "mcp-2"
        sc_gir = r_q_gir.json()["result"]["structuredContent"]
        assert [row["region_scope"] for row in sc_gir["rows"]] == ["girona"]
        assert sc_gir["rows"][0]["punctuality_rate_pct"] != sc_bcn["rows"][0]["punctuality_rate_pct"]


@pytest.mark.integration
async def test_official_mcp_sdk_client_2026_07_28_round_robin_across_replicas() -> None:
    shared_key = generate_rsa_private_key_b64()
    app_1 = create_app(
        Settings(
            app_env="ci",
            replica_id="mcp-1",
            public_base_url=PUBLIC_URL,
            mcp_public_url=MCP_URL,
            duckdb_path=DUCKDB_PATH,
            semantic_catalog_path=CATALOG_PATH,
            oauth_dev_rsa_private_key_b64=shared_key,
        )
    )
    app_2 = create_app(
        Settings(
            app_env="ci",
            replica_id="mcp-2",
            public_base_url=PUBLIC_URL,
            mcp_public_url=MCP_URL,
            duckdb_path=DUCKDB_PATH,
            semantic_catalog_path=CATALOG_PATH,
            oauth_dev_rsa_private_key_b64=shared_key,
        )
    )
    seen_replicas: list[str] = []
    call_counter = 0

    async def round_robin_asgi(scope: AsgiScope, receive: Receive, send: Send) -> None:
        nonlocal call_counter
        target = app_1 if call_counter % 2 == 0 else app_2
        call_counter += 1

        async def record_send(message: Any) -> None:
            if message["type"] == "http.response.start":
                for k, v in message.get("headers") or []:
                    if k.lower() == b"x-mcp-replica":
                        seen_replicas.append(v.decode("latin-1"))
            await send(message)

        await target(scope, receive, record_send)

    container = build_container(
        Settings(
            app_env="ci",
            public_base_url=PUBLIC_URL,
            mcp_public_url=MCP_URL,
            oauth_dev_rsa_private_key_b64=shared_key,
        )
    )
    admin_principal = SecurityPrincipal(
        subject="sdk-admin",
        display_name="SDK Admin",
        tenant_id="catalunya_ops",
        scopes=frozenset({Scope.METRICS_READ, Scope.LINEAGE_READ, Scope.METRICS_FINANCE}),
        allowed_regions=frozenset({RegionScope.ALL}),
    )
    token = container.oauth_service.mint_token(admin_principal)

    async with (
        app_1.router.lifespan_context(app_1),
        app_2.router.lifespan_context(app_2),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=round_robin_asgi),
            headers={"Authorization": f"Bearer {token}", "X-Locale": "ca"},
        ) as h2_client,
    ):
        transport = streamable_http_client(MCP_URL, http_client=h2_client)
        async with Client(
            transport,
            mode="2026-07-28",
            cache=CacheConfig(target_id="pd-cluster", partition="sdk-admin"),
        ) as mcp_client:
            tools_res_1 = await mcp_client.list_tools()
            assert len(tools_res_1.tools) == 4
            calls_after_first_list = len(seen_replicas)
            assert calls_after_first_list == 1

            # Second list_tools() is served directly from SEP-2549 client cache (0 extra network calls!)
            tools_res_2 = await mcp_client.list_tools()
            assert len(tools_res_2.tools) == 4
            assert len(seen_replicas) == calls_after_first_list

            # Tool calls with x-mcp-header arguments automatically emit Mcp-Param-* wire headers
            cat_res = await mcp_client.call_tool(
                "list_metrics",
                {"domain": "ops_finance", "locale": "es"},
            )
            assert cat_res.is_error is False
            assert cat_res.structured_content is not None
            assert cat_res.structured_content["count"] == 3

            dim_res = await mcp_client.call_tool(
                "preview_dimension_values",
                {"dimension_name": "line_id", "limit": 5},
            )
            assert dim_res.is_error is False
            assert dim_res.structured_content is not None
            assert len(dim_res.structured_content["values"]) >= 1

            q_res = await mcp_client.call_tool(
                "query_metric",
                {"metrics": ["estimated_delay_compensation_eur"], "granularity": "day", "limit": 5},
            )
            assert q_res.is_error is False

            lin_res = await mcp_client.call_tool(
                "explain_lineage",
                {"metric_name": "punctuality_rate_pct", "locale": "ca"},
            )
            assert lin_res.is_error is False
            assert lin_res.structured_content is not None
            assert lin_res.structured_content["dbt_tests_passed"] >= 10

            resources = await mcp_client.list_resources()
            assert len(resources.resources) == 1
            templates = await mcp_client.list_resource_templates()
            assert len(templates.resource_templates) == 1

            read_cat = await mcp_client.read_resource("semantic://catalog/metrics")
            assert "punctuality_rate_pct" in read_cat.contents[0].text  # type: ignore[union-attr]

            read_lin = await mcp_client.read_resource("semantic://metrics/punctuality_rate_pct/lineage")
            assert "fct_stop_punctuality" in read_lin.contents[0].text  # type: ignore[union-attr]

            prompts = await mcp_client.list_prompts()
            assert len(prompts.prompts) == 1
            prompt = await mcp_client.get_prompt(
                "governed_kpi_analysis",
                {"question": "Quina és la puntualitat?", "locale": "ca"},
            )
            assert "list_metrics" in prompt.messages[0].content.text  # type: ignore[union-attr]

        # Confirm round-robin alternated cleanly across BOTH stateless replicas!
        assert "mcp-1" in seen_replicas
        assert "mcp-2" in seen_replicas

        # Also verify legacy 2025-11-25 handshake compatibility on `/mcp/` (no 307 redirect!)
        legacy_transport = streamable_http_client(f"{MCP_URL}/", http_client=h2_client)
        async with Client(legacy_transport, mode="legacy") as legacy_client:
            legacy_tools = await legacy_client.list_tools()
            assert len(legacy_tools.tools) == 4


@pytest.mark.integration
async def test_header_mismatch_oauth_401_403_cls_sql_injection_and_catalog_etag_invalidation(
    tmp_path: Path,
) -> None:
    shared_key = generate_rsa_private_key_b64()
    temp_catalog = tmp_path / "catalog_i18n.yaml"
    temp_catalog.write_text(CATALOG_PATH.read_text(encoding="utf-8"), encoding="utf-8")

    cfg = Settings(
        app_env="ci",
        replica_id="mcp-1",
        public_base_url=PUBLIC_URL,
        mcp_public_url=MCP_URL,
        duckdb_path=DUCKDB_PATH,
        semantic_catalog_path=temp_catalog,
        oauth_dev_rsa_private_key_b64=shared_key,
    )
    app = create_app(cfg)
    container = build_container(cfg)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL) as client,
    ):
        # 1. RFC 9728 Protected Resource Metadata + JWKS endpoints
        meta_root = await client.get("/.well-known/oauth-protected-resource")
        meta_mcp = await client.get("/.well-known/oauth-protected-resource/mcp")
        jwks_resp = await client.get("/.well-known/jwks.json")
        assert meta_root.status_code == 200
        assert meta_mcp.status_code == 200
        assert meta_root.json()["resource"] == MCP_URL
        assert "metrics:read" in meta_mcp.json()["scopes_supported"]
        assert len(jwks_resp.json()["keys"]) == 1

        # Invalid demo-token role -> 400
        bad_role = await client.post("/oauth/demo-token", json={"role": "hacker"})
        assert bad_role.status_code == 400

        # 2. Missing or forged Bearer token -> 401 with RFC 9728 WWW-Authenticate resource_metadata
        r_no_auth = await client.post("/mcp", json=_envelope_2026(1, "tools/list"))
        assert r_no_auth.status_code == 401
        assert "resource_metadata=" in r_no_auth.headers["www-authenticate"]
        assert r_no_auth.headers["x-mcp-replica"] == "mcp-1"

        r_bad_auth = await client.post(
            "/mcp",
            headers={"Authorization": "Bearer forged.jwt.token"},
            json=_envelope_2026(2, "tools/list"),
        )
        assert r_bad_auth.status_code == 401

        # 3. Valid RS256 token WITHOUT metrics:read -> 403 Forbidden
        no_scope_token = container.oauth_service.mint_token(
            SecurityPrincipal(
                subject="noscope",
                display_name="No Scope",
                tenant_id="public",
                scopes=frozenset(),
                allowed_regions=frozenset({RegionScope.ALL}),
            )
        )
        r_no_scope = await client.post(
            "/mcp",
            headers=_mcp_headers(no_scope_token, "tools/list"),
            json=_envelope_2026(3, "tools/list"),
        )
        assert r_no_scope.status_code == 403

        # 4. Valid RS256 token with metrics:read ONLY -> list_metrics=200, explain_lineage=403 step-up!
        metrics_only_token = container.oauth_service.mint_token(
            SecurityPrincipal(
                subject="metrics-only",
                display_name="Metrics Only",
                tenant_id="barcelona_ops",
                scopes=frozenset({Scope.METRICS_READ}),
                allowed_regions=frozenset({RegionScope.BARCELONA_AMB}),
            )
        )
        r_stepup_tool = await client.post(
            "/mcp",
            headers=_mcp_headers(
                metrics_only_token,
                "tools/call",
                name="explain_lineage",
                extra={"Mcp-Param-Metric-Name": "punctuality_rate_pct"},
            ),
            json=_envelope_2026(
                4,
                "tools/call",
                {"name": "explain_lineage", "arguments": {"metric_name": "punctuality_rate_pct"}},
            ),
        )
        assert r_stepup_tool.status_code == 403
        assert 'scope="lineage:read"' in r_stepup_tool.headers["www-authenticate"]

        r_stepup_res = await client.post(
            "/mcp",
            headers=_mcp_headers(
                metrics_only_token,
                "resources/read",
                name="semantic://metrics/punctuality_rate_pct/lineage",
            ),
            json=_envelope_2026(
                5,
                "resources/read",
                {"uri": "semantic://metrics/punctuality_rate_pct/lineage"},
            ),
        )
        assert r_stepup_res.status_code == 403

        # 5. X-Tenant-Id spoofing -> 403 Forbidden
        r_spoof_tenant = await client.post(
            "/mcp",
            headers=_mcp_headers(
                metrics_only_token,
                "tools/list",
                extra={"X-Tenant-Id": "girona_ops"},
            ),
            json=_envelope_2026(6, "tools/list"),
        )
        assert r_spoof_tenant.status_code == 403

        # 6. 2026-07-28 HEADER_MISMATCH (400): Mcp-Method, Mcp-Name, and Mcp-Param-*
        pub_token = (await client.post("/oauth/demo-token", json={"role": "public_analyst"})).json()[
            "access_token"
        ]
        r_bad_method = await client.post(
            "/mcp",
            headers=_mcp_headers(pub_token, "prompts/list", extra={"If-None-Match": "*"}),
            json=_envelope_2026(7, "tools/list"),
        )
        assert r_bad_method.status_code == 400
        assert r_bad_method.json()["error"]["code"] == HEADER_MISMATCH

        r_bad_name = await client.post(
            "/mcp",
            headers=_mcp_headers(pub_token, "tools/call", name="query_metric"),
            json=_envelope_2026(8, "tools/call", {"name": "list_metrics", "arguments": {}}),
        )
        assert r_bad_name.status_code == 400

        r_missing_param_hdr = await client.post(
            "/mcp",
            headers=_mcp_headers(pub_token, "tools/call", name="list_metrics"),
            json=_envelope_2026(
                9,
                "tools/call",
                {"name": "list_metrics", "arguments": {"locale": "ca"}},
            ),
        )
        assert r_missing_param_hdr.status_code == 400

        # 7. CLS blocking ops_finance + RLS blocking unauthorized region + SQL injection resilience
        r_cls = await client.post(
            "/mcp",
            headers=_mcp_headers(pub_token, "tools/call", name="query_metric"),
            json=_envelope_2026(
                10,
                "tools/call",
                {"name": "query_metric", "arguments": {"metrics": ["estimated_delay_compensation_eur"]}},
            ),
        )
        assert r_cls.status_code == 200
        assert r_cls.json()["result"]["isError"] is True
        assert r_cls.json()["result"]["structuredContent"]["status"] == 403

        r_rls_block = await client.post(
            "/mcp",
            headers=_mcp_headers(metrics_only_token, "tools/call", name="query_metric"),
            json=_envelope_2026(
                11,
                "tools/call",
                {
                    "name": "query_metric",
                    "arguments": {
                        "metrics": ["punctuality_rate_pct"],
                        "filters": {"region_scope": "girona"},
                    },
                },
            ),
        )
        assert r_rls_block.json()["result"]["isError"] is True
        assert r_rls_block.json()["result"]["structuredContent"]["status"] == 403

        r_sqli = await client.post(
            "/mcp",
            headers=_mcp_headers(pub_token, "tools/call", name="query_metric"),
            json=_envelope_2026(
                12,
                "tools/call",
                {
                    "name": "query_metric",
                    "arguments": {
                        "metrics": ["punctuality_rate_pct"],
                        "dimensions": ["line_id"],
                        "filters": {"line_id": "R2' OR 1=1; DROP TABLE gold_smoke; --"},
                    },
                },
            ),
        )
        assert r_sqli.status_code == 200
        assert r_sqli.json()["result"]["isError"] is False
        assert r_sqli.json()["result"]["structuredContent"]["row_count"] == 0

        # 8. Catalog mutation invalidates ETag immediately
        r_before = await client.post(
            "/mcp",
            headers=_mcp_headers(pub_token, "tools/list"),
            json=_envelope_2026(13, "tools/list"),
        )
        etag_before = r_before.headers["etag"]

        # Mutate catalog file and build fresh stateless instance pointing to updated catalog
        temp_catalog.write_text(
            temp_catalog.read_text(encoding="utf-8") + "\n# catalog updated\n",
            encoding="utf-8",
        )
        app_reloaded = create_app(cfg)
        async with (
            app_reloaded.router.lifespan_context(app_reloaded),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_reloaded), base_url=PUBLIC_URL
            ) as c_reloaded,
        ):
            r_after = await c_reloaded.post(
                "/mcp",
                headers=_mcp_headers(pub_token, "tools/list", extra={"If-None-Match": etag_before}),
                json=_envelope_2026(14, "tools/list"),
            )
            assert r_after.status_code == 200
            assert r_after.headers["etag"] != etag_before

        # Prometheus metrics counter tracks MCP calls per replica
        prom_text = (await client.get("/metrics")).text
        assert 'pregunta_dades_mcp_requests_total{replica="mcp-1"' in prom_text

    # 9. Production mode disables /oauth/demo-token (403) + ephemeral /mcp fallback without lifespan
    prod_app = create_app(
        Settings(
            app_env="production",
            public_base_url="https://pregunta-dades.jasato.com",
            mcp_public_url="https://pregunta-dades.jasato.com/mcp",
            duckdb_path=DUCKDB_PATH,
            semantic_catalog_path=CATALOG_PATH,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app),
        base_url="https://pregunta-dades.jasato.com",
    ) as prod_client:
        r_prod_demo = await prod_client.post("/oauth/demo-token", json={"role": "public_analyst"})
        assert r_prod_demo.status_code == 403
        r_prod_mcp = await prod_client.post("/mcp", json=_envelope_2026(1, "tools/list"))
        assert r_prod_mcp.status_code == 401


def test_cli_mint_token_command() -> None:
    runner = CliRunner()
    container = build_container(Settings(app_env="ci", duckdb_path=DUCKDB_PATH))
    cli = build_cli(
        health_factory=lambda: container.health_service,
        semantic_factory=lambda: container.semantic_service,
        oauth_factory=lambda: container.oauth_service,
    )
    res_ok = runner.invoke(cli, ["mint-token", "--role", "barcelona_operator", "--ttl", "900"])
    assert res_ok.exit_code == 0
    parsed = json.loads(res_ok.stdout)
    assert parsed["role"] == "barcelona_operator"
    assert parsed["expires_in"] == 900
    assert parsed["access_token"].count(".") == 2

    res_bad = runner.invoke(cli, ["mint-token", "--role", "unknown_role"])
    assert res_bad.exit_code == 1

    cli_unwired = build_cli(health_factory=lambda: container.health_service)
    res_unwired = runner.invoke(cli_unwired, ["mint-token"])
    assert res_unwired.exit_code == 2
