# PonkiOS

**Personal Orchestration Network for Knowledge and Intelligence**

*Your academic life, orchestrated.*

PonkiOS es una asistente académica personal que conecta plataformas educativas, servicios de comunicación y agentes de IA mediante una arquitectura híbrida: control en la nube, ejecución en la PC.

## Estado

**0.0.0 — Foundation en curso.** Existen el monorepo uv, los contratos compartidos, las interfaces de persistencia y una prueba de viabilidad local. Todavía no existe una API funcional, una base provisionada, un worker operativo ni integraciones reales.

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

Requisitos: [uv](https://docs.astral.sh/uv/) (≥ 0.13.4 si se usa pywrangler), Docker opcional para PostgreSQL de pruebas.

```bash
uv sync --all-packages --all-groups      # entorno completo (Python 3.14)
uv run ruff check . && uv run ruff format --check .
uv run pytest                            # pruebas PostgreSQL se omiten sin base

# PostgreSQL desechable para pruebas (solo local)
docker run -d --name ponki-foundation-pg -e POSTGRES_USER=ponki \
  -e POSTGRES_PASSWORD=<local> -e POSTGRES_DB=ponki_test -p 127.0.0.1:55432:5432 postgres:18-alpine
PONKI_TEST_DATABASE_URL=postgresql://ponki:<local>@127.0.0.1:55432/ponki_test uv run pytest

# Runtime Cloudflare local (sin desplegar); UV_NO_EDITABLE es obligatorio (ADR-0003)
cd apps/api && UV_NO_EDITABLE=1 uv run --group cloudflare pywrangler dev
```

Estructura: `packages/contracts` (contratos Pydantic), `apps/api` (FastAPI + repositorios), `workers/local` (worker y CLI). Ver [CONTRACTS.md](docs/CONTRACTS.md) y [WORKSTREAMS.md](docs/WORKSTREAMS.md).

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
