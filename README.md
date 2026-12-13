# PonkiOS

**Personal Orchestration Network for Knowledge and Intelligence**

*Your academic life, orchestrated.*

PonkiOS es un sistema académico personal con arquitectura híbrida: **plano de control en la nube** (FastAPI en Vercel + PostgreSQL en Neon + Dashboard en Cloudflare Pages) y **ejecución privada en tu PC Linux** (worker local, UEDi/Moodle, agentes aislados, Obsidian y bot de Telegram).

## Estado actual

En producción y en uso diario:

- **API (Vercel):** `https://ponki-api.vercel.app` — despliegue automático en cada push a `main` ([api-deploy.yml](.github/workflows/api-deploy.yml)).
- **Base de datos (Neon):** PostgreSQL 18 en revisión Alembic `0005`.
- **Dashboard web (Cloudflare Pages):** `https://ponki-dashboard.pages.dev` — despliegue automático en cada push a `main` ([dashboard-deploy.yml](.github/workflows/dashboard-deploy.yml)).
- **PC local (Linux / Fedora):** worker `ponki`, sincronización UEDi, bot y alertas en Telegram, respaldo automático de tareas/cuestionarios, práctica nocturna, puente local del dashboard (`127.0.0.1:8766`), notas para Obsidian, clases de Meet, `ponki doctor` y `ponki backup`.

## Qué incluye hoy

- **Sincronización y alertas de UEDi** ([ADR-0011](docs/decisions/0011-academic-access-and-data.md), [ADR-0014](docs/decisions/0014-telegram-academic-alerts.md)): cursos, tareas, fechas, calificaciones, materiales y recordatorios en Telegram (24 h, 3 h, resumen diario y plan semanal).
- **Entregas confirmadas y respaldo automático a `T - 10 min`** ([ADR-0012](docs/decisions/0012-assignment-submissions.md), [ADR-0028](docs/decisions/0028-auto-draft-and-deadline-fallback-submission.md)):
  - Tareas (`mod_assign`): borrador aislado + guía de aprendizaje separada (`study_guide.md`, guardada en Obsidian y nunca subida a Moodle), revisión en Telegram (`/borradores`, `/entregar`, `/cancelar`, `/repasar`) y respaldo automático si no respondes antes de `T - 10 min` sin actividad tuya en Moodle.
  - Cuestionarios (`mod_quiz`): aviso previo sin abrir intento (`/quizzespendientes`, `/cancelarquiz`, `/correrquiz`) y respaldo opcional en `T - 10 min`.
- **Motor de cuestionarios IA en Moodle + práctica nocturna** ([ADR-0027](docs/decisions/0027-local-multimodal-ai-quiz-engine-with-mcp.md)): modos Direct, MCP y Browser con soporte multimodal, evaluación diferida y **hojas de práctica nocturna** con respuestas ocultas (`p:practica` en la web, `/practicar` en Telegram, recordatorio nocturno a las 20:00 y resumen de errores en Obsidian).
- **Notas de estudio, clases de Meet y base de conocimiento en Obsidian** ([ADR-0013](docs/decisions/0013-study-notes.md), [ADR-0018](docs/decisions/0018-class-transcripts-from-drive.md)–[ADR-0023](docs/decisions/0023-weekly-study-plan-and-dedupe.md)): PDFs, grabaciones de Drive vía `rclone` de solo lectura, subtítulos en vivo (`apps/meet-captions`), fechas anunciadas en clase deduplicadas y mapas por prerrequisitos.
- **Agentes aislados y aprobaciones** ([ADR-0009](docs/decisions/0009-agent-isolation.md), [ADR-0010](docs/decisions/0010-agent-jobs-approvals-artifacts.md), [ADR-0015](docs/decisions/0015-telegram-bot-with-ai.md), [ADR-0016](docs/decisions/0016-telegram-approvals.md)): Codex y OpenCode en sandbox (`bwrap` + `pasta`) sin acceso a credenciales de Moodle ni PostgreSQL.
- **Dashboard híbrido** ([ADR-0025](docs/decisions/0025-hybrid-dashboard.md)): plano de control cloud (`overview`, `approvals`, `agents`, `workers`, `activity`, `q:quizzes`) + datos privados locales por puente `127.0.0.1` (`courses`, `tasks`, `calendar`, `knowledge`, `integrations`, `p:practica`).

