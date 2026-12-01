# Evidencia 0002 — Validación en Cloudflare + Hyperdrive + Neon reales

- Fecha: 2026-12-01
- Autor: coordinador Foundation, con autorización explícita del propietario.
- Código desplegado: rama `ricardious/feat/integration` (contratos 0.1.1, backend `a1cc5d0`, PostgreSQL `f0927f1`, worker `d659694`, infraestructura `d83eb78`).

## Recursos creados

| Recurso | Identificador | Configuración |
|---|---|---|
| Proyecto Neon (Free) | `bold-paper-03255873` (`ponki-os`) | PostgreSQL 18, `aws-us-east-1`, 0,25 CU, scale-to-zero |
| Base / roles | `ponki`; `ponki_migrator` (propietario, DDL), `ponki_app` (solo DML) | Creados por SQL según `infrastructure/docs/neon.md`; privilegios de `app-grants.sql`; `REVOKE ALL ON DATABASE ponki FROM PUBLIC` |
| Migraciones | Alembic `0001 (head)` | `infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head`, conexión directa con TLS |
| Hyperdrive | `55e8413f87164e9893ee667eaddb96d9` (`ponki-coordination`) | `caching.disabled: true`, `sslmode: require`, rol `ponki_app`, host directo (sin `-pooler`) |
| Worker | `ponki-api` → `https://ponki-api.ricardious.workers.dev` | `compatibility_date 2026-11-30`, binding `HYPERDRIVE`; secretos `PONKI_TOKEN_PEPPER`, `PONKI_ADMIN_TOKEN_HASH`, `PONKI_ADMIN_USER_ID` |

Los secretos (contraseñas de roles, pepper, token admin) se generaron localmente y solo existen en `~/.config/ponki-cloud/cloud.env` (0600) del propietario y en Cloudflare/Neon. No están en Git ni en logs.

## Resultados

| Prueba | Resultado |
|---|---|
| Bundle desplegado | 11 088,75 KiB / gzip 2 762,33 KiB (límite: 64 MiB sin comprimir) |
| `GET /health` | 200, 0,53–0,85 s desde la PC del propietario |
| `GET /api/v1/status` (admin, consulta a Neon vía Hyperdrive) | 200, `database: ok`; 0,36–1,53 s |
| E2E HTTP (`PonkiClient` real) | **11/11 en 7 de 8 ejecuciones**; la primera, inmediatamente después del deploy, recibió un 404 sin sobre de error en `complete` (ver incidencias) |
| Worker real (`ponki worker register / start`, `ponki jobs create / show`) | Echo `COMPLETED` y persistido en Neon |
| Recuperación de reserva | Trabajo de la ejecución fallida: `claimed` → `lease_expired` (recovery) → `QUEUED` → reclamado por el worker en `attempt 2` → `COMPLETED` |
| Mínimo privilegio | `ponki_app`: DML OK; `CREATE TABLE` y `DROP TABLE` denegados |
| Logs del Worker (`wrangler tail`, 70 peticiones) | 70 `outcome: ok`, 0 excepciones, 0 tokens o credenciales en logs |
| Tokens de prueba | 19 tokens de worker de prueba revocados al terminar (401 verificado) |

### Tiempo de CPU por petición (70 peticiones)

| min | p50 | p90 | máx. | > 10 ms |
|---|---|---|---|---|
| 3 ms | 18 ms | 31 ms | 485 ms (arranque en frío) | 58 de 70 |

Tiempo de pared: p50 163 ms, p90 380 ms, máx. 658 ms.

[Límites de Workers](https://developers.cloudflare.com/workers/platform/limits/) (consultado el 2026-12-01): Free = **10 ms de CPU por petición HTTP**, con "cierta flexibilidad" para excesos ocasionales; si se supera de forma constante, la ejecución se termina (error 1102, `exceededCpu`). Paid = 30 s por defecto. Free = 100 000 peticiones/día. Ninguna petición fue terminada durante la prueba, pero el p50 supera el límite de forma sistemática → **riesgo**: ver [ADR-0007](../decisions/0007-workers-free-cpu-limit.md).

## Incidencias

1. **404 transitorio tras el primer deploy.** `wrangler secret put` se ejecutó antes del primer `deploy`, lo que creó una versión `Upload` provisional del Worker (anterior al deploy, según `wrangler versions list`) seguida de tres versiones `Secret Change`. La primera E2E, lanzada nada más desplegar, recibió un 404 sin el sobre de error de la API (formato que la app nunca produce), coherente con una petición atendida por la versión provisional durante la propagación. Siete ejecuciones posteriores pasaron sin errores. **Regla:** en un Worker nuevo, `deploy` primero y `secret put` después, y esperar a que la versión esté activa antes de probar.
2. **Push a GitHub bloqueado:** el token OAuth de `gh` no tiene el scope `workflow`, necesario para subir `.github/workflows/ci.yml`. Requiere `gh auth refresh -h github.com -s workflow` por parte del propietario.

## Pendiente

- Decisión del propietario sobre el límite de CPU del plan Free (ADR-0007).
- Cron Trigger para `recover_expired` (hoy, recuperación oportunista antes de cada claim; también limitado a 10 ms en Free).
- Rotar la contraseña de `neondb_owner` (se usó durante el aprovisionamiento).
