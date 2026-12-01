# ADR-0004: Monorepo Layout, Dependency Boundaries and Ownership

## Estado

Accepted (Foundation).

## Contexto

Varios agentes trabajarán en paralelo en worktrees de Git independientes. Necesitan límites claros de módulos, dependencias y archivos compartidos para no pisarse.

## Decisión

uv workspace con tres miembros:

| Miembro | Paquete / módulo | Depende de | Propietario |
|---|---|---|---|
| `packages/contracts` | `ponki-contracts` / `ponki_contracts` | pydantic | Coordinador |
| `apps/api` | `ponki-api` / `ponki_api` | contracts, fastapi, pydantic, asyncpg | Backend (+ PostgreSQL en `repositories/postgres/` y `migrations/`) |
| `workers/local` | `ponki-worker` / `ponki_worker` | contracts, pydantic, httpx, typer, rich | Worker local |

Reglas:

- `ponki_worker` **nunca** importa `ponki_api` ni asyncpg; solo habla HTTP.
- `ponki_contracts` no importa nada del proyecto y solo depende de Pydantic (debe correr en Pyodide).
- Imports absolutos (Ruff `TID252`). Build backend `uv_build`, layout `src/`.
- Archivos del coordinador: `pyproject.toml` raíz, `uv.lock`, `apps/api/pylock.toml`, `.python-version`, `packages/contracts/**`, `apps/api/src/ponki_api/repositories/{interfaces,records,errors}.py`, `apps/api/src/ponki_api/security/tokens.py`, `docs/**`, `AGENTS.md`, `README.md`.
- Un agente que necesite una dependencia nueva o un cambio de contrato lo solicita al coordinador; no edita el lockfile ni los contratos por su cuenta.
- Calidad común: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest` desde la raíz. Pytest con `--import-mode=importlib`, `filterwarnings = error` y marcador `postgres`.

## Alternativas

Repositorios separados (coordinación más cara); un único paquete (mezcla dependencias cloud y locales).

## Consecuencias

Contratos con una sola fuente de verdad y validación cruzada en CI. El lockfile único obliga a centralizar cambios de dependencias.

## Referencias

[PROJECT_SPEC §6](../PROJECT_SPEC.md), [WORKSTREAMS](../WORKSTREAMS.md)
