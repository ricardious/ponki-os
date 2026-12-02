# ADR-0003: Python Runtime, Packaging and Cloudflare Feasibility

## Estado

Accepted (Foundation) — validado en workerd local y en Cloudflare + Hyperdrive + Neon reales el 2026-12-01 ([evidencia 0002](../evidence/0002-cloud-validation.md)). Riesgo de CPU en plan Free: [ADR-0007](0007-workers-free-cpu-limit.md). Hosting en transición a Vercel: [ADR-0008](0008-vercel-hosting-and-eco-polling.md).

## Contexto

ADR-0001 y ADR-0002 dejaron pendiente comprobar FastAPI, Pydantic, asyncpg, el empaquetado de contratos y Hyperdrive en Python Workers. La especificación prefería Python 3.13 "compatible con el runtime". Evidencia: [evidence/0001](../evidence/0001-runtime-feasibility.md).

## Decisión

1. **Python 3.14** para desarrollo (`.python-version`), porque `compatibility_date = 2026-11-30` ejecuta Pyodide con CPython 3.14.2. Los paquetes declaran `requires-python >= 3.13` para no excluir 3.13 en el worker local.
2. **FastAPI + Pydantic + asyncpg** en Python Workers con `asgi.entrypoint(app)`. asyncpg se fija en `>=0.31,<0.33` (0.31.0 es la build Pyodide disponible).
3. **Conexión por petición**: dentro del Worker se abre `asyncpg.connect(host=..., port=..., user=..., password=..., database=..., ssl=False)` contra el binding Hyperdrive y se cierra en `finally`. No se mantienen pools ni conexiones globales entre peticiones (Hyperdrive hace el pooling). En CPython (uvicorn, tests) se usa un pool asyncpg detrás de la misma interfaz `ConnectionProvider`.
4. **Binding operativo con caché desactivada**, creado con `wrangler hyperdrive create ... --caching-disabled`. No se define un binding con caché en Foundation.
5. **Empaquetado**: `apps/api/src/worker.py` es el entrypoint; `ponki_api` viaja junto a él. `ponki-contracts` es miembro del uv workspace y **pywrangler debe ejecutarse siempre con `UV_NO_EDITABLE=1`**; sin ello se vendoriza un `.pth` editable y el runtime falla con `ModuleNotFoundError`.
6. **Herramientas**: pywrangler 1.17 exige uv ≥ 0.13.4. Los desarrolladores que operen Cloudflare deben actualizar uv (`uv self update`); el resto del monorepo funciona con uv 0.12.5.
7. Dependencias separadas en `apps/api`: runtime (`[project].dependencies`, lo único vendorizado), `dev` (uvicorn, httpx2), `migrations` (alembic, sqlalchemy[asyncio], solo CPython) y `cloudflare` (workers-py, workers-runtime-sdk).
8. `pylock.toml` de `apps/api` (generado por pywrangler) se versiona para fijar las wheels Pyodide; `python_modules/` y `.venv-workers/` se ignoran.

## Alternativas

- Python 3.13: no coincide con el runtime cloud actual; se mantiene compatible por `requires-python`.
- Copiar contratos dentro de `apps/api/src` o usar symlinks: duplica la fuente de verdad o es frágil en Windows.
- Publicar `ponki-contracts` como wheel: sobrecarga innecesaria en esta fase.
- psycopg/pg8000: soportados, pero asyncpg es el recomendado y el elegido en ADR-0002.

## Consecuencias

- Una regla operativa (`UV_NO_EDITABLE=1`) que debe automatizarse en scripts/CI de infraestructura.
- La versión de asyncpg en cloud (0.31) y en CPython (0.32) puede diferir; las pruebas deben limitarse a la API común.
- `contracts` debe seguir siendo Python puro + Pydantic (sin extensiones C).

## Si Cloudflare real falla

Mantener PostgreSQL/Neon y FastAPI; desplegar el mismo `create_app()` en un hosting ASGI convencional (Uvicorn) con pool asyncpg. Se documentará como ADR nuevo con coste y cuotas; no se contratará nada sin aprobación.

## Validación pendiente

Hyperdrive real (pooling en modo transacción, sentencias preparadas, TLS a Neon), `pywrangler deploy`, tamaño del bundle, cold start con snapshot, Cron Triggers y cuotas Free.

## Referencias

- [Evidencia 0001](../evidence/0001-runtime-feasibility.md), [ADR-0001](0001-hybrid-architecture.md), [ADR-0002](0002-database-selection.md)
- https://developers.cloudflare.com/hyperdrive/examples/python-workers/
- https://developers.cloudflare.com/workers/languages/python/packages/fastapi/
