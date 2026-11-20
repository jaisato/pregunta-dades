# ADR-0002: Servidor MCP Remoto y *Stateless* (Spec `2026-07-28`) frente a Sesiones SSE con Estado

- **Estado:** Aceptado
- **Fecha:** 2026-11-14
- **Autores:** Equipo `pregunta-dades`

## Contexto

Las primeras implementaciones del *Model Context Protocol* (2024–2025) dependían de conexiones SSE persistentes y sesiones en memoria (`Mcp-Session-Id`) fijadas a una instancia concreta (*sticky sessions*). En despliegues detrás de balanceadores L7 (`Caddy`, Cloudflare Edge, Kubernetes Ingress), esa afinidad de sesión complica el escalado horizontal, provoca caídas silenciosas en *rolling deploys* e impide cachear listados de herramientas y metadatos.

## Opciones Evaluadas

1. **MCP `2026-07-28` sobre Streamable HTTP 100 % *Stateless* (`POST /mcp`)** *(Elegida)*
2. **MCP sobre SSE con estado en memoria (`Mcp-Session-Id`) y afinidad por cookie/IP**
3. **API REST propietaria sin protocolo MCP**

## Decisión

Implementar un **servidor MCP remoto estrictamente *stateless*** sobre Streamable HTTP (`POST /mcp`) con `mcp>=2.3,<3`, sin sesiones en memoria, validado en CI y Docker Compose detrás de **Caddy en `round_robin` sobre 2 réplicas independientes (`mcp-1` y `mcp-2`)**.

## Detalles Clave de Diseño

- **Cero estado de sesión:** Ninguna herramienta (`list_metrics`, `query_metric`, `explain_lineage`, `preview_dimension_values`) almacena contexto entre peticiones. Cada llamada lleva su propia identidad OAuth 2.1 (`Authorization: Bearer <JWT>`).
- **Enrutado y negociación por cabeceras:** Validación de `MCP-Protocol-Version: 2026-07-28`, soporte de `Mcp-Method`, `Mcp-Name`, `Mcp-Param-*`, `X-Tenant-Id`, `X-Locale` y propagación W3C `traceparent` → `X-Trace-Id`.
- **Cacheabilidad criptográfica de listados:** Generación de `ETag` SHA-256 sobre `(catalog_version, scopes, allowed_regions, tenant_id, locale)` con soporte nativo `If-None-Match` → `304 Not Modified` coherente entre réplicas (`mcp-1` y `mcp-2`) y pistas `SEP-2549`.
- **OAuth 2.1 Resource Server normativo:** Descubrimiento RFC 9728 (`/.well-known/oauth-protected-resource`), verificación `RS256` JWKS, vinculación de audiencia RFC 8707 y autorización *step-up* (`403` `scope="lineage:read"`).

## Consecuencias

- **Positivas:** Escalado horizontal trivial sin *sticky sessions*, despliegues sin corte por digest inmutable, interoperabilidad nativa con clientes MCP modernos y ahorro de ancho de banda/CPU mediante `304 Not Modified`.
- **Compromisos aceptados:** Cada petición valida firma JWT (mitigado con caché en memoria del conjunto JWKS con refresco acotado) y exige que el cliente propague contexto de idioma/tenant por cabeceras o parámetros explícitos.
