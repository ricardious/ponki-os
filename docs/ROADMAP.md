# PonkiOS — Development Roadmap

- Versión: 0.9.0-rc
- Fase activa: Fase 7 — Production (v1.0.0)
- Estado: Fases 1–6 implementadas (API en Vercel, Dashboard en Cloudflare Pages); Fase 7 implementada en herramientas y documentación, pendiente de validaciones reales y rotación S1/S3 del propietario antes de etiquetar `v1.0.0`. Detalle en [PROGRESS.md](PROGRESS.md).

## Fase 1 — Foundation (v0.1.0)

Progreso detallado por módulo y criterios: [PROGRESS.md](PROGRESS.md). Aquí solo se marcan tareas integradas en `main`.

### 00 — Foundation / coordinador
- [x] Inspeccionar entorno y verificar documentación oficial. ([evidencia 0001](evidence/0001-runtime-feasibility.md))
- [x] Probar FastAPI + Python Workers + Hyperdrive + asyncpg + PostgreSQL; registrar evidencia y bloqueos. No desplegar sin autorización.
  - [x] Local: workerd (`pywrangler dev`) + binding Hyperdrive local + asyncpg 0.31 Pyodide + PostgreSQL 18, transacción y `SKIP LOCKED`.
  - [x] Bloqueo de empaquetado editable identificado y resuelto con `UV_NO_EDITABLE=1` ([ADR-0003](decisions/0003-runtime-and-packaging.md)).
  - [x] Cloudflare + Hyperdrive + Neon reales ([evidencia 0002](evidence/0002-cloud-validation.md)); riesgo de CPU en plan Free en [ADR-0007](decisions/0007-workers-free-cpu-limit.md).
- [x] Inicializar monorepo y uv; verificar empaquetado de contratos compartidos.
- [x] Configurar Ruff y Pytest.
- [x] Definir contratos Pydantic, interfaces de repositorio y endpoints compartidos. ([CONTRACTS.md](CONTRACTS.md))
- [x] Definir estrategia de autenticación, reservas y estados ([ADR-0005](decisions/0005-authentication-and-authorization.md), [ADR-0006](decisions/0006-job-lifecycle-leases-idempotency.md)); pendiente de revisión del propietario.

### 01 — Backend (después de contratos)
- [x] Implementar FastAPI, health, status y endpoints de workers/jobs.
- [x] Implementar autenticación, enrollment y autorización por propietario/reserva.
- [x] Añadir servicios, validación de errores y pruebas unitarias.

### 02 — PostgreSQL (después de contratos)
- [x] Crear migraciones Alembic para users, workers, worker_tokens, jobs y job_events.
- [x] Implementar repositorios asyncpg, SQL parametrizado y transacciones.
- [x] Implementar idempotencia, adquisición atómica, heartbeat de reserva, reintentos y recuperación.
- [x] Implementar auditoría y cancelación.
- [x] Validar restricciones e índices con PostgreSQL real.

### 03 — Worker local (después de contratos)
- [x] Implementar registro, HTTPX, polling, heartbeat y claim.
- [x] Implementar handler echo y reporte de resultados.
- [x] Implementar backoff, timeout, reconexión, concurrencia limitada y cancelación cooperativa.
- [x] Implementar CLI Typer/Rich y pruebas con mocks.

### 04 — Infraestructura (después de Foundation)
- [x] Preparar Pywrangler y binding Hyperdrive sin caché SQL (binding con id provisional; la configuración real se crea con `--caching-disabled`).
- [x] Separar dependencias runtime/migraciones/worker.
- [x] Documentar Neon, variables y secretos, sin crear credenciales reales.
- [x] Preparar PostgreSQL de pruebas y Docker Compose opcional para desarrollo.
- [x] Configurar GitHub Actions con PostgreSQL de servicio, lint y pruebas.
- [x] Revisar cuotas, polling adaptativo y alternativas de hosting si hay bloqueos.

### 05 — Integración (después de 01–04)
- [x] Integrar cambios revisados con autorización del propietario.
- [x] Validar end-to-end echo y persistencia en PostgreSQL real (CPython y workerd local; ver [PROGRESS.md](PROGRESS.md)).
- [x] Validar dos conexiones concurrentes, expiración y recuperación de reserva.
- [x] Validar idempotencia, cancelación y rechazo de resultados obsoletos.
- [x] Validar permisos, ausencia de secretos, aislamiento y logs.
- [x] Actualizar documentación de instalación y ejecución con comandos probados.
- [x] Registrar resultado de viabilidad cloud. Si no se puede probar por falta de permisos, mantener pendiente.

