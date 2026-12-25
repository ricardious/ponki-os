# PonkiOS — Registro de progreso

Registro conciso de lo verificado y de lo que sigue pendiente en uso real.

**Última revisión:** 2026-12-24. La tabla y el resumen por fase describen `main` según la revisión del 2026-12-12 (`6977dcd`, PR #1–#40). La versión 2 se fusionó (PR #81) y se publicó como `v2.0.0` el 2026-12-24.

## Producción y CI/CD

| Componente | Estado | Verificación |
|---|---|---|
| **Neon (PostgreSQL 18)** | En producción (`ponki-os`, rev. `0007`) | Migraciones `0001`–`0007` aplicadas con `ponki_migrator`; `ponki_app` verificado con mínimo privilegio (acceso a tablas `quiz_*`, sin DDL ni `alembic_version`). Rama temporal `pre-0005` eliminada tras validar; `pre-0007` se conserva hasta validar la v2. |
| **API en Vercel** | En producción (`https://ponki-api.vercel.app`) | `/health`, `/api/v1/status` (`database: ok`), `/api/v1/quizzes/targets` y `/api/v1/quizzes` verificados contra Neon `0005`. Despliegue automático en push a `main` mediante [api-deploy.yml](../.github/workflows/api-deploy.yml) (run `#49048291883` verde). |
| **Dashboard en Cloudflare Pages** | En producción (`https://ponki-dashboard.pages.dev`) | Despliegue automático en push a `main` mediante [dashboard-deploy.yml](../.github/workflows/dashboard-deploy.yml). Incluye `q:quizzes` y `p:practica`. |
| **CI (GitHub Actions)** | Verde en `main` | 4 jobs: Ruff + límites de dependencias + scripts infra, PostgreSQL 18 + Alembic + Pytest, Cloudflare Worker bundle, Dashboard TypeScript + Vitest + Vite build. |

## Resumen por fase

### Fase 1 — Foundation (`v0.1.0`)
- Monorepo `uv`, contratos Pydantic versionados, autenticación por tokens hasheados (admin y worker), cola transaccional en PostgreSQL (`FOR UPDATE SKIP LOCKED`), reservas con vencimiento y recuperación, auditoría y CLI `ponki`.
- Hosting cloud validado en Vercel Functions + Neon ([ADR-0008](decisions/0008-vercel-hosting-and-eco-polling.md), [evidencia 0003](evidence/0003-vercel-validation.md)); Cloudflare Workers Free descartado por límite de CPU de 10 ms ([ADR-0007](decisions/0007-workers-free-cpu-limit.md)).

### Fase 2 — Agent Engine (`v0.2.0`)
- Aislamiento local con `bwrap` + `pasta` y proxy con lista permitida ([ADR-0009](decisions/0009-agent-isolation.md), [evidencia 0005](evidence/0005-agent-isolation.md)).
- Adaptadores Codex y OpenCode, artefactos SHA-256 y flujo `WAITING_APPROVAL` ([ADR-0010](decisions/0010-agent-jobs-approvals-artifacts.md), [evidencia 0006](evidence/0006-agent-adapters.md)).

### Fase 3 — Academic Integrations (`v0.3.0`)
- Acceso local a UEDi/Moodle por servicio móvil oficial (`ponki academic login|sync|tasks|courses|upcoming|grades|download`, [ADR-0011](decisions/0011-academic-access-and-data.md), [evidencia 0007](evidence/0007-academic-access-research.md)).
- Entregas confirmadas con verificación SHA-256 byte a byte (`ponki academic submit`, [ADR-0012](decisions/0012-assignment-submissions.md), [evidencia 0009](evidence/0009-submissions.md)).
- **Respaldo automático preautorizado (ADR-0028):**
  - Tareas (`mod_assign`): borrador aislado + guía de aprendizaje separada (`study_guide.md` + Obsidian `Propuestas/`, nunca subida a Moodle), comandos Telegram (`/borradores`, `/entregar`, `/cancelar`, `/repasar`) y entrega de respaldo a `T - 10 min` si no hay actividad tuya en Moodle.
  - Cuestionarios (`mod_quiz`): detección en vivo, aviso previo por Telegram sin abrir intento (`/quizzespendientes`, `/cancelarquiz`, `/correrquiz`), ejecución única en `T - 10 min` y rechazos duros para actividad tuya, contraseñas faltantes y navegador restringido.
  - Temporizador systemd cada 5 min (`ponki-academic-autosubmit.{service,timer}`).

### Fase 4 — Communications (`v0.4.0`)
- Alertas por Telegram: cambios tras sincronización, recordatorios 24 h / 3 h, resumen diario, plan semanal dominical y recordatorio nocturno de prácticas a las 20:00 ([ADR-0014](decisions/0014-telegram-academic-alerts.md), [ADR-0026](decisions/0026-telegram-html-formatting.md)).
- Bot privado con OpenCode + comandos deterministas de aprobaciones, cuestionarios, borradores y práctica ([ADR-0015](decisions/0015-telegram-bot-with-ai.md), [ADR-0016](decisions/0016-telegram-approvals.md)).
- WhatsApp descartado ([ADR-0017](decisions/0017-whatsapp-not-now.md)).

### Fase 5 — Academic Intelligence (`v0.5.0`)
- Notas de estudio para Obsidian desde PDFs y clases ([ADR-0013](decisions/0013-study-notes.md), [evidencia 0008](evidence/0008-study-notes-pilot.md)).
- Transcripciones anonimizadas desde Google Drive vía `rclone` de solo lectura y clases largas por partes ([ADR-0018](decisions/0018-class-transcripts-from-drive.md), [ADR-0021](decisions/0021-long-classes-and-reasoning-effort.md), [evidencia 0011](evidence/0011-class-transcripts.md)).
- Extensión [ponki-meet](https://github.com/ricardious/ponki-meet) y `ponki classes live` ([ADR-0019](decisions/0019-live-class-captions.md)).
- Fechas anunciadas en clase deduplicadas, base de conocimiento por prerrequisitos y plan de estudio semanal ([ADR-0020](decisions/0020-class-announced-dates.md), [ADR-0022](decisions/0022-course-knowledge-base.md), [ADR-0023](decisions/0023-weekly-study-plan-and-dedupe.md)).
- `pgvector` descartado ([ADR-0024](decisions/0024-pgvector-not-now.md)).
- **Motor de cuestionarios IA + práctica nocturna ([ADR-0027](decisions/0027-local-multimodal-ai-quiz-engine-with-mcp.md), [ADR-0028](decisions/0028-auto-draft-and-deadline-fallback-submission.md)):** modos Direct, MCP y Browser, soporte multimodal, evaluación diferida, renombrado completo `benchmark` → `quiz` (migración `0005`), hojas de práctica nocturna con respuestas ocultas (`p:practica`, `/practicar`, exportación HTML offline y resumen en Obsidian).

### Fase 6 — Dashboard (`v0.6.0`)
- Dashboard React 19 + TypeScript + Vite + Tailwind v4 + TanStack Query desplegado en Cloudflare Pages ([ADR-0025](decisions/0025-hybrid-dashboard.md), [evidencia 0012](evidence/0012-dashboard-deploy.md)).
- Vistas cloud (`overview`, `approvals`, `agents`, `workers`, `activity`, `q:quizzes`, `settings`) y vistas locales vía puente `127.0.0.1:8766` (`courses`, `tasks`, `calendar`, `knowledge`, `integrations`, `p:practica`).

### Fase 7 — Production (`v1.0.0`)
- Auditoría de seguridad y 0 vulnerabilidades en `npm audit` ([evidencia 0013](evidence/0013-security-and-readiness.md)), `SECURITY.md`, `ponki doctor`, `ponki backup create/verify/restore`, [OPERATIONS.md](OPERATIONS.md) y despliegue automático de API y Dashboard en `main`.

## Versión 2 (`v2.0.0`)

La API y el dashboard están desplegados. Falta confirmar la actualización de la PC del propietario.

| Área | Qué hay | Cómo se comprobó |
|---|---|---|
| Dashboard | Códigos de un uso, sesiones y migración `0007` | Pruebas con PostgreSQL 18 y recorrido en Chrome local |
| Seguridad | Texto oculto, inyección de prompts y frenos en cuestionarios | Pruebas automatizadas y una muestra pequeña con un modelo real |
| Estudio | `/repaso`, `/simulacro`, `/dominio` | Pruebas automatizadas |
| Tareas | `/partes`, OCR y diagramas | Pruebas automatizadas, OCR con Tesseract real y revisión visual de los PDF |
| Operación | Vuelta atrás, aviso de fallos y control de migraciones | Repositorios simulados y una unidad systemd real |
| Clases de Drive | Lectura sin descargar el video | Drive real, solo lectura: texto idéntico al del video en una clase ([evidencia 0011](evidence/0011-class-transcripts.md)) |
| Meet | Entrada, bloqueo de micrófono y cámara, chat | Entrada y bloqueo en Brave real con una página simulada. El chat, solo con pruebas automatizadas |
| Calendario y frases | iCal y frases por catedrático | Pruebas automatizadas |

La extensión de Meet está en [ponki-meet](https://github.com/ricardious/ponki-meet), con su propio CI en verde.

## Pendientes reales

### Despliegue de la v2 (ADR-0029 a ADR-0035)
- Borrar la rama de respaldo `pre-0007` de Neon cuando el propietario confirme que la v2 funciona.
- Ver pasar el CI en el PR: el job de aislamiento y los paquetes nuevos nunca se han ejecutado en GitHub.
- Activar `ponki-classes-watch.timer` y probar los botones y los apuntes automáticos de una clase nueva (ADR-0033, ADR-0034).
- Conectar el calendario con `ponki classes calendar` y comprobar qué clases reconoce.
- Probar la entrada automática, los subtítulos y el chat con una reunión propia (`ponki classes attend --test`) antes de activar `ponki-classes-attend.timer` (ADR-0034).
- Crear un cliente OAuth propio para rclone antes de que se retire el compartido (ADR-0018).
- Usar de verdad `/repaso`, `/simulacro`, `/partes` y el aviso de fallos.
- Desplegar la API y el dashboard, actualizar la PC y probar `/entrar`, `/cerrarsesiones` y `ponki dashboard open`.

### Ideas en pausa

- **PonkiOS también en un VPS:** el VPS para lo que debe estar siempre encendido y la PC solo para entrar a Meet. Falta decidirlo en un ADR (ADR-0001 lo descartó por coste y mantenimiento), probar la instalación en un Linux sin pantalla, dar acceso seguro al dashboard y sincronizar Obsidian. No se ha probado.

### En tu PC local (operación)
- Actualizar la PC donde corre PonkiOS con los pasos «De v1 a v2» de [SETUP.md](SETUP.md#actualizar), e instalar `tesseract` y `graphviz`.
- Cuando decidas activarlo, habilitar `ponki academic autosubmit enable --agent opencode [--auto-quiz]` y probar primero con `--dry-run`.

### Seguridad del propietario (antes de etiquetar `v1.0.0`)
- Rotar la contraseña de `neondb_owner` (**S1**) y el token del bot de Telegram (**S3**).
- Hacer el primer respaldo cifrado con `ponki backup create` y guardar copia fuera de la PC de `~/.config/ponki-cloud/cloud.env`.
- Activar 2FA en la cuenta de Vercel.

### Validaciones en uso real
- Primera ejecución real de `ponki academic submit` / `ponki academic autosubmit` (ADR-0012 / ADR-0028).
- Primera ejecución real de `ponki quiz` y práctica nocturna en `p:practica` (ADR-0027 / ADR-0028).
- Primera clase real con Ponki Meet y `ponki classes live` (ADR-0019).
- Revisión del propietario para etiquetar `v1.0.0`.
