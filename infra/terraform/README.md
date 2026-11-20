# Infraestructura como Código (`infra/terraform/`)

Módulo Terraform declarativo para exponer **`https://pregunta-dades.jasato.com`** sobre una **VPS compartida existente de Hetzner** sin abrir ningún puerto web entrante (`80`, `443`, `18084`) en el host.

## Recursos gestionados

| Recurso | Modo por defecto (`create_hetzner_server = false`) | Modo VPS dedicada (`create_hetzner_server = true`) |
| :--- | :---: | :---: |
| `cloudflare_zero_trust_tunnel_cloudflared` | Activo | Activo |
| `cloudflare_zero_trust_tunnel_cloudflared_config` (`http://caddy:8080`) | Activo | Activo |
| `cloudflare_record` (`CNAME pregunta-dades.jasato.com` proxied) | Activo | Activo |
| `cloudflare_zero_trust_access_application` + políticas + Service Token | Activo | Activo |
| `hcloud_firewall` (cero puertos HTTP/HTTPS entrantes) | Opcional (`create_hetzner_firewall`) | Activo |
| `hcloud_server` (`cx22`, Ubuntu 24.04, `nbg1`) | Desactivado | Activo |

## Uso paso a paso

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
chmod 600 terraform.tfvars
# Rellena cloudflare_api_token, cloudflare_account_id, cloudflare_zone_id y allowed_access_emails

terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -out=tfplan
```

> **Seguridad:** Revisa el plan y confirma los cambios antes de ejecutar `terraform apply tfplan`. Una vez aplicado, extrae el token del túnel y guárdalo únicamente en `/opt/pregunta-dades/.env.prod` (`chmod 600`):
>
> ```bash
> terraform output -raw cloudflare_tunnel_token
> ```
