# ADR-0008: Vercel Hosting and Eco Polling

## Estado

**Accepted** por el propietario el 2026-12-01. Reemplaza a [ADR-0007](0007-workers-free-cpu-limit.md) y, cuando se valide el despliegue, la elección de Cloudflare Workers + Hyperdrive de [ADR-0001](0001-hybrid-architecture.md) y [ADR-0003](0003-runtime-and-packaging.md). PostgreSQL en Neon no cambia ([ADR-0002](0002-database-selection.md)).

## Contexto

- La API supera de forma sistemática los 10 ms de CPU por petición de Workers Free (p50 18 ms, [evidencia 0002](../evidence/0002-cloud-validation.md)).
- Neon Free da 100 CU-horas al mes por proyecto y suspende el compute tras 5 min sin actividad. Un worker que consulta cada 60 s lo mantiene siempre despierto: ~180 CU-h/mes a 0,25 CU.

## Decisión

1. **API en Vercel Functions (Hobby), región `iad1`**, junto a Neon `aws-us-east-1`. Entrypoint `apps/api/src/index.py`.
2. **Una conexión asyncpg por petición** (`DirectConnectionProvider`), con certificado y nombre de host verificados. Sin pool: una instancia congelada conservaría conexiones muertas cuando Neon se suspende. Host directo de Neon, sin `-pooler`.
3. **Modo ahorro en el worker**, activo por defecto: tras 10 min sin trabajos contacta con la API cada 30 min. El aviso de vida se envía junto a la consulta, para despertar la base una sola vez. `--no-eco` lo desactiva.
4. **«Revisar ahora»:** `ponki worker poke`, o `ponki jobs create` en la misma PC, toca un archivo local que el worker vigila. No usa red, PID ni señales.
5. **Ventana *online* de 120 s a 2100 s** (contratos 0.1.2). Sin cambios de esquema ni de formato en la API.
6. **Sin despliegues automáticos desde Git** (`git.deploymentEnabled: false`). Cada despliegue requiere autorización.

## Alternativas

- Cloudflare Workers Paid u optimización de CPU: coste fijo o resultado incierto.
- FastAPI Cloud Hobby: 180 horas de réplica al mes; no se encontró el tiempo de apagado por inactividad.
- Google Cloud Run: exige cuenta de facturación y cobra el exceso. Render: se duerme a los 15 min.
- Supabase en lugar de Neon: innecesario con el modo ahorro.

## Consecuencias

- Estimación en reposo 24/7: 48 consultas/día y ~30 CU-h/mes en Neon. Debe medirse.
- Un trabajo creado fuera de la PC puede esperar hasta ~33 min (30 min + 10 % de jitter). Una reserva vencida también puede tardar eso en recuperarse, porque la recuperación ocurre en el claim.
- Un worker apagado puede figurar *online* hasta 35 min. El dato es informativo; no interviene en reservas ni permisos.
- Vercel Hobby es solo para uso no comercial.
- El código de Cloudflare se conserva hasta validar Vercel; retirarlo requiere aprobación.

## Validación

- `vercel build` (CLI 68.2.0) sin cuenta ni despliegue: correcto, Python 3.14. Instaló `ponki-api` y `ponki-contracts` y el `asyncpg` nativo.
- Dependencias instaladas por ese build, servidas con uvicorn contra PostgreSQL 18 local: E2E HTTP 11/11.
- Worker real: un trabajo creado en la misma PC se ejecutó sin agotar una espera de 60 s; `poke` verificado.
- Despliegue real con Neon: E2E 11/11 en 5 de 5 ejecuciones y worker real ([evidencia 0003](../evidence/0003-vercel-validation.md)).
- **Pendiente:** contenido de los logs de Vercel, arranque en frío tras inactividad, CPU activa y CU-horas.

## Referencias

- https://vercel.com/docs/frameworks/backend/fastapi
- https://vercel.com/docs/functions/runtimes/python
- https://vercel.com/docs/plans/hobby
- https://neon.com/docs/introduction/plans
- [Guía de despliegue](../../infrastructure/docs/vercel.md)
