# ==============================================================================
# pregunta-dades — Terraform Variables (Shared Hetzner VPS + Cloudflare Zero Trust)
# Default mode: create_hetzner_server = false (deploys onto existing shared VPS).
# ==============================================================================

variable "project_slug" {
  description = "Canonical slug for resource naming and labels."
  type        = string
  default     = "pregunta-dades"

  validation {
    condition     = can(regex("^[a-z0-9-]+$", var.project_slug))
    error_message = "project_slug must contain only lowercase letters, digits, and hyphens."
  }
}

variable "environment" {
  description = "Deployment environment label."
  type        = string
  default     = "production"
}

# ------------------------------------------------------------------------------
# Hetzner Cloud (Optional — disabled by default for shared VPS option)
# ------------------------------------------------------------------------------

variable "create_hetzner_server" {
  description = "Set true ONLY to provision a brand-new Hetzner Cloud VPS. Keep false to reuse the existing shared VPS."
  type        = bool
  default     = false
}

variable "create_hetzner_firewall" {
  description = "Create a dedicated zero-HTTP-ingress Hetzner Cloud firewall (enabled automatically when create_hetzner_server = true)."
  type        = bool
  default     = false
}

variable "hcloud_token" {
  description = "Hetzner Cloud API token (required only when create_hetzner_server or create_hetzner_firewall is true)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "hcloud_location" {
  description = "Hetzner Cloud datacenter location (EU)."
  type        = string
  default     = "nbg1"
}

variable "hcloud_server_type" {
  description = "Hetzner server flavor if provisioning a dedicated VPS (cx22 = 2 vCPU / 4 GB RAM, <= 5 EUR/mo)."
  type        = string
  default     = "cx22"
}

variable "hcloud_image" {
  description = "Base OS image for an optional dedicated Hetzner VPS."
  type        = string
  default     = "ubuntu-24.04"
}

variable "hcloud_ssh_key_names" {
  description = "Existing Hetzner Cloud SSH key names attached when create_hetzner_server = true."
  type        = list(string)
  default     = []
}

variable "admin_ssh_cidrs" {
  description = "Explicit admin CIDR allowlist for SSH port 22 if hcloud_firewall is managed here (never 0.0.0.0/0 by default)."
  type        = list(string)
  default     = []
}

# ------------------------------------------------------------------------------
# Cloudflare Zero Trust Tunnel, DNS & Access (pregunta-dades.jasato.com)
# ------------------------------------------------------------------------------

variable "cloudflare_api_token" {
  description = "Cloudflare API token with Zone DNS Edit, Account Tunnel Edit, and Access Apps & Policies Edit."
  type        = string
  sensitive   = true
}

variable "cloudflare_account_id" {
  description = "Cloudflare Account ID owning the Zero Trust organization."
  type        = string
}

variable "cloudflare_zone_id" {
  description = "Cloudflare DNS Zone ID for jasato.com."
  type        = string
}

variable "root_domain" {
  description = "Root DNS domain managed in Cloudflare."
  type        = string
  default     = "jasato.com"
}

variable "subdomain" {
  description = "Subdomain exposed via Cloudflare Tunnel."
  type        = string
  default     = "pregunta-dades"
}

variable "internal_caddy_origin_url" {
  description = "Internal Docker network URL for Caddy reverse proxy (never exposed on host ports)."
  type        = string
  default     = "http://caddy:8080"
}

variable "allowed_access_emails" {
  description = "Email addresses permitted through Cloudflare Access to interact with the protected demo UI."
  type        = list(string)
  default     = []
}

variable "access_session_duration" {
  description = "Cloudflare Access session duration."
  type        = string
  default     = "24h"
}

variable "enable_mcp_service_token_access" {
  description = "Create a dedicated Cloudflare Access Service Token for machine-to-machine CI/MCP smoke checks."
  type        = bool
  default     = true
}
