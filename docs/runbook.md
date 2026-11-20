# Runbook de Operación en Producción — `Pregunta-li a les dades` (`pregunta-dades`)

- **URL pública:** `https://pregunta-dades.jasato.com` (protegida por Cloudflare Access + Tunnel)
- **Endpoint MCP `2026-07-28`:** `https://pregunta-dades.jasato.com/mcp`
- **Directorio aislado en VPS compartida Hetzner:** `/opt/pregunta-dades`
- **Techo de memoria auditado:** `<= 1.920 / 2.252 MiB` (`compose.prod.yaml`)
- **Regla de aislamiento:** Nunca tocar contenedores, redes, volúmenes ni puertos de otros proyectos en la VPS compartida (`name: pregunta-dades`, red privada `pd_internal`, cero puertos publicados en el host).

---

## 1. Aprovisionamiento Inicial (Primera Vez)

### 1.1 Infraestructura Cloudflare (y Hetzner opcional) con Terraform

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
chmod 600 terraform.tfvars
# Completar: cloudflare_api_token, cloudflare_account_id, cloudflare_zone_id, allowed_access_emails
# Mantener create_hetzner_server = false para desplegar en la VPS compartida existente

terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -out=tfplan
# Revisar el plan detenidamente antes de aplicar:
terraform apply tfplan
```

Extraer secretos generados para `.env.prod` y GitHub Secrets (sin imprimir en logs compartidos):

```bash
terraform output -raw cloudflare_tunnel_token
terraform output -raw cloudflare_service_token_client_id
terraform output -raw cloudflare_service_token_client_secret
```

### 1.2 Preparación del Host Hetzner (`/opt/pregunta-dades`)

```bash
sudo install -d -m 0750 -o "$USER" -g "$USER" /opt/pregunta-dades
install -d -m 0700 /opt/pregunta-dades/.deploy_state /opt/pregunta-dades/backups
cp .env.prod.example /opt/pregunta-dades/.env.prod
chmod 600 /opt/pregunta-dades/.env.prod
```

Rellenar en `/opt/pregunta-dades/.env.prod`:
- `CLOUDFLARE_TUNNEL_TOKEN`: salida de `terraform output -raw cloudflare_tunnel_token`.
- `PD_CUBE_API_SECRET`: generar con `openssl rand -hex 32`.
- `PD_LLM_PROVIDER` (`inferagate` / `gemini` / `alia-40b` / `deterministic-stub`) + `PD_LLM_API_KEY`.
- `BACKUP_PASSPHRASE`: clave robusta de cifrado almacenada también fuera de la VPS.

### 1.3 Secretos en GitHub Actions (`Environment: production`)

Configurar en `Settings -> Environments -> production` del repositorio `jaisato/pregunta-dades`:

| Secreto | Propósito |
| :--- | :--- |
| `HETZNER_HOST` | IP o FQDN SSH de la VPS compartida |
| `HETZNER_USER` | Usuario dedicado con permisos sobre `/opt/pregunta-dades` y grupo `docker` |
| `HETZNER_SSH_PORT` | Puerto SSH (por defecto `22`) |
| `HETZNER_SSH_PRIVATE_KEY` | Clave privada Ed25519 exclusiva para despliegues CI |
| `HETZNER_KNOWN_HOSTS` | Huella `ssh-keyscan` fijada (`StrictHostKeyChecking=yes`) |
| `GHCR_READ_TOKEN` | PAT con permiso mínimo `read:packages` para `docker pull` en la VPS |
| `CF_ACCESS_CLIENT_ID` / `CF_ACCESS_CLIENT_SECRET` | Service Token de Cloudflare Access para verificación HTTPS externa |

---

## 2. Despliegue por Digest Inmutable y Verificación

### 2.1 Despliegue automatizado vía GitHub Actions

1. Crear etiqueta semántica (`git tag v1.0.0 && git push origin v1.0.0`) o lanzar manualmente el workflow **Deploy** (`.github/workflows/deploy.yml`).
2. El job `build-and-publish` ejecuta todos los gates (`dbt-build`, `ruff`, `mypy`, `lint-imports`, `pytest --cov`, `evals.runner --enforce-gates`, `check_budget.py`), publica la imagen en `ghcr.io/jaisato/pregunta-dades` con SBOM + provenance y exporta `ghcr.io/jaisato/pregunta-dades@sha256:...`.
3. El job `deploy-hetzner` sincroniza `compose.yaml`, `compose.prod.yaml`, `deploy/`, `semantic/` y `scripts/` a `/opt/pregunta-dades` y ejecuta `scripts/deploy_prod.sh --image-ref <digest>`.

### 2.2 Despliegue manual en la VPS

```bash
cd /opt/pregunta-dades
./scripts/deploy_prod.sh --image-ref "ghcr.io/jaisato/pregunta-dades@sha256:<64-hex>"
```

### 2.3 Verificación de Seguridad y Red (Cero Puertos Públicos)

```bash
# 1. Confirmar que el stack pregunta-dades no publica ningún puerto en el host
docker compose -f compose.yaml -f compose.prod.yaml --env-file .env.prod ps

