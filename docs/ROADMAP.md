# PonkiOS — Development Roadmap

- Versión publicada: **`v2.1.1`**
- Fases activas: **Fase 7** (cierre del propietario) y **Versión 2** (abajo)
- Estado: Fases 1–6 implementadas y desplegadas (API en Vercel con auto-deploy, Neon PostgreSQL 18 en rev. `0007`, Dashboard en Cloudflare Pages con auto-deploy); Fase 7 implementada en herramientas y CI/CD, pendiente de validaciones en uso real y rotaciones de seguridad del propietario antes de etiquetar `v1.0.0`. Detalle en [PROGRESS.md](PROGRESS.md).

## Fase 1 — Foundation (`v0.1.0`)
- [x] Monorepo `uv`, contratos Pydantic compartidos, Ruff, Pytest y límites de dependencias ([CONTRACTS.md](CONTRACTS.md)).
- [x] Autenticación, enrollment, autorización por propietario/reserva y auditoría ([ADR-0005](decisions/0005-authentication-and-authorization.md), [ADR-0006](decisions/0006-job-lifecycle-leases-idempotency.md)).
- [x] PostgreSQL 18, migraciones Alembic reproducibles, adquisición atómica `FOR UPDATE SKIP LOCKED`, heartbeats, reintentos y recuperación.
- [x] Worker local (`ponki`), CLI Typer/Rich y flujo `echo` verificado de extremo a extremo.
- [x] Hosting cloud validado en Vercel Functions + Neon ([ADR-0008](decisions/0008-vercel-hosting-and-eco-polling.md), [evidencia 0003](evidence/0003-vercel-validation.md)).

## Fase 2 — Agent Engine (`v0.2.0`)
- [x] Interfaz común de agentes y adaptadores Codex y OpenCode ([ADR-0010](decisions/0010-agent-jobs-approvals-artifacts.md)).
- [x] Ejecución aislada con `bwrap` + `pasta`, proxy con lista permitida, límites de tiempo y cancelación ([ADR-0009](decisions/0009-agent-isolation.md)).
- [x] Artefactos verificados por SHA-256 y flujo de aprobación humana (`WAITING_APPROVAL`).

## Fase 3 — Academic Integrations (`v0.3.0`)
- [x] Acceso autorizado a UEDi/Moodle por servicio móvil oficial y sesiones locales `0600` ([ADR-0011](decisions/0011-academic-access-and-data.md)).
- [x] Sincronización de cursos, tareas, tablero, calificaciones y materiales (`ponki academic`).
- [x] Entregas confirmadas con verificación byte a byte (`ponki academic submit`, [ADR-0012](decisions/0012-assignment-submissions.md)) y respaldo automático preautorizado a `T - 10 min` con guía de estudio ([ADR-0028](decisions/0028-auto-draft-and-deadline-fallback-submission.md)) — *pendiente de primera prueba en UEDi real*.

## Fase 4 — Communications (`v0.4.0`)
- [x] Telegram: alertas académicas, formato HTML seguro, bot privado con OpenCode y comandos deterministas ([ADR-0014](decisions/0014-telegram-academic-alerts.md), [ADR-0015](decisions/0015-telegram-bot-with-ai.md), [ADR-0026](decisions/0026-telegram-html-formatting.md)).
- [x] Aprobaciones y controles autenticados desde Telegram (`/aprobar`, `/rechazar`, `/entregar`, `/cancelar`, `/repasar`, `/cancelarquiz`, `/correrquiz`, `/practicar`, `/quiz`).
- [x] WhatsApp evaluado y descartado ([ADR-0017](decisions/0017-whatsapp-not-now.md)).

