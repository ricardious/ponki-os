# PonkiOS

**Personal Orchestration Network for Knowledge and Intelligence**

*Your academic life, orchestrated.*

PonkiOS es una asistente académica personal que conecta plataformas educativas, servicios de comunicación y agentes de IA mediante una arquitectura híbrida: control en la nube, ejecución en la PC.

## Estado

**0.0.0 — Foundation en integración.** API FastAPI, persistencia PostgreSQL, worker local con CLI implementados y verificados en local, y CI definido (incluido el runtime de Cloudflare en workerd). Pendiente: validación en Cloudflare/Neon reales. Sin integraciones académicas todavía.

## Funcionalidades planificadas

- Sincronización de UEDi: cursos, tareas, fechas, materiales y calificaciones.
- Integración de Google Meet, Calendar y Drive con permisos autorizados.
- Apuntes, resúmenes, material de estudio y conocimiento por curso.
- Codex y OpenCode como agentes locales.
- Telegram y WhatsApp para comandos y notificaciones.
- Cola persistente, aprobaciones, auditoría, CLI y dashboard.

## Arquitectura propuesta

```mermaid
flowchart LR
    CLIENT[Dashboard / Mensajería] --> API[FastAPI]
    API --> HD[Hyperdrive sin caché SQL]
    HD --> PG[(PostgreSQL / Neon)]
    PC[Worker local] -->|HTTPS| API
    PC --> AG[Codex / OpenCode / Playwright]
```

| Componente | Tecnología |
|---|---|
| Backend | Python + FastAPI |
| Base de datos | PostgreSQL, Neon preferido |
| Acceso | asyncpg |
| Migraciones | Alembic |
| Hosting API | Cloudflare Python Workers + Hyperdrive (pendiente de prueba) |
| Worker | Python + HTTPX + asyncio |
| CLI | Typer + Rich |
| Frontend futuro | React + TypeScript + Vite + Tailwind |
| Agentes futuros | Codex + OpenCode |
| Desarrollo | uv, Ruff, Pytest, GitHub Actions |

Objetivo: alojamiento gratuito dentro de cuotas. El coste real depende de consumo, cuotas y modelos. Cuando la PC está apagada no se ejecutan trabajos locales; la nube conserva pendientes mientras esté disponible.

## Documentación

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

## Empezar con Orca

1. Colocar estos archivos en la raíz del repositorio `ponki-os` y revisar `.gitignore`.
2. Crear el commit inicial y abrir el repositorio en Orca.
3. Crear un workspace `foundation` desde main y seleccionar Codex u OpenCode.
4. Enviar el siguiente prompt:

> Lee AGENTS.md, docs/PROJECT_SPEC.md, docs/ROADMAP.md, docs/DATABASE.md y los ADR existentes. Comienza exclusivamente con Foundation. Verifica FastAPI, PostgreSQL y la compatibilidad de Python Workers con Hyperdrive y asyncpg. Inicializa la base del monorepo, contratos compartidos e interfaces de persistencia. Realiza pruebas locales sin desplegar externamente. Documenta los bloqueos y divide las tareas restantes para workspaces independientes. No implementes fases posteriores ni fusiones en main sin aprobación.

Los comandos de instalación y ejecución de la aplicación se documentarán cuando estén implementados y verificados. No necesitas provisionar servicios cloud antes de iniciar el desarrollo.

## Seguridad

No versionar credenciales, tokens, sesiones de navegador ni material académico privado. Los workers solo se conectan con la API; las entregas requieren autorización explícita. Respetar políticas de plataformas y cursos.

## Licencia

Pendiente de selección por el propietario.
