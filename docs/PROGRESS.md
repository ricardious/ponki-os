# PonkiOS — Registro de progreso

Mantenido por el coordinador. Solo recoge hechos verificados por el coordinador; `ROADMAP.md` refleja únicamente lo integrado en `main`.

**Última revisión:** 2026-12-05 · `main` = `92993c7` (PR #1–#24). Lo que falta está en [Pendientes](#pendientes).

## Fase 2 — Agent Engine

| Parte | Estado |
|---|---|
| ADR-0009 y ADR-0010 | Aceptados por el propietario el 2026-12-01 |
| Contratos 0.2.0, migración 0002, API de aprobación y artefactos | Implementados; suite completa 559 + 14 pruebas, 0 omitidas en la PC, con PostgreSQL 18 real |
| Migración 0002 en Neon y despliegue de la API 0.2.0 | Hechos el 2026-12-02 con autorización. La API 0.1.2 completó un `echo` sobre el esquema nuevo antes del despliegue; la 0.2.0 completó otro con `mi-pc` (`agent_codex`, `echo`). Sin ejecución de agentes en la nube |
| Aislamiento y proxy de red con lista permitida | Implementado y verificado en la PC ([evidencia 0005](evidence/0005-agent-isolation.md)) |
| Adaptadores Codex y OpenCode, artefactos y CLI | Implementados; binarios reales probados con un modelo falso ([evidencia 0006](evidence/0006-agent-adapters.md)) |
| Ejecución real con un modelo | Codex: una ejecución mínima correcta en local ([evidencia 0006](evidence/0006-agent-adapters.md)). OpenCode Go: otra igual. Escritura y tareas largas, sin probar con modelos reales |

## Fase 3 — Academic Integrations

Investigación con fuentes públicas hecha el 2026-12-02 ([evidencia 0007](evidence/0007-academic-access-research.md)); el servicio móvil de UEDi está activo. [ADR-0011](decisions/0011-academic-access-and-data.md) aceptado. Cliente de solo lectura `ponki academic` implementado; `login`, `sync`, `download` y `upcoming` (tablero) verificados con la cuenta real. PR #9 fusionado. Sincronización automática activa en la PC desde el 2026-12-02: temporizador systemd de usuario `ponki-academic-sync.timer`, cada 6 horas; primera ejecución del servicio correcta en 141 s, sin avisos. Entregas: [ADR-0012](decisions/0012-assignment-submissions.md) aceptado; `ponki academic submit` implementado y probado con un Moodle simulado y un `--check` real ([evidencia 0009](evidence/0009-submissions.md)); sin entrega real. Notas de estudio (parte de la Fase 5): [ADR-0013](decisions/0013-study-notes.md) aceptado; `ponki notes` implementado y probado con un PDF real ([evidencia 0008](evidence/0008-study-notes-pilot.md)). Pendiente de que el propietario valore las notas.

## Fase 4 — Communications

Alertas académicas por Telegram ([ADR-0014](decisions/0014-telegram-academic-alerts.md), aceptado con detalle): cambios tras cada sincronización, recordatorios 24 h y 3 h antes del cierre y resumen diario de 7 días, enviados desde la PC a un único chat. Primer envío real correcto el 2026-12-03 (un recordatorio y el resumen). Bot con IA ([ADR-0015](decisions/0015-telegram-bot-with-ai.md)): solo atiende el chat privado del propietario; comandos rápidos y preguntas respondidas por OpenCode en local, sin capacidad de actuar. `ponki bot ask` respondió una pregunta real en 18 s. Aprobaciones por Telegram ([ADR-0016](decisions/0016-telegram-approvals.md)): solo resultados de agentes en `WAITING_APPROVAL`, con código ligado a `result_sha256`; nunca entregas. Probadas con API simulada; sin aprobación real todavía. WhatsApp evaluado y descartado por ahora ([ADR-0017](decisions/0017-whatsapp-not-now.md)).

## Fase 5 — Academic Intelligence

- **Transcripciones de Drive** ([ADR-0018](decisions/0018-class-transcripts-from-drive.md)):
  - acceso con rclone de solo lectura;
  - la transcripción de Meet se extrae del MP4 y el video se borra;
  - los hablantes se anonimizan.
  - Verificado con una clase real de 111 min ([evidencia 0011](evidence/0011-class-transcripts.md)).
- **Notas de clase** (`ponki notes class`):
  - las clases de más de 60 min se procesan por partes;
  - cada clase tiene un resumen por minuto;
  - aceptan también clases en vivo.
  - OpenCode usa `--variant low`, porque el modelo agotaba la salida razonando ([ADR-0021](decisions/0021-long-classes-and-reasoning-effort.md)).
  - Verificado: 68 citas encontradas y 2 no, 14 preguntas y 12 tramos resumidos.
- **Fechas anunciadas en clase** ([ADR-0020](decisions/0020-class-announced-dates.md)): se extraen con una cita literal comprobada y se suman a los recordatorios, al resumen diario y al bot. Verificado con una clase real.
- **Clase en vivo** ([ADR-0019](decisions/0019-live-class-captions.md)):
  - la extensión `apps/meet-captions` lee los subtítulos de Meet;
  - `ponki classes live` envía alertas, resúmenes y un cierre por Telegram.
  - La ubicación de los subtítulos en la página se comprobó en una reunión de prueba. La prueba de extremo a extremo fue local.
  - **Sin clase real todavía.**
- **Base de conocimiento por curso** ([ADR-0022](decisions/0022-course-knowledge-base.md)):
  - `ponki notes map` y `ponki notes status` leen la bóveda en local (sin llamadas a modelos);
  - ordenan los conceptos por prerrequisitos (`Requiere` y `Es parte de`), listan fuentes, fechas próximas y huecos de repaso antes de cada parcial;
  - respetan ediciones manuales (van a `Propuestas/`) e incluyen notas propias del propietario.
  - **Pendiente de validar con la bóveda definitiva.**
- **Plan de estudio semanal y deduplicación de fechas** ([ADR-0023](decisions/0023-weekly-study-plan-and-dedupe.md)):
  - deduplicación conservadora en lectura entre fechas anunciadas en clase (`notices.json`) y tareas/eventos de UEDi en recordatorios, resumen diario, bot, mapas y plan semanal (sin borrar avisos);
  - `ponki notes plan`, `/plan` en Telegram (sin IA) y envío automático dominical desde `ponki academic alerts` una vez por semana ISO.
  - **Pendiente de validar durante una semana real de clases.**
- **Evaluación de `pgvector`** ([ADR-0024](decisions/0024-pgvector-not-now.md)): evaluado y descartado por ahora (aceptado por el propietario).
- **Instalación en otra PC:** [SETUP.md](SETUP.md) y plantillas en `infrastructure/systemd/`, idénticas a las instaladas.

## Fase 6 — Dashboard

- **Inicialización y plano de control web** (`apps/dashboard`, [ADR-0025](decisions/0025-hybrid-dashboard.md)):
  - React 19, TypeScript estricto, Vite, Tailwind CSS v4 (dark mode «terminal fósforo»: grafito cálido, rojo y verde CRT; vista de consola tipo tmux; responsive) y TanStack Query v5;
  - autenticación con token admin en `sessionStorage`, cliente HTTP tipado contra `packages/contracts`, CORS explícito por lista permitida en `apps/api` (`PONKI_CORS_ORIGINS`);
  - vistas en vivo del plano cloud: Overview, Aprobaciones (con artefactos y `result_sha256`), Agentes/Trabajos (crear, inspeccionar, cancelar), Workers (estado y registro), Actividad y Ajustes;
  - **puente local de solo lectura** (`ponki dashboard serve` y `ponki dashboard token` en `127.0.0.1:8766`, stdlib `asyncio` sin dependencias nuevas, validación de `Host`, `Origin` y token `0600`) conectando en vivo Cursos, Tareas deduplicadas, Calendario + Plan semanal, Conocimiento en Obsidian e Integraciones locales.
  - **Desplegado en producción** el 2026-12-05 con autorización en `https://ponki-dashboard.pages.dev` (Cloudflare Pages) y `PONKI_CORS_ORIGINS` activo en `https://ponki-api.vercel.app` ([evidencia 0012](evidence/0012-dashboard-deploy.md)). Pendiente de prueba interactiva del propietario con `ponki dashboard serve`.

## Fase 7 — Production (`v1.0.0`)

- **Revisión de seguridad y dependencias** ([evidencia 0013](evidence/0013-security-and-readiness.md)): `vitest` actualizado a `5.1.2` (`npm audit`: 0 vulnerabilidades), `SECURITY.md` creado y fronteras de confianza verificadas.
- **Monitoreo, copias de seguridad y recuperación:** `ponki doctor` (permisos `0600`, salud de API, frescura UEDi, bóveda, agentes y binarios), `ponki backup create/verify/restore` (manifiesto SHA-256, modo `0600`, sin secretos y protección contra tar-slip), plantilla `ponki-dashboard-bridge.service` y runbook [OPERATIONS.md](OPERATIONS.md).
- **Pendiente para etiquetar `v1.0.0`:** tareas del propietario (S1, S3, D4, primer respaldo cifrado) y validaciones con uso real.

## Pendientes

### Validaciones con uso real (para cerrar fases)

- Fase 3: primera entrega real con `ponki academic submit` (ADR-0012).
- Fase 4: primera aprobación real por Telegram (ADR-0016).
- Fase 5:
  - primera clase real con la extensión y `ponki classes live` (ADR-0019);
  - validar `ponki notes map` y `ponki notes status` con la bóveda definitiva (ADR-0022);
  - validar el plan de estudio semanal por Telegram y la deduplicación de fechas durante una semana real (ADR-0023);
  - después, aceptar o ajustar ADR-0019, ADR-0020, ADR-0021, ADR-0022 y ADR-0023, que siguen como «Propuesta».
- El propietario valora las notas de estudio y las pasa a su bóveda de Obsidian.

### Desarrollo (en orden sugerido)

1. Probar en el navegador `https://ponki-dashboard.pages.dev` con `ponki dashboard serve --origin https://ponki-dashboard.pages.dev` y aceptar o ajustar ADR-0025.
2. **Aplazado por el propietario:** cliente OAuth propio para Drive. rclone retira su `client_id` compartido durante 2026 (ADR-0018).
3. Fase 7 (producción: revisión de seguridad, cuotas, respaldos y release v1.0.0), con autorización del propietario.

### Del propietario (seguridad y operación)

- Revocar y reemplazar el token del bot de Telegram (S3: se compartió en una conversación).
- Rotar la contraseña de `neondb_owner` (S1).
- Respaldar `~/.config/ponki-cloud/cloud.env` fuera de la PC.
- Medir una semana de consumo de Vercel y Neon (D4).
- Cargar la extensión `apps/meet-captions` en el navegador (SETUP.md §7).
- Revisar las notas que quedaron en `Propuestas/` de la bóveda.

## Estado por módulo (Fase 1)

| Módulo | Rama | HEAD | Estado | Verificación del coordinador |
|---|---|---|---|---|
| 00 Foundation | `ricardious/feat/foundation` | `736bb39` en `main`; `884253f` pendiente | Integrado + corrección pendiente | 52 pruebas; viabilidad local workerd ([evidencia 0001](evidence/0001-runtime-feasibility.md)); contratos 0.1.1 sin integrar |
| 01 Backend | `ricardious/feat/backend` | `a1cc5d0` | Aprobado por coordinador | ruff OK; 238 pruebas (+E2E postgres); alcance correcto; sin cambios de lockfile; B1 resuelto |
| 02 PostgreSQL | `ricardious/feat/postgresql` | `f0927f1` | Aprobado por coordinador | ruff OK; 122 pruebas contra PostgreSQL 18 real; migración Alembic 0001 |
| 03 Worker local | `ricardious/feat/local-worker` | `d659694` | Aprobado por coordinador | ruff OK; 137 pruebas; sin imports de `ponki_api`/asyncpg; credenciales 0600 |
| 04 Infraestructura | `ricardious/feat/infrastructure` | `d83eb78` | Aprobado por coordinador | ruff OK; 14 pruebas; límites de dependencias OK; SHA de acciones verificados; CI aún no ejecutado en GitHub |
| 05 Integración | `ricardious/feat/integration` | ver `git log` | Integrado en `main` (PR #2) | 398 + 14 pruebas; E2E local y cloud |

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
| 3 | Worker autorizado se registra, adquiere y ejecuta | Verificado con el CLI real contra workerd y contra Cloudflare |
| 4 | Resultado persistido y consultable por API | Verificado |
| 5 | Worker desconectado no pierde trabajos; reserva expirada se recupera | Verificado en repositorio (02) y en la nube (`lease_expired` → `QUEUED` → `attempt 2` → `COMPLETED`); Cron Trigger pendiente |
| 6 | Resultado de reserva antigua rechazado | Verificado |
| 7 | Dos conexiones no adquieren la misma reserva | Verificado (PostgreSQL y vía API en workerd) |
| 8 | Token de worker no administra ni modifica trabajos ajenos | Verificado |
| 9 | Migraciones reproducibles y CI con PostgreSQL real | **Verificado**: CI de GitHub en PR #2 (run `46647056785`): 398 pruebas, 0 omitidas, con PostgreSQL 18; migraciones upgrade/downgrade/upgrade; bundle del Worker; lint y secretos. Migraciones también aplicadas en Neon |
| 10 | Compatibilidad cloud documentada | **Verificado** en Cloudflare + Hyperdrive (sin caché) + Neon ([evidencia 0002](evidence/0002-cloud-validation.md)); riesgo de CPU en Free ([ADR-0007](decisions/0007-workers-free-cpu-limit.md), propuesto) |

## Validación cloud — 2026-12-01

Neon `bold-paper-03255873` (PG 18) + Hyperdrive `55e8413f…` (caché desactivada) + Worker `ponki-api.ricardious.workers.dev`: E2E 11/11 en 7 de 8 ejecuciones (un 404 transitorio inmediatamente tras el primer deploy, atribuido a la versión provisional creada por `secret put`), worker real completó echo, recuperación de reserva verificada, `ponki_app` sin DDL, logs sin secretos. CPU por petición p50 18 ms / p90 31 ms frente a 10 ms del plan Free. Detalle: [evidencia 0002](evidence/0002-cloud-validation.md).

## Bloqueos y decisiones abiertas

- **D4 — Despliegue en Vercel** ([ADR-0008](decisions/0008-vercel-hosting-and-eco-polling.md)): desplegado con autorización y validado ([evidencia 0003](evidence/0003-vercel-validation.md)). Falta medir consumo una semana. El Worker `ponki-api` de Cloudflare se eliminó el 2026-12-02 con autorización del propietario, y la configuración de Hyperdrive también.
- **S2 — Privilegios de `ponki_app` en Neon:** tiene `DELETE` en las tablas de Fase 1 y escritura en `users` y `alembic_version`, por los privilegios por defecto de `app-grants.sql`; contradice el mínimo privilegio de `apps/api/migrations/README.md`. Las tablas de 0002 están bien. **Resuelto:** migración 0003 aplicada en Neon el 2026-12-02; un `echo` en la nube se completó después.
- **S1 — Rotar la contraseña de `neondb_owner`**, usada durante el aprovisionamiento.
- Cron Trigger para `recover_expired` (no bloquea la Fase 1).

### Resueltos

- ~~D3 — Límite de CPU de Workers Free~~: el propietario eligió Vercel (ADR-0008).
- ~~D1 — Merge a `main`~~: PR #2 y #3 fusionados por el propietario el 2026-12-01.
- ~~B4 — Push del CI bloqueado por scope `workflow`~~: el propietario renovó el token; PR #2 abierto con CI verde.
- ~~B1 — ConnectionProvider y cableado~~: resuelto por Backend en `a1cc5d0`; verificado en CPython y workerd local.
- ~~B2 — Infraestructura sin commit~~: resuelto en `d83eb78`.
- ~~C1 — `resolve_failure` reintentaba handlers no reintentables tras expirar la reserva~~ (detectado por PostgreSQL): corregido en contratos 0.1.1 (`884253f`); la implementación PostgreSQL ya era correcta.
- ~~B3 — Workstream de integración sin agente~~: el propietario autorizó que el coordinador integre.
- ~~D2 — Validación cloud real~~: autorizada y ejecutada el 2026-12-01.
