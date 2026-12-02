# ADR-0007: Workers Free CPU Limit for the Python API

## Estado

**Superseded** por [ADR-0008](0008-vercel-hosting-and-eco-polling.md) (2026-12-01): el propietario eligió la opción D con Vercel.

## Contexto

La validación cloud ([evidencia 0002](../evidence/0002-cloud-validation.md)) funciona de punta a punta, pero el API (FastAPI + Pydantic + asyncpg sobre Pyodide) consume **p50 18 ms / p90 31 ms de CPU por petición** (máx. 485 ms en arranque en frío). El plan Workers Free permite 10 ms de CPU por petición HTTP, con tolerancia solo para excesos ocasionales; los excesos constantes terminan la petición (error 1102). El objetivo del proyecto es hosting gratuito y no contratar servicios sin aprobación.

Con el tráfico de Fase 1 (un usuario, un worker con polling cada ≥ 15 s) no se observó ninguna terminación, pero no hay garantía documentada de que se mantenga.

## Opciones

| Opción | Coste | Cambio | Riesgo |
|---|---|---|---|
| A. Mantener Free y medir | 0 | Ninguno; monitorizar `exceededCpu` en analíticas | Cortes intermitentes (1102) si Cloudflare aplica el límite de forma estricta; el worker los trata como errores reintentables |
| B. Workers Paid | Plan de pago de Cloudflare (verificar precio vigente) | Ninguno en código; `limits.cpu_ms` opcional | Coste mensual fijo; contradice "solo gratuito" |
| C. Reducir CPU en Workers | 0 | Perfilar; evitar trabajo por petición (validación de settings, construcción de modelos), reducir middleware; posible sustitución de FastAPI por el handler nativo en rutas calientes | Esfuerzo incierto; Pyodide añade sobrecoste base y puede no bajar de 10 ms |
| D. Hosting ASGI convencional (ADR-0001, alternativa prevista) | Depende del proveedor (algunos con capa gratuita) | `create_local_app` con uvicorn ya existe; mismo PostgreSQL/Neon | Nuevo proveedor, cold starts, mantenimiento |

## Recomendación del coordinador

**A ahora + C acotado**: mantener Free durante la Fase 1 y la Fase 2 temprana (tráfico mínimo), activar el seguimiento de `exceededCpu`, y dedicar una tarea pequeña de perfilado para reducir CPU por petición. Si aparecen terminaciones reales o el perfilado no baja de ~10 ms, decidir entre **B** (simplicidad) y **D** (coste cero), sin cambiar PostgreSQL/Neon.

## Consecuencias

No bloquea la Fase 1: los criterios de aceptación se verificaron en la nube. Sí condiciona la producción (Fase 7) y cualquier aumento de tráfico (mensajería en Fase 4).

## Referencias

- https://developers.cloudflare.com/workers/platform/limits/
- [ADR-0001](0001-hybrid-architecture.md), [ADR-0003](0003-runtime-and-packaging.md)
