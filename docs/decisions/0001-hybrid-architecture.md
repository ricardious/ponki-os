# ADR-0001: Hybrid Cloud and Local Architecture

## Estado

Accepted — arquitectura híbrida y FastAPI. Runtime cloud preferido pendiente de validación.

## Contexto

PonkiOS necesita mantener la coordinación disponible aunque la PC esté apagada y ejecutar agentes CLI, navegador y procesos pesados en un entorno convencional. El propietario prioriza hosting gratuito y mínima infraestructura local.

## Decisión

Usar dos planos:

- Cloud: FastAPI, autenticación, trabajos, auditoría, scheduling, webhooks y dashboard futuro. Primera opción: Cloudflare Python Workers con ASGI nativo y Pywrangler; PostgreSQL mediante Hyperdrive según ADR-0002.
- Local: Python worker con HTTPX, Codex, OpenCode, Playwright y procesamiento autorizado. Conexión HTTPS saliente hacia la API. Sin puertos entrantes ni acceso directo a PostgreSQL.

Usar monorepo y contratos Pydantic compartidos. Uvicorn solo en desarrollo convencional o hosting ASGI compatible. No introducir servidores residentes dentro de Workers ni Kubernetes.

## Alternativas

Todo local (pierde disponibilidad con PC apagada); VPS dedicado (coste y mantenimiento); ejecución completamente cloud (credenciales, aislamiento y coste); hosting ASGI convencional (alternativa si Workers no resulta viable).

## Consecuencias

Menos servicios locales, sesiones sensibles en PC, ejecución desacoplada. Los trabajos locales dependen de PC disponible. La coordinación distribuida exige reservas, idempotencia y auditoría. Las cuotas y el runtime Python basado en WebAssembly pueden limitar compatibilidad y disponibilidad. No garantizar coste cero ni uptime absoluto.

## Validación pendiente

> Actualización 2026-11-30: FastAPI, Pydantic, asyncpg y empaquetado de contratos validados en workerd local; Hyperdrive real pendiente. Ver [ADR-0003](0003-runtime-and-packaging.md).

FastAPI y Pydantic en Pywrangler; empaquetado de contratos; conexión PostgreSQL mediante Hyperdrive; pruebas de echo, concurrencia, desconexión y recuperación; revisión de cuotas. Si falla el runtime, proponer hosting alternativo de FastAPI sin cambiar PostgreSQL. No realizar despliegues ni contratar servicios sin autorización.

## Referencias

- [ADR-0002](0002-database-selection.md)
- https://developers.cloudflare.com/workers/languages/python/packages/fastapi/
- https://developers.cloudflare.com/hyperdrive/examples/python-workers/