## Fase 5 — Academic Intelligence (`v0.5.0`)
- [x] Transcripciones anonimizadas desde Google Drive vía `rclone` de solo lectura ([ADR-0018](decisions/0018-class-transcripts-from-drive.md)) y subtítulos en vivo de Meet ([ADR-0019](decisions/0019-live-class-captions.md)). *(Google Calendar se añadió en la versión 2 para el horario.)*
- [x] Resúmenes por partes, extracción de fechas anunciadas y deduplicación con UEDi ([ADR-0020](decisions/0020-class-announced-dates.md), [ADR-0021](decisions/0021-long-classes-and-reasoning-effort.md), [ADR-0023](decisions/0023-weekly-study-plan-and-dedupe.md)).
- [x] Notas de estudio enlazadas, mapas por prerrequisitos y plan semanal en Obsidian ([ADR-0013](decisions/0013-study-notes.md), [ADR-0022](decisions/0022-course-knowledge-base.md)).
- [x] Motor multimodal de cuestionarios Moodle + evaluación diferida + prácticas nocturnas con respuestas ocultas ([ADR-0027](decisions/0027-local-multimodal-ai-quiz-engine-with-mcp.md), [ADR-0028](decisions/0028-auto-draft-and-deadline-fallback-submission.md)).
- [x] `pgvector` evaluado y descartado ([ADR-0024](decisions/0024-pgvector-not-now.md)).

## Fase 6 — Dashboard (`v0.6.0`)
- [x] Aplicación web React 19, TypeScript, Vite, Tailwind v4 y TanStack Query desplegada en Cloudflare Pages ([ADR-0025](decisions/0025-hybrid-dashboard.md)).
- [x] Autenticación admin y vistas cloud: resumen, aprobaciones, agentes/trabajos, workers, actividad, cuestionarios (`q:quizzes`) y ajustes.
- [x] Puente local `127.0.0.1:8766` (`ponki dashboard serve`) para vistas privadas: cursos, tareas deduplicadas, calendario/plan semanal, conocimiento, integraciones y prácticas nocturnas (`p:practica`).

## Fase 7 — Production (`v1.0.0`)
- [x] Auditoría de seguridad y dependencias (`npm audit`: 0 vulnerabilidades, [evidencia 0013](evidence/0013-security-and-readiness.md)).
- [x] Monitoreo, copias de seguridad verificadas y recuperación (`ponki doctor`, `ponki backup`, [OPERATIONS.md](OPERATIONS.md)).
- [x] Despliegue automático en producción de API (Vercel, `api-deploy.yml`) y Dashboard (Cloudflare Pages, `dashboard-deploy.yml`) + migración `0005` aplicada en Neon.
- [ ] Cierre operativo del propietario: actualizar servicios en la PC Fedora, rotar credenciales S1/S3, primer respaldo cifrado, validaciones reales en UEDi y etiquetado de `v1.0.0`.

## Versión 2 (`v2.0.0`)

Las casillas marcadas están implementadas y pasan pruebas automatizadas. No indican uso real.

- [x] Acceso al dashboard con códigos de un uso y sesiones revocables ([ADR-0029](decisions/0029-dashboard-login-codes.md)).
- [x] Protección contra texto oculto o dirigido a la IA, también en cuestionarios ([ADR-0030](decisions/0030-untrusted-text-and-prompt-injection.md)).
- [x] Avisos de tareas que solo puede hacer el propietario y lista de partes ([ADR-0014](decisions/0014-telegram-academic-alerts.md)).
- [x] Repaso espaciado, simulacros y dominio por tema ([ADR-0031](decisions/0031-exam-study.md)).
- [x] OCR de consignas escaneadas y diagramas que aprovechan la página.
- [x] Actualización con vuelta atrás, aviso de fallos y control de migraciones ([ADR-0032](decisions/0032-safe-updates-and-failure-notices.md)).
- [x] Clases nuevas de Drive sin descargar el video y apuntes automáticos ([ADR-0033](decisions/0033-automatic-class-recordings.md), [ADR-0034](decisions/0034-automatic-notes-and-class-attendance.md)).
- [x] Horario desde Google Calendar, entrada a Meet y enlaces del chat ([ADR-0034](decisions/0034-automatic-notes-and-class-attendance.md)).
- [x] Frases aprendidas de cada catedrático ([ADR-0035](decisions/0035-learned-teacher-phrases.md)).
- [x] CI en verde en GitHub, con el job de aislamiento.
- [ ] Prueba en una reunión real de Meet y con el calendario del propietario.
- [x] Migrar Neon a `0007`, registrar `PONKI_SCHEMA_REVISION`, fusionar y desplegar.
- [x] Publicar el release `v2.0.0`.
- [x] Página guiada para instalar y conectar Ponki Meet (`v2.1.0`, [ADR-0034](decisions/0034-automatic-notes-and-class-attendance.md#conexión-guiada)).
- [ ] Actualizar la PC del propietario.
