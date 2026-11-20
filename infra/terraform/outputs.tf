output "public_url" {
  description = "Public HTTPS URL fronted by Cloudflare Access and Cloudflare Tunnel."
  value       = "https://${var.subdomain}.${var.root_domain}"
}

output "mcp_endpoint_url" {
  description = "Public stateless MCP 2026-07-28 Streamable HTTP endpoint."
  value       = "https://${var.subdomain}.${var.root_domain}/mcp"
}

output "cloudflare_tunnel_id" {
  description = "Cloudflare Zero Trust Tunnel UUID."
  value       = cloudflare_zero_trust_tunnel_cloudflared.pregunta_dades.id
}

output "cloudflare_tunnel_cname" {
  description = "Target CNAME of the Cloudflare Tunnel."
  value       = cloudflare_zero_trust_tunnel_cloudflared.pregunta_dades.cname
}

output "cloudflare_tunnel_token" {
  description = "Secret token injected into /opt/pregunta-dades/.env.prod as CLOUDFLARE_TUNNEL_TOKEN."
  value       = cloudflare_zero_trust_tunnel_cloudflared.pregunta_dades.tunnel_token
  sensitive   = true
}

output "cloudflare_access_application_aud" {
  description = "Cloudflare Access JWT Audience (AUD) tag for optional upstream verification."
  value       = cloudflare_zero_trust_access_application.pregunta_dades.aud
}

output "cloudflare_service_token_client_id" {
  description = "CF-Access-Client-Id header for CI smoke checks and automated MCP clients."
  value       = var.enable_mcp_service_token_access ? cloudflare_zero_trust_access_service_token.ci_and_mcp[0].client_id : null
  sensitive   = true
}

output "cloudflare_service_token_client_secret" {
  description = "CF-Access-Client-Secret header for CI smoke checks and automated MCP clients."
  value       = var.enable_mcp_service_token_access ? cloudflare_zero_trust_access_service_token.ci_and_mcp[0].client_secret : null
  sensitive   = true
}

output "hetzner_server_ipv4" {
  description = "Public IPv4 of dedicated Hetzner VPS (null when create_hetzner_server = false)."
  value       = var.create_hetzner_server ? hcloud_server.pregunta_dades[0].ipv4_address : null
}
