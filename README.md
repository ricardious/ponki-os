# PonkiOS

**Personal Orchestration Network for Knowledge and Intelligence**

*Your academic life, orchestrated.*

PonkiOS es una asistente académica personal que conecta plataformas educativas, servicios de comunicación y agentes de IA mediante una arquitectura híbrida: control en la nube, ejecución en la PC.

## Estado

**Fases 1–6 implementadas y desplegadas; Fase 7 (Production `v1.0.0`) en cierre.** API en Vercel (`https://ponki-api.vercel.app`) con Neon, dashboard web en Cloudflare Pages (`https://ponki-dashboard.pages.dev`) y en la PC: worker, sincronización de UEDi, alertas y bot de Telegram, plan de estudio semanal, entregas confirmadas, notas y base de conocimiento para Obsidian, clases de Meet (grabadas y en vivo), puente local del dashboard, `ponki doctor` y `ponki backup`. Ver [PROGRESS](docs/PROGRESS.md), [ROADMAP](docs/ROADMAP.md) y [OPERATIONS](docs/OPERATIONS.md).

## Funcionalidades planificadas

- Sincronización de UEDi: cursos, tareas, fechas, materiales y calificaciones.
- Integración de Google Meet, Calendar y Drive con permisos autorizados.
- Apuntes, resúmenes, material de estudio y conocimiento por curso.
- Codex y OpenCode como agentes locales.
- Motor de evaluación automatizada de IA en instancias Moodle de laboratorio autorizadas (Direct, MCP, Browser + Multimodal + evaluación diferida, [ADR-0027](docs/decisions/0027-local-multimodal-ai-benchmark-engine-with-mcp.md)).
- Telegram y WhatsApp para comandos y notificaciones.
- Cola persistente, aprobaciones, auditoría, CLI y dashboard.

## Arquitectura propuesta

```mermaid
flowchart LR
    CLIENT[Dashboard / Mensajería] --> API[FastAPI]
    API -->|TLS verificado| PG[(PostgreSQL / Neon)]
    PC[Worker local] -->|HTTPS| API
    PC --> AG[Codex / OpenCode / Playwright]
```

| Componente | Tecnología |
|---|---|
| Backend | Python + FastAPI |
| Base de datos | PostgreSQL, Neon preferido |
| Acceso | asyncpg |
| Migraciones | Alembic |
| Hosting API | Vercel Functions ([ADR-0008](docs/decisions/0008-vercel-hosting-and-eco-polling.md)) |
| Worker | Python + HTTPX + asyncio |
| CLI | Typer + Rich |
| Frontend | React 19 + TypeScript + Vite + Tailwind v4 + TanStack Query en Cloudflare Pages ([ADR-0025](docs/decisions/0025-hybrid-dashboard.md)) |
| Agentes | Codex + OpenCode aislados (`bwrap` + `pasta`, [ADR-0009](docs/decisions/0009-agent-isolation.md)) |
| Desarrollo | uv, Ruff, Pytest, Vitest, GitHub Actions |

Objetivo: alojamiento gratuito dentro de cuotas. El coste real depende de consumo, cuotas y modelos. Cuando la PC está apagada no se ejecutan trabajos locales; la nube conserva pendientes mientras esté disponible.

## Documentación

- [Instalar en una PC](docs/SETUP.md)
- [Operaciones, copias de seguridad y recuperación](docs/OPERATIONS.md)
- [Política de seguridad](SECURITY.md)
- [Especificación](docs/PROJECT_SPEC.md)
- [Roadmap](docs/ROADMAP.md)
- [Base de datos](docs/DATABASE.md)
- [Contratos de la API](docs/CONTRACTS.md)
- [Workstreams de la Fase 1](docs/WORKSTREAMS.md)
- [Decisiones arquitectónicas](docs/decisions/README.md)
- [Instrucciones para agentes](AGENTS.md)

## Desarrollo

Requisitos: [uv](https://docs.astral.sh/uv/) (≥ 0.13.4 si se usa pywrangler), Docker para PostgreSQL local y Node.js 22 para workerd.

```bash
uv sync --all-packages --all-groups              # entorno completo (Python 3.14)
uv run ruff check . && uv run ruff format --check .
docker compose up -d --wait postgres             # PostgreSQL 18 local, roles ponki_migrator/ponki_app
PONKI_TEST_DATABASE_URL=postgresql://ponki:ponki_local_only@127.0.0.1:55432/ponki_test uv run pytest
```

Flujo echo de punta a punta (verificado en local, sin desplegar):

```bash
infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head   # ver infrastructure/README.md
infrastructure/scripts/pywrangler.sh dev         # API en workerd; fuerza UV_NO_EDITABLE=1 (ADR-0003)
# alternativa CPython: uv run uvicorn ponki_api.asgi:create_local_app --factory

export PONKI_API_URL=http://127.0.0.1:8787 PONKI_ADMIN_TOKEN=<pka_...>
uv run ponki worker register --name mi-pc        # guarda el token del worker (0600)
uv run ponki jobs create -m "hola"
uv run ponki worker start                        # reclama, ejecuta echo y reporta
uv run ponki jobs show <job_id>
```

Variables y secretos: [`.env.example`](.env.example), [`infrastructure/README.md`](infrastructure/README.md). Worker y CLI: [`workers/local/README.md`](workers/local/README.md). Migraciones: [`apps/api/migrations/README.md`](apps/api/migrations/README.md). Contratos: [CONTRACTS.md](docs/CONTRACTS.md). Progreso: [PROGRESS.md](docs/PROGRESS.md).

## Seguridad

No versionar credenciales, tokens, sesiones de navegador ni material académico privado. Los workers solo se conectan con la API; las entregas requieren autorización explícita. Respetar políticas de plataformas y cursos.

## Licencia

Pendiente de selección por el propietario.