## Arquitectura

```mermaid
flowchart LR
    WEB[Dashboard Web\nCloudflare Pages] -->|HTTPS + Token| API[FastAPI\nVercel Functions]
    WEB -.->|127.0.0.1 + Token local| BRIDGE[Puente local\nponki dashboard serve]
    API -->|TLS + asyncpg| PG[(PostgreSQL 18\nNeon)]
    PC[Worker + Bot + Timers\nPC Linux / systemd] -->|HTTPS saliente| API
    PC --> AG[Codex / OpenCode\nbwrap + pasta]
    PC --> MOODLE[UEDi / Moodle]
    PC --> TG[Telegram privado]
    PC --> OBS[Bóveda Obsidian]
```

| Componente | Tecnología |
|---|---|
| Backend | Python 3.14 + FastAPI + Pydantic en Vercel Functions ([ADR-0008](docs/decisions/0008-vercel-hosting-and-eco-polling.md)) |
| Base de datos | PostgreSQL 18 en Neon, acceso parametrizado con `asyncpg` y migraciones Alembic |
| Worker y CLI | Python + HTTPX + asyncio + Typer + Rich + Playwright opcional |
| Dashboard | React 19 + TypeScript + Vite + Tailwind v4 + TanStack Query en Cloudflare Pages |
| Agentes | Codex + OpenCode aislados (`bwrap` + `pasta`) |
| Calidad y CI/CD | uv, Ruff, Pytest, Vitest, GitHub Actions (`CI`, `API deploy`, `Dashboard deploy`) |

Cuando la PC está apagada, los trabajos encolados permanecen en Neon hasta que vuelva el worker; las acciones locales (sincronización, alertas, bot y respaldos automáticos) requieren que la PC esté encendida (ver guía para PC de escritorio Fedora en [SETUP.md](docs/SETUP.md)).

## Documentación

- [Instalar y operar en una PC Linux (Fedora)](docs/SETUP.md)
- [Operaciones, copias de seguridad y recuperación](docs/OPERATIONS.md)
- [Registro de progreso](docs/PROGRESS.md) y [Roadmap](docs/ROADMAP.md)
- [Especificación del sistema](docs/PROJECT_SPEC.md)
- [Base de datos](docs/DATABASE.md) y [Contratos de la API](docs/CONTRACTS.md)
- [Decisiones arquitectónicas (ADRs)](docs/decisions/README.md)
- [Política de seguridad](SECURITY.md) y [Instrucciones para agentes](AGENTS.md)

## Instalación rápida (PC Linux / Fedora)

```bash
git clone https://github.com/ricardious/ponki-os.git ~/ponki-os
cd ~/ponki-os
./install.sh                  # instalador guiado (paquetes, uv sync, accesos y systemd 24/7)
./install.sh --update         # actualización segura en 1 comando
```

Más detalle paso a paso en [docs/SETUP.md](docs/SETUP.md).

## Desarrollo local

Requisitos: [uv](https://docs.astral.sh/uv/), Docker (para pruebas con PostgreSQL 18) y Node.js 22 (para el dashboard).

```bash
uv sync --locked --all-packages --all-groups
uv run ruff check . && uv run ruff format --check .
uv run python infrastructure/scripts/check_dependency_boundaries.py
docker compose up -d --wait postgres
PONKI_TEST_DATABASE_URL=postgresql://ponki:ponki_local_only@127.0.0.1:55432/ponki_test uv run pytest

# Dashboard
cd apps/dashboard && npm ci && npm run typecheck && npm test && npm run build
```

Levantar la API en local (CPython):

```bash
export PONKI_MIGRATIONS_DATABASE_URL=postgresql://ponki_migrator:migrator_local_only@127.0.0.1:55432/ponki_dev
infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head
PONKI_DATABASE_URL=postgresql://ponki_app:app_local_only@127.0.0.1:55432/ponki_dev \
  uv run uvicorn ponki_api.asgi:create_local_app --factory
```

## Seguridad

No versionar credenciales, tokens, sesiones de navegador ni material académico privado. Los secretos locales viven en `~/.config/ponki/` (`0600`). El worker nunca recibe acceso directo a PostgreSQL, y los agentes aislados nunca reciben tokens de Moodle ni credenciales del sistema.

## Licencia

Distribuido bajo licencia **MIT**. Ver [LICENSE](LICENSE).
