# Evidencia 0001 — Viabilidad del runtime (Foundation)

- Fecha: 2026-11-30
- Autor: coordinador Foundation (rama `ricardious/feat/foundation`)
- Alcance: **solo local**. No se desplegó nada ni se crearon recursos en Cloudflare o Neon.

## Entorno

| Herramienta | Versión |
|---|---|
| Fedora Linux 45, kernel 7.3.3 | — |
| uv (sistema) | 0.12.5 |
| uv (temporal, solo para pywrangler, fuera del repo) | 0.13.10 |
| CPython desarrollo | 3.14.7 (`.python-version`) |
| Node.js / npm | 22.23.5 / 10.9.8 |
| workers-py (pywrangler) / workers-runtime-sdk | 1.17.9 / 1.9.7 |
| Docker | 29.9.3 |
| PostgreSQL de pruebas | 18.6 (`postgres:18-alpine`, contenedor aislado `ponki-foundation-pg`, `127.0.0.1:55432`) |

Paquetes resueltos (uv.lock): fastapi 0.165.0, pydantic 2.14.4, asyncpg 0.32.0 (CPython) / 0.31.0 (Pyodide), starlette 1.10.0, pytest 9.2.0, ruff 0.17.6.

## Documentación oficial verificada

| Fuente | Hechos relevantes |
|---|---|
| [Hyperdrive + Python Workers](https://developers.cloudflare.com/hyperdrive/examples/python-workers/) | `compatibility_date >= 2026-09-08`, flag `python_workers`. Drivers probados: **asyncpg (recomendado)**, pg8000, psycopg. Conexión con `env.HYPERDRIVE.host/port/user/password/database` y `ssl=False` hacia el proxy. SQLAlchemy asíncrono **no soportado** (sin greenlet). |
| [Query caching](https://developers.cloudflare.com/hyperdrive/concepts/query-caching/) | Caché **activada por defecto**; no se purga en escrituras. Se desactiva con `wrangler hyperdrive create/update ... --caching-disabled` (flag de CLI, no clave de `wrangler.jsonc`). |
| [Hyperdrive limits](https://developers.cloudflare.com/hyperdrive/platform/limits/) | Free: 10 configuraciones, ~20 conexiones a origen por configuración, timeout de sentencia 60 s, idle 10 min. No se publica límite diario de consultas. |
| [FastAPI en Workers](https://developers.cloudflare.com/workers/languages/python/packages/fastapi/) | `from workers import asgi`; `Default = asgi.entrypoint(app)`. `uv run pywrangler dev/deploy`. Dependencias runtime en `[project].dependencies`; `workers-py` y `workers-runtime-sdk` en grupo dev. |
| [Packages](https://developers.cloudflare.com/workers/languages/python/packages/) / [How Python Workers work](https://developers.cloudflare.com/workers/languages/python/how-python-workers-work/) | Paquetes puros o con wheel PyEmscripten/Pyodide. Versión de Pyodide elegida por `compatibility_date`. Snapshot de memoria en deploy; `pywrangler dev` no usa snapshot. |

## Pruebas ejecutadas y resultados reales

### E1 — PoC mínima en workerd (scratchpad, fuera del repo)

`pywrangler sync` + `pywrangler dev` con FastAPI + Pydantic + asyncpg y binding Hyperdrive con `localConnectionString` hacia el PostgreSQL de pruebas.

| Petición | Resultado |
|---|---|
| `GET /health` | 200 `{"status":"ok"}` (primer arranque 7,5 s; siguientes 7–431 ms) |
| `POST /echo {"message":"hola"}` | 200 eco correcto |
| `POST /echo {"bad":1}` | 422 validación Pydantic |
| `GET /db` (CREATE/INSERT + `SELECT ... FOR UPDATE SKIP LOCKED` + UPDATE en transacción asyncpg) | 200, `PostgreSQL 18.6`, dos llamadas reclaman ids 1 y 2 (109–163 ms) |

Hallazgos:

- `compatibility_date = 2026-11-30` selecciona **Pyodide con CPython 3.14.2**.
- asyncpg se vendoriza como wheel `asyncpg-0.31.0-cp314-cp314-pyemscripten_2026_0_wasm32.whl` (PyPI publica 0.32.0 solo para CPython). El rango runtime debe aceptar 0.31.
- pywrangler 1.17.9 exige **uv >= 0.13.4** (sistema: 0.12.5). Se usó un uv 0.13.10 temporal en el scratchpad; no se modificó el uv global.

### E2 — Empaquetado del monorepo real (`apps/api`)

| Intento | Resultado |
|---|---|
| `ponki-contracts = { workspace = true }` + `pywrangler sync` | Vendoriza `ponki_contracts.pth` (editable, ruta del host). `pywrangler dev` falla: `ModuleNotFoundError: No module named 'ponki_contracts'`. **Bloqueo.** |
| `{ workspace = true, editable = false }` | Ignorado por `uv pip compile`; sigue editable. |
| `{ path = ..., editable = false }` | `uv lock` lo rechaza: los miembros de workspace deben declararse con `workspace = true`. |
| `UV_NO_EDITABLE=1 uv run --group cloudflare pywrangler sync/dev` | **Funciona**: `python_modules/ponki_contracts/*.py` reales; `GET /health` 200, `/docs` 404. |

`ponki_api` se incluye automáticamente porque reside junto a `src/worker.py`.

### E3 — Primitivas de cola en PostgreSQL real

`apps/api/tests/integration/test_queue_feasibility.py` (4 pruebas, esquema temporal por prueba):

1. Con una transacción abierta que bloquea el único trabajo, una segunda conexión con `SKIP LOCKED` obtiene `None` sin bloquearse.
2. Cinco conexiones concurrentes drenan 20 trabajos: 20 reclamaciones, 20 ids distintos.
3. Reserva expirada (reloj de la BD): el `UPDATE` condicional con el token antiguo afecta 0 filas; la recuperación reencola; el nuevo titular completa una vez; el token antiguo y la repetición son rechazados; `attempts = 2`.
4. `CHECK` de coherencia de reserva rechaza `RUNNING` sin token.

Resultado: `52 passed` (suite completa), y 5 ejecuciones consecutivas `4 passed` de `-m postgres`. Sin la variable `PONKI_TEST_DATABASE_URL` las pruebas se marcan `SKIPPED`, no aprobadas.

## Pendiente (no validado — no afirmar éxito)

- Hyperdrive real en Cloudflare con Neon: pooling en modo transacción, sentencias preparadas de asyncpg a través del pool, TLS Hyperdrive→Neon, latencia y cold start real con snapshot. Requiere cuenta Cloudflare/Neon autorizada por el propietario.
- `pywrangler deploy` (tamaño del bundle ~11 MB de módulos vendorizados en la PoC; revisar límite del plan).
- Cron Triggers para `recover_expired`.
- Cuotas reales de Workers Free (no estaban en las páginas consultadas; revisar `workers/platform/limits`).
