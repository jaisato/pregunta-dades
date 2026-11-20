# ADR-0004: Docker Compose Multi-Entorno + Cloudflare Tunnel frente a Kubernetes (`k3s`)

- **Estado:** Aceptado
- **Fecha:** 2026-11-13
- **Autores:** Equipo `pregunta-dades`

## Contexto

El servicio debe operar con paridad exacta entre entorno local (Linux/WSL2) y una **VPS compartida existente de Hetzner** bajo un techo estricto de recursos (`<= 2,20 GiB` de RAM total para el stack completo y `<= 30 €/mes` de coste operativo incluyendo APIs LLM), exponiendo `https://pregunta-dades.jasato.com` sin colisionar con puertos ni contenedores de otros proyectos alojados en la misma máquina.

## Opciones Evaluadas

1. **Docker Engine + Docker Compose v2 (`compose.yaml` + `compose.local.yaml` + `compose.prod.yaml`) + Cloudflare Zero Trust Tunnel (`cloudflared`)** *(Elegida)*
2. **Clúster `k3s` en la VPS de Hetzner**
3. **PaaS serverless gestionado (Cloud Run / Fly.io)**

## Decisión

Desplegar con **Docker Compose v2** mediante composición de manifiestos (`compose.yaml` + overlay de entorno), imágenes inmutables promovidas por **digest SHA-256** desde GHCR (`ghcr.io/jaisato/pregunta-dades@sha256:...`), aislamiento por proyecto (`name: pregunta-dades`, red privada `pd_internal`, directorio `/opt/pregunta-dades`) y exposición exclusiva mediante **Cloudflare Zero Trust Tunnel (`cloudflared`) + Cloudflare Access**.

## Justificación

- **Presupuesto RAM FinOps (`1.920 / 2.252 MiB`):** Un plano de control `k3s` + `containerd` + Ingress consume ~`900–1.100 MiB` fijos antes de lanzar el primer pod, reduciendo a la mitad la memoria disponible en una VPS compartida. Docker Compose permite alojar `Cube Core` (`512 MiB`), 2 réplicas *stateless* (`2 × 384 MiB`), `Caddy` (`128 MiB`) y `cloudflared` (`128 MiB`) dentro de `1.920 MiB` auditados en CI por `scripts/check_budget.py`.
- **Cero puertos públicos en Hetzner:** `cloudflared` abre únicamente conexiones salientes (`443/TCP`, `7844/UDP+TCP`) hacia Cloudflare Edge, eliminando por diseño conflictos de puertos `80`/`443` con otros servicios de la VPS compartida y evitando exposición directa de la IP pública.
- **Operación simple y determinista:** `scripts/deploy_prod.sh` y `scripts/rollback_prod.sh` ofrecen promoción inmutable por digest, *smoke checks* internos y vuelta atrás atómica sin complejidad operativa de operadores Kubernetes.
- **Portabilidad futura preservada:** Al ser el servidor MCP 100 % *stateless* (`ADR-0002`) y los contenedores *read-only* sin privilegios (`uid 10001`), migrar este mismo artefacto OCI a Kubernetes o Cloud Run en el futuro no requiere cambios en el código de aplicación.

## Consecuencias

- **Positivas:** Coste fijo incremental de infraestructura `0,00 €/mes` sobre la VPS compartida, aislamiento total respecto a otros stacks, cero puertos abiertos y paridad local/producción idéntica.
- **Compromisos aceptados:** El escalado automático horizontal no es nativo de Compose; si el tráfico superara 2 réplicas en un solo nodo, el siguiente paso natural es desplegar la misma imagen OCI en un clúster Kubernetes/ECS sin modificar `src/`.