### Criterios de aceptación

Un administrador autenticado crea un trabajo echo, PostgreSQL lo conserva, un worker autorizado lo adquiere y ejecuta, la API devuelve el resultado persistido. La desconexión no pierde trabajos, dos workers no poseen simultáneamente la misma reserva vigente y los resultados obsoletos o ajenos son rechazados. Migraciones reproducibles, CI y pruebas reales de PostgreSQL; evidencia de compatibilidad cloud antes de declararla validada.

## Fase 2 — Agent Engine (v0.2.0)
- [x] Interfaz común de agentes.
- [x] Adaptadores Codex y OpenCode.
- [x] Ejecución aislada, límites de tiempo y cancelación.
- [x] Logs, resultados y artefactos.
- [x] Flujo de aprobación humana.

## Fase 3 — Academic Integrations (v0.3.0)
- [x] Investigar acceso autorizado a UEDi/Moodle.
- [x] Implementar Playwright local si procede. (No procede: ADR-0011.)
- [x] Gestionar sesiones locales.
- [x] Sincronizar cursos, tareas, fechas, calificaciones y materiales permitidos.
- [ ] Preparar y verificar entregas autorizadas.

## Fase 4 — Communications (v0.4.0)
- [x] Telegram: bot, notificaciones y comandos.
- [ ] Aprobaciones autenticadas.
- [x] Evaluar e integrar WhatsApp autorizado. (Evaluado; no procede por ahora: [evidencia 0010](evidence/0010-whatsapp-evaluation.md), [ADR-0017](decisions/0017-whatsapp-not-now.md).)

## Fase 5 — Academic Intelligence (v0.5.0)
- [ ] Integrar Google Calendar, Meet y Drive. (Meet y Drive hechos con rclone de solo lectura, ADR-0018, y subtítulos en vivo, ADR-0019. Calendar no lo necesita el propietario por ahora. Pendiente: cliente OAuth propio para Drive.)
- [x] Recuperar transcripciones autorizadas. ([ADR-0018](decisions/0018-class-transcripts-from-drive.md): transcripción de Meet incluida en las grabaciones compartidas.)
- [x] Generar resúmenes y extraer tareas y fechas. (Resumen por minuto en las notas de clase, [ADR-0021](decisions/0021-long-classes-and-reasoning-effort.md); fechas anunciadas en clase en los recordatorios, [ADR-0020](decisions/0020-class-announced-dates.md); ambos verificados con una clase real. El resumen en vivo de [ADR-0019](decisions/0019-live-class-captions.md) aún no se probó en una clase real.)
- [ ] Sistema de notas de estudio enlazadas en Obsidian (no simples resúmenes). (Implementado y probado con PDFs y clases reales, [ADR-0013](decisions/0013-study-notes.md); falta que el propietario lo valore y lo pase a su bóveda.)
- [ ] Base de conocimiento y planificación por curso.
- [x] Evaluar pgvector si la búsqueda semántica lo justifica. (Evaluado y descartado por ahora: [ADR-0024](decisions/0024-pgvector-not-now.md).)

## Fase 6 — Dashboard (v0.6.0)
- [ ] Inicializar React, Vite, TypeScript y Tailwind.
- [ ] Autenticación, overview, cursos, tareas y calendario.
- [ ] Gestión de agentes, workers, integraciones y aprobaciones.
- [ ] Conocimiento, actividad y ajustes.

## Fase 7 — Production (v1.0.0)
- [ ] Validación integral, revisión de seguridad y cuotas. (Auditoría completada y `npm audit` en 0 vulnerabilidades: [evidencia 0013](evidence/0013-security-and-readiness.md); pendientes medición semanal D4 y rotaciones S1/S3 del propietario.)
- [x] Monitoreo, copias de seguridad y recuperación. (`ponki doctor`, `ponki backup create/verify/restore`, plantilla `ponki-dashboard-bridge.service` y runbook [OPERATIONS.md](OPERATIONS.md).)
- [ ] Despliegue autorizado, documentación y release estable. (API en Vercel y Dashboard en Cloudflare Pages desplegados y verificados: [evidencia 0003](evidence/0003-vercel-validation.md), [evidencia 0012](evidence/0012-dashboard-deploy.md); falta cerrar checklist de `v1.0.0`.)

## Reglas

Completar fase actual antes de avanzar. Paralelizar solo tareas independientes; un coordinador actualiza archivos compartidos y roadmap. Marcar únicamente tareas verificadas. Documentar bloqueos y decisiones. No desplegar, fusionar main ni contratar servicios sin autorización.
