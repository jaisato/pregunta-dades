# ==============================================================================
# Cloudflare Zero Trust Tunnel + Proxied DNS CNAME + Cloudflare Access
# Exposes https://pregunta-dades.jasato.com with zero open host ports on Hetzner.
# ==============================================================================

locals {
  fqdn = "${var.subdomain}.${var.root_domain}"
}

resource "random_id" "tunnel_secret" {
  byte_length = 32
}

resource "cloudflare_zero_trust_tunnel_cloudflared" "pregunta_dades" {
  account_id = var.cloudflare_account_id
  name       = "${var.project_slug}-${var.environment}"
  secret     = random_id.tunnel_secret.b64_std
  config_src = "cloudflare"
}

resource "cloudflare_zero_trust_tunnel_cloudflared_config" "pregunta_dades" {
  account_id = var.cloudflare_account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.pregunta_dades.id

  config {
    ingress_rule {
      hostname = local.fqdn
      service  = var.internal_caddy_origin_url

      origin_request {
        connect_timeout        = "10s"
        no_happy_eyeballs      = false
        keep_alive_connections = 32
      }
    }

    ingress_rule {
      service = "http_status:404"
    }
  }
}

resource "cloudflare_record" "pregunta_dades_cname" {
  zone_id = var.cloudflare_zone_id
  name    = var.subdomain
  type    = "CNAME"
  content = cloudflare_zero_trust_tunnel_cloudflared.pregunta_dades.cname
  proxied = true
  ttl     = 1
  comment = "Managed by Terraform: Cloudflare Tunnel for ${local.fqdn}"
}

resource "cloudflare_zero_trust_access_service_token" "ci_and_mcp" {
  count      = var.enable_mcp_service_token_access ? 1 : 0
  account_id = var.cloudflare_account_id
  name       = "${var.project_slug}-ci-smoke-and-mcp"
  duration   = "8760h"
}

resource "cloudflare_zero_trust_access_application" "pregunta_dades" {
  zone_id                    = var.cloudflare_zone_id
  name                       = "Pregunta-li a les dades (${var.environment})"
  domain                     = local.fqdn
  type                       = "self_hosted"
  session_duration           = var.access_session_duration
  auto_redirect_to_identity  = false
  http_only_cookie_attribute = true
  same_site_cookie_attribute = "lax"
}

resource "cloudflare_zero_trust_access_policy" "allow_maintainers" {
  count          = length(var.allowed_access_emails) > 0 ? 1 : 0
  application_id = cloudflare_zero_trust_access_application.pregunta_dades.id
  zone_id        = var.cloudflare_zone_id
  name           = "Allow authorized maintainers"
  precedence     = 1
  decision       = "allow"

  include {
    email = var.allowed_access_emails
  }
}

resource "cloudflare_zero_trust_access_policy" "allow_service_token" {
  count          = var.enable_mcp_service_token_access ? 1 : 0
  application_id = cloudflare_zero_trust_access_application.pregunta_dades.id
  zone_id        = var.cloudflare_zone_id
  name           = "Allow CI smoke checks and authenticated MCP clients via Service Token"
  precedence     = 2
  decision       = "non_identity"

  include {
    service_token = [cloudflare_zero_trust_access_service_token.ci_and_mcp[0].id]
  }
}
