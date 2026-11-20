# ==============================================================================
# Hetzner Cloud Resources (Opt-in: create_hetzner_server = false by default)
# Zero public HTTP/HTTPS ingress ports (no 80, no 443, no 18084).
# All public traffic enters exclusively through outbound cloudflared tunnel.
# ==============================================================================

locals {
  manage_hetzner_firewall = var.create_hetzner_server || var.create_hetzner_firewall
  hetzner_labels = {
    project     = var.project_slug
    environment = var.environment
    managed_by  = "terraform"
  }
}

resource "hcloud_firewall" "pregunta_dades_zero_web_ingress" {
  count  = local.manage_hetzner_firewall ? 1 : 0
  name   = "${var.project_slug}-zero-web-ingress"
  labels = local.hetzner_labels

  # Restrict SSH strictly to explicit admin CIDRs when provided.
  dynamic "rule" {
    for_each = length(var.admin_ssh_cidrs) > 0 ? [1] : []
    content {
      description = "SSH administration from explicit operator CIDRs only"
      direction   = "in"
      protocol    = "tcp"
      port        = "22"
      source_ips  = var.admin_ssh_cidrs
    }
  }

  # Outbound HTTPS (443) and QUIC (7844) for Cloudflare Tunnel, GHCR image pulls, and LLM APIs.
  rule {
    description     = "Outbound TCP HTTPS (GHCR, Cloudflare Edge, LLM APIs)"
    direction       = "out"
    protocol        = "tcp"
    port            = "443"
    destination_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    description     = "Outbound Cloudflare Tunnel QUIC/TCP 7844"
    direction       = "out"
    protocol        = "udp"
    port            = "7844"
    destination_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    description     = "Outbound Cloudflare Tunnel TCP fallback 7844"
    direction       = "out"
    protocol        = "tcp"
    port            = "7844"
    destination_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    description     = "Outbound DNS resolution"
    direction       = "out"
    protocol        = "udp"
    port            = "53"
    destination_ips = ["0.0.0.0/0", "::/0"]
  }
}

resource "hcloud_server" "pregunta_dades" {
  count       = var.create_hetzner_server ? 1 : 0
  name        = "${var.project_slug}-${var.environment}"
  server_type = var.hcloud_server_type
  image       = var.hcloud_image
  location    = var.hcloud_location
  ssh_keys    = var.hcloud_ssh_key_names
  labels      = local.hetzner_labels

  firewall_ids = local.manage_hetzner_firewall ? [hcloud_firewall.pregunta_dades_zero_web_ingress[0].id] : []

  public_net {
    ipv4_enabled = true
    ipv6_enabled = true
  }

  user_data = <<-CLOUDINIT
    #cloud-config
    package_update: true
    packages:
      - ca-certificates
      - curl
      - jq
      - openssl
    runcmd:
      - install -d -m 0750 /opt/${var.project_slug}
      - install -d -m 0750 /opt/${var.project_slug}/backups
      - install -d -m 0750 /opt/${var.project_slug}/.deploy_state
  CLOUDINIT
}
