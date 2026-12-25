# PonkiOS — Especificación del sistema

**Estado:** en producción (Fases 1–7 implementadas; ver estado verificado en [PROGRESS.md](PROGRESS.md) y [ROADMAP.md](ROADMAP.md)).

## 1. Propósito

PonkiOS (Personal Orchestration Network for Knowledge and Intelligence) es un sistema académico personal que separa un **plano de control liviano en la nube** de la **ejecución privada en la PC del propietario**. Los materiales académicos, sesiones de Moodle/UEDi, contraseñas, transcripciones y notas de Obsidian permanecen siempre en local.

## 2. Alcance implementado y decisiones explícitas

- **Plano de control cloud (`apps/api` en Vercel + PostgreSQL 18 en Neon):** autenticación por tokens hasheados (admin y worker), registro de workers, cola transaccional (`FOR UPDATE SKIP LOCKED`), reservas con vencimiento y recuperación, aprobaciones ligadas a `result_sha256`, auditoría append-only y seguimiento de ejecuciones de cuestionarios (`quiz_*`).
- **Worker y CLI local (`workers/local`, comando `ponki`):**
  - Sincronización con UEDi/Moodle vía servicio móvil oficial (`ponki academic login|sync|tasks|courses|upcoming|grades|download`).
  - Entregas verificadas byte a byte (`ponki academic submit`, [ADR-0012](decisions/0012-assignment-submissions.md)) y respaldo automático preautorizado a `T - 10 min` para tareas y cuestionarios con guía de aprendizaje separada (`ponki academic autosubmit`, [ADR-0028](decisions/0028-auto-draft-and-deadline-fallback-submission.md)).
  - Motor local multimodal de cuestionarios Moodle (`ponki quiz`, [ADR-0027](decisions/0027-local-multimodal-ai-quiz-engine-with-mcp.md)) con modos Direct, MCP y Browser, evaluación diferida y **prácticas nocturnas** con respuestas ocultas (`ponki quiz practice`, `/practicar` y vista `p:practica`).
  - Notas de estudio enlazadas, mapas de conocimiento y plan semanal para Obsidian (`ponki notes`, [ADR-0013](decisions/0013-study-notes.md), [ADR-0022](decisions/0022-course-knowledge-base.md), [ADR-0023](decisions/0023-weekly-study-plan-and-dedupe.md)).
  - Transcripciones anonimizadas desde Google Drive (`rclone` de solo lectura) y subtítulos en vivo de Meet ([ponki-meet](https://github.com/ricardious/ponki-meet), [ADR-0018](decisions/0018-class-transcripts-from-drive.md)–[ADR-0021](decisions/0021-long-classes-and-reasoning-effort.md)).
  - Clases ([ADR-0033](decisions/0033-automatic-class-recordings.md)–[ADR-0035](decisions/0035-learned-teacher-phrases.md)): grabaciones nuevas detectadas solas, apuntes automáticos, horario desde Google Calendar (iCal de solo lectura) y entrada a Meet con micrófono y cámara bloqueados.
  - Estudio para exámenes con repetición espaciada, sin IA ([ADR-0031](decisions/0031-exam-study.md)).
  - Protección contra texto oculto o dirigido a la IA en tareas y cuestionarios ([ADR-0030](decisions/0030-untrusted-text-and-prompt-injection.md)).
  - Bot y alertas en Telegram solo para el chat privado del propietario ([ADR-0014](decisions/0014-telegram-academic-alerts.md)–[ADR-0016](decisions/0016-telegram-approvals.md), [ADR-0026](decisions/0026-telegram-html-formatting.md)).
  - Agentes aislados Codex y OpenCode con `bwrap` + `pasta` ([ADR-0009](decisions/0009-agent-isolation.md), [ADR-0010](decisions/0010-agent-jobs-approvals-artifacts.md)).
  - Diagnóstico, respaldos verificados (`ponki doctor`, `ponki backup`), actualización con vuelta atrás y aviso de fallos ([ADR-0032](decisions/0032-safe-updates-and-failure-notices.md)).
- **Dashboard híbrido (`apps/dashboard` en Cloudflare Pages):** plano de control conectado a Vercel + puente local en `127.0.0.1:8766` (`ponki dashboard serve`, [ADR-0025](decisions/0025-hybrid-dashboard.md)) para vistas académicas privadas y prácticas nocturnas. Acceso con códigos de un uso ([ADR-0029](decisions/0029-dashboard-login-codes.md)).
- **Fuera de alcance por decisión aceptada:** WhatsApp ([ADR-0017](decisions/0017-whatsapp-not-now.md)), `pgvector` ([ADR-0024](decisions/0024-pgvector-not-now.md)) y hosting de la API en Cloudflare Workers Free ([ADR-0007](decisions/0007-workers-free-cpu-limit.md), reemplazado por Vercel en [ADR-0008](decisions/0008-vercel-hosting-and-eco-polling.md)).

## 3. Principios e invariantes

- **Monorepo modular (`uv` workspace):** contratos compartidos en `packages/contracts`, API en `apps/api`, dashboard en `apps/dashboard` y ejecución local en `workers/local`. Límites de importación verificados por CI (`check_dependency_boundaries.py`).
- **Sin servicios de pago ni infraestructura innecesaria:** sin Redis, sin Kubernetes, sin puertos expuestos hacia la PC.
- **Fronteras de confianza:**
  - El worker nunca tiene credenciales de PostgreSQL; solo habla con la API por HTTPS.
  - Los agentes de IA nunca reciben tokens de Moodle, contraseñas, cookies ni variables del entorno anfitrión.
  - Los datos provenientes de Moodle, PDFs, transcripciones y mensajes se tratan siempre como datos no confiables.
  - Nunca se eluden MFA, CAPTCHA, Safe Exam Browser ni contraseñas no guardadas.
- **Semántica de cola:** entrega al menos una vez (*at-least-once*) con adquisición atómica `FOR UPDATE SKIP LOCKED`, reservas con token y vencimiento, idempotencia por clave y diario local en acciones irreversibles.

## 4. Stack tecnológico en producción

| Componente | Elección vigente |
|---|---|
| Backend | Python 3.14, FastAPI, Pydantic, `asyncpg` (una conexión por petición en Vercel Functions) |
| Base de datos | PostgreSQL 18 en Neon (`ponki_migrator` para DDL, `ponki_app` con mínimo privilegio) |
| Migraciones | Alembic desde CPython convencional (`infrastructure/scripts/migrate.sh`) |
| Dashboard | React 19, TypeScript, Vite, Tailwind CSS v4, TanStack Query en Cloudflare Pages |
| Worker local | Python 3.14, HTTPX, asyncio, Typer, Rich, SQLite WAL local, Playwright opcional |
| Agentes locales | Codex CLI y OpenCode CLI aislados con `bubblewrap` y `passt` |
| CI/CD | GitHub Actions: `CI` (Ruff, límites, Pytest con PostgreSQL 18, Vitest), `API deploy` (Vercel) y `Dashboard deploy` (Cloudflare Pages) |

## 5. Arquitectura híbrida

```mermaid
flowchart TD
    UI[Dashboard Web\nCloudflare Pages] -->|HTTPS + Token admin| API[FastAPI\nVercel Functions]
    UI -.->|127.0.0.1 + Token local| BRIDGE[Puente local\nponki dashboard serve]
    API -->|TLS + asyncpg| PG[(PostgreSQL 18\nNeon)]
    PC[Worker + Bot + Timers\nPC Linux] -->|HTTPS saliente| API
    PC --> AG[Codex / OpenCode aislados]
    PC --> MOODLE[UEDi / Moodle]
    PC --> TG[Telegram privado]
    PC -->|solo lectura| GOOGLE[Google Drive y Calendar]
    MEET[Extensión ponki-meet] -->|127.0.0.1| PC
    PC --> OBS[Obsidian + SQLite local]
```

- **Nube:** autenticación, persistencia de trabajos/cuestionarios, auditoría y publicación del frontend estático. Sin procesos residentes ni datos académicos privados.
- **PC local:** acceso a Moodle/UEDi, agentes de IA, navegador persistente, transcripciones, notas de Obsidian, hojas de práctica nocturna y bot de Telegram.

## 6. Estructura del monorepo

```text
ponki-os/
├── apps/
│   ├── api/                 # FastAPI (Vercel Functions + migraciones Alembic)
│   └── dashboard/           # React + Vite + Tailwind (Cloudflare Pages)
├── packages/
│   └── contracts/           # Contratos Pydantic y tabla única de rutas
├── workers/
│   └── local/               # Worker, CLI `ponki`, bot Telegram, puente local y motores
├── infrastructure/
│   ├── scripts/             # migrate.sh, install-user-units.sh, checks de CI
│   ├── systemd/             # Plantillas de servicios y timers de usuario
│   └── docs/                # Guías de Neon, Vercel, migraciones y costes
├── docs/                    # Especificación, roadmap, progreso, operaciones y ADRs
└── .github/workflows/       # ci.yml, api-deploy.yml, dashboard-deploy.yml
```

Repositorios aparte: [ponki-atlas](https://github.com/ricardious/ponki-atlas) (bóveda de Obsidian) y [ponki-meet](https://github.com/ricardious/ponki-meet) (extensión de Meet).

## 7. Referencias

- [HOW_IT_WORKS.md](HOW_IT_WORKS.md) — flujos con diagramas y capturas.
- [CONTRACTS.md](CONTRACTS.md) — rutas HTTP, roles y modelos versionados.
- [DATABASE.md](DATABASE.md) — esquema PostgreSQL, índices, privilegios y transacciones.
- [ROADMAP.md](ROADMAP.md) y [PROGRESS.md](PROGRESS.md) — estado verificado por fase.
- [OPERATIONS.md](OPERATIONS.md) y [SETUP.md](SETUP.md) — instalación, operación en PC Fedora 24/7, copias de seguridad y recuperación.
- [decisions/README.md](decisions/README.md) — índice de decisiones arquitectónicas (ADR-0001 a ADR-0035).
