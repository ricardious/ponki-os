# PonkiOS — Registro de progreso de la Fase 1

Mantenido por el coordinador. Solo recoge hechos verificados por el coordinador; `ROADMAP.md` refleja únicamente lo integrado en `main`.

**Última revisión:** 2026-12-01 · `main` = `736bb39` (Foundation fusionada, PR #1).

## Estado por módulo

| Módulo | Rama | HEAD | Estado | Verificación del coordinador |
|---|---|---|---|---|
| 00 Foundation | `ricardious/feat/foundation` | `736bb39` en `main`; `884253f` pendiente | Integrado + corrección pendiente | 52 pruebas; viabilidad local workerd ([evidencia 0001](evidence/0001-runtime-feasibility.md)); contratos 0.1.1 sin integrar |
| 01 Backend | `ricardious/feat/backend` | `a1ef4e5` | Revisado; **bloqueo B1 abierto** | ruff OK; 231 pruebas; alcance correcto; sin cambios de lockfile |
| 02 PostgreSQL | `ricardious/feat/postgresql` | `f0927f1` | Aprobado por coordinador | ruff OK; 122 pruebas contra PostgreSQL 18 real; migración Alembic 0001 |
| 03 Worker local | `ricardious/feat/local-worker` | `d659694` | Aprobado por coordinador | ruff OK; 137 pruebas; sin imports de `ponki_api`/asyncpg; credenciales 0600 |
| 04 Infraestructura | `ricardious/feat/infrastructure` | `d83eb78` | Aprobado por coordinador | ruff OK; 14 pruebas; límites de dependencias OK; SHA de acciones verificados; CI aún no ejecutado en GitHub |
| 05 Integración | — (sin worktree ni agente activo) | — | No iniciado | Fusión de prueba del coordinador (ver abajo) |

Los commits de 01–03 se reescribieron el 2026-12-01 para eliminar trailers `Co-Authored-By` (árbol idéntico verificado).

## Fusión de prueba (coordinador, no publicada)

`main` + backend + postgresql + local-worker + infrastructure + foundation (`884253f`) en un worktree temporal:

- Sin conflictos; ruff y formato OK; **386 pruebas** OK (incluidas las de PostgreSQL real) + 14 de `infrastructure/tests`.
- Límites de dependencias (`check_dependency_boundaries.py`) OK.
- E2E de humo con app real + repositorios PostgreSQL + `PonkiClient` real y un provider temporal: **15/15** (registro, idempotencia, claim exclusivo, heartbeat de reserva, finalización idempotente, reserva obsoleta → 409, worker en ruta admin → 403, cancelación, resultado persistido, 401 sin token).

## Criterios de aceptación de Foundation

| # | Criterio | Estado |
|---|---|---|
| 1 | FastAPI acepta un trabajo echo autenticado | Verificado en E2E de prueba; falta cableado real (B1) |
| 2 | Persiste en PostgreSQL real | Verificado (E2E de prueba, pruebas 02) |
| 3 | Worker autorizado se registra, adquiere y ejecuta | Registro/claim/complete verificados vía cliente; bucle completo del worker solo con API simulada |
| 4 | Resultado persistido y consultable por API | Verificado en E2E de prueba |
| 5 | Worker desconectado no pierde trabajos; reserva expirada se recupera | Verificado a nivel de repositorio (02); recuperación oportunista antes de cada claim; Cron pendiente |
| 6 | Resultado de reserva antigua rechazado | Verificado (02 y E2E) |
| 7 | Dos conexiones no adquieren la misma reserva | Verificado con conexiones reales (00, 02) |
| 8 | Token de worker no administra ni modifica trabajos ajenos | Verificado (matriz de autorización 01, E2E 403, aislamiento 02) |
| 9 | Migraciones reproducibles y CI con PostgreSQL real | Local verificado; CI definido (04) pero sin ejecutar en GitHub |
| 10 | Compatibilidad cloud documentada | Local documentada; Cloudflare/Neon reales pendientes de autorización |

## Bloqueos y decisiones abiertas

- **B1 — ConnectionProvider y cableado (Backend).** No existe provider real (pool asyncpg en CPython ni conexión por petición a Hyperdrive en Workers); `create_app()` arranca sin `repository_factory`. Asignado a Backend (WORKSTREAMS 01.5). Despachado el 2026-12-01.
- ~~B2 — Infraestructura sin commit~~: resuelto en `d83eb78`.
- ~~C1 — `resolve_failure` reintentaba handlers no reintentables tras expirar la reserva~~ (detectado por PostgreSQL): corregido en contratos 0.1.1 (`884253f`); la implementación PostgreSQL ya era correcta.
- **B3 — Workstream de integración sin agente.** Decisión del propietario: reactivar un agente de integración o que el coordinador prepare la rama de integración.
- **D1 — Autorización de fusión** de 02, 03 (y 01, 04 tras resolver B1/B2) en una rama de integración y luego en `main`.
- **D2 — Validación cloud real** (cuentas Cloudflare/Neon, Hyperdrive `--caching-disabled`). Sin ella el criterio 10 queda pendiente y la Fase 2 no puede comenzar.