# 2. Confirmar consumo de RAM dentro de presupuesto (<= 2.20 GiB)
docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}" \
  $(docker compose -f compose.yaml -f compose.prod.yaml --env-file .env.prod ps -q)

# 3. Smoke check interno vía Caddy
docker compose -f compose.yaml -f compose.prod.yaml --env-file .env.prod exec -T caddy \
  wget -q -O - http://127.0.0.1:8080/ready

# 4. Smoke check externo a través de Cloudflare Access
curl -fsS -H "CF-Access-Client-Id: $CF_ACCESS_CLIENT_ID" \
  -H "CF-Access-Client-Secret: $CF_ACCESS_CLIENT_SECRET" \
  https://pregunta-dades.jasato.com/ready
```

---

## 3. Rollback Atómico

Si el despliegue detecta fallo en `/ready` o `/.well-known/oauth-protected-resource`, `deploy_prod.sh` dispara el rollback automáticamente. Para ejecutarlo manualmente en cualquier momento:

```bash
cd /opt/pregunta-dades
# Vuelta inmediata al digest anterior verificado en .deploy_state/previous_image_ref:
./scripts/rollback_prod.sh

# O a un digest específico del historial (.deploy_state/deploy_history.log):
./scripts/rollback_prod.sh --target-image-ref "ghcr.io/jaisato/pregunta-dades@sha256:<digest-anterior>"
```

---

## 4. Copias de Seguridad Cifradas y Restauración Verificada

### 4.1 Backup cifrado con verificación automática de integridad

```bash
cd /opt/pregunta-dades
set -a && source .env.prod && set +a
./scripts/backup_prod.sh --encrypt --verify-restore --retention 7
```

Se recomienda programar un `cron` diario a las `03:15 UTC`:

```cron
15 3 * * * cd /opt/pregunta-dades && set -a && . ./.env.prod && set +a && /opt/pregunta-dades/scripts/backup_prod.sh --encrypt --verify-restore --retention 7 >> /opt/pregunta-dades/backups/backup.log 2>&1
```

### 4.2 Procedimiento de Restauración

```bash
cd /opt/pregunta-dades
ARCHIVE="/opt/pregunta-dades/backups/pregunta-dades-backup-YYYYMMDDTHHMMSSZ.tar.gz.enc"
sha256sum -c "${ARCHIVE}.sha256"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 -in "${ARCHIVE}" -out /tmp/pd-restore.tar.gz -pass env:BACKUP_PASSPHRASE
mkdir -p /tmp/pd-restore && tar -C /tmp/pd-restore -xzf /tmp/pd-restore.tar.gz
(cd /tmp/pd-restore && sha256sum -c SHA256SUMS)
```

---

## 5. Rotación de Secretos y Claves

| Secreto | Cadencia | Procedimiento sin Corte |
| :--- | :---: | :--- |
| `PD_CUBE_API_SECRET` | 90 días | Generar nuevo `openssl rand -hex 32` en `.env.prod` y ejecutar `docker compose ... up -d cube app app-replica` |
| `CLOUDFLARE_TUNNEL_TOKEN` | 180 días | `terraform apply -replace=random_id.tunnel_secret`, actualizar `.env.prod` y recrear `cloudflared` |
| Claves JWT / JWKS | 90 días | Publicar nuevo `kid` en el IdP JWKS (`PD_OAUTH_JWKS_URL`) durante 24 h antes de retirar el `kid` anterior |
| `PD_LLM_API_KEY` | 90 días | Rotar clave en InferaGate / Google AI Studio, actualizar `.env.prod` y recrear `app` + `app-replica` |

---

## 6. Diagnóstico Rápido de Incidentes (*Troubleshooting*)

| Síntoma | Causa Probable | Acción Inmediata |
| :--- | :--- | :--- |
| `502 Bad Gateway` en `pregunta-dades.jasato.com` | `cloudflared` desconectado o `caddy` no saludable | Revisar `docker compose ... logs --tail=80 cloudflared caddy` y confirmar `CLOUDFLARE_TUNNEL_TOKEN` |
| `/ready` devuelve `503` con `duckdb` o `semantic_catalog` en `false` | `warehouse-init` no finalizó correctamente | Ejecutar `docker compose ... up warehouse-init` y verificar `manifest.json` en `pd_warehouse` |
| `401 Unauthorized` en `POST /mcp` | Falta Bearer JWT, audiencia distinta a `https://pregunta-dades.jasato.com/mcp` o `kid` expirado | Consultar `/.well-known/oauth-protected-resource` y validar `aud`/`iss`/`exp` del token |
| `403 Forbidden` con `insufficient_scope` | Usuario sin `metrics:finance`, `lineage:read` o `sql:sandbox` | Comportamiento normativo CLS/RLS; verificar scopes del token OAuth |
| Aumento de latencia LLM o cuota agotada | Proveedor primario lento o *rate-limited* | Cambiar `PD_LLM_PROVIDER=deterministic-stub` o `ollama` en `.env.prod` y reiniciar `app`/`app-replica` (el catálogo determinista mantiene `94,00 %` de accuracy a `0,00 €`) |
