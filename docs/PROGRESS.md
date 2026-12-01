# PonkiOS — Registro de progreso de la Fase 1

Mantenido por el coordinador. Solo recoge hechos verificados por el coordinador; `ROADMAP.md` refleja únicamente lo integrado en `main`.

**Última revisión:** 2026-12-01 · `main` = `736bb39` (Foundation fusionada, PR #1). Ningún módulo 01–04 integrado aún.

## Estado por módulo

| Módulo | Rama | HEAD | Estado | Verificación del coordinador |
|---|---|---|---|---|
| 00 Foundation | `ricardious/feat/foundation` | `736bb39` en `main`; `884253f` pendiente | Integrado + corrección pendiente | 52 pruebas; viabilidad local workerd ([evidencia 0001](evidence/0001-runtime-feasibility.md)); contratos 0.1.1 sin integrar |
| 01 Backend | `ricardious/feat/backend` | `a1cc5d0` | Aprobado por coordinador | ruff OK; 238 pruebas (+E2E postgres); alcance correcto; sin cambios de lockfile; B1 resuelto |
| 02 PostgreSQL | `ricardious/feat/postgresql` | `f0927f1` | Aprobado por coordinador | ruff OK; 122 pruebas contra PostgreSQL 18 real; migración Alembic 0001 |
| 03 Worker local | `ricardious/feat/local-worker` | `d659694` | Aprobado por coordinador | ruff OK; 137 pruebas; sin imports de `ponki_api`/asyncpg; credenciales 0600 |
| 04 Infraestructura | `ricardious/feat/infrastructure` | `d83eb78` | Aprobado por coordinador | ruff OK; 14 pruebas; límites de dependencias OK; SHA de acciones verificados; CI aún no ejecutado en GitHub |
| 05 Integración | — (sin worktree ni agente activo) | — | Pendiente de decisión del propietario | Fusión de prueba y E2E del coordinador (ver abajo) |

Los commits de 01–03 se reescribieron el 2026-12-01 para eliminar trailers `Co-Authored-By` (árbol idéntico verificado).

## Fusión de prueba (coordinador, no publicada) — 2026-12-01

`main` + foundation `3c4c211` + backend `a1cc5d0` + postgresql `f0927f1` + local-worker `d659694` + infrastructure `d83eb78`:

- Sin conflictos; ruff y formato OK; **398 pruebas OK, 0 omitidas** con PostgreSQL 18 real, + 14 de `infrastructure/tests`; límites de dependencias OK.
- **Workerd local** (`infrastructure/scripts/pywrangler.sh dev`, binding Hyperdrive local → base migrada con Alembic, `HyperdriveConnectionProvider`): E2E HTTP **11/11** (status `database: ok`, idempotencia, dos claims concurrentes de workers distintos → exactamente uno gana, LEASE_LOST para el otro worker, finalización idempotente, 403/401, docs deshabilitados).
- **Worker real** contra workerd: `ponki worker register` (credenciales 0700/0600) → `ponki jobs create` → `ponki worker start` reclama, ejecuta echo y completa → `ponki jobs show` devuelve `COMPLETED` con el resultado; parada limpia con SIGINT.
- Sin tokens en logs de workerd ni del worker.

## Criterios de aceptación de Foundation

| # | Criterio | Estado |
|---|---|---|
| 1 | FastAPI acepta un trabajo echo autenticado | Verificado (CPython y workerd local) |
| 2 | Persiste en PostgreSQL real | Verificado |
| 3 | Worker autorizado se registra, adquiere y ejecuta | Verificado con el CLI real contra workerd |
| 4 | Resultado persistido y consultable por API | Verificado |
| 5 | Worker desconectado no pierde trabajos; reserva expirada se recupera | Verificado en repositorio (02) + recuperación oportunista antes de cada claim; Cron Trigger pendiente |
| 6 | Resultado de reserva antigua rechazado | Verificado |
| 7 | Dos conexiones no adquieren la misma reserva | Verificado (PostgreSQL y vía API en workerd) |
| 8 | Token de worker no administra ni modifica trabajos ajenos | Verificado |
| 9 | Migraciones reproducibles y CI con PostgreSQL real | Local verificado; CI definido pero **no ejecutado en GitHub** |
| 10 | Compatibilidad cloud documentada | Local completa; **Cloudflare/Hyperdrive/Neon reales pendientes de autorización** |

## Bloqueos y decisiones abiertas

- ~~B1 — ConnectionProvider y cableado~~: resuelto por Backend en `a1cc5d0`; verificado en CPython y workerd local.
- ~~B2 — Infraestructura sin commit~~: resuelto en `d83eb78`.
- ~~C1 — `resolve_failure` reintentaba handlers no reintentables tras expirar la reserva~~ (detectado por PostgreSQL): corregido en contratos 0.1.1 (`884253f`); la implementación PostgreSQL ya era correcta.
- **B3 — Workstream de integración sin agente.** Decisión del propietario: reactivar un agente de integración o que el coordinador prepare la rama de integración.
- **D1 — Autorización de fusión** de 02, 03 (y 01, 04 tras resolver B1/B2) en una rama de integración y luego en `main`.
- **D2 — Validación cloud real** (cuentas Cloudflare/Neon, Hyperdrive `--caching-disabled`). Sin ella el criterio 10 queda pendiente y la Fase 2 no puede comenzar.
