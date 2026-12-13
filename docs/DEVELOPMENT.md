# Desarrollo local

[Inicio](../README.md) · [Infraestructura](../infrastructure/README.md) · [Dashboard](../apps/dashboard/README.md)

Ejecuta los comandos desde la raíz del repositorio. Para probar el código no necesitas registrar tu PC en producción ni conectar Moodle.

## Preparar el entorno y ejecutar las pruebas

Requisitos: [uv](https://docs.astral.sh/uv/), Docker (para pruebas con PostgreSQL 18) y Node.js 22 (para el dashboard).

```bash
uv sync --locked --all-packages --all-groups
uv run ruff check . && uv run ruff format --check .
uv run python infrastructure/scripts/check_dependency_boundaries.py
```

Usa el contenedor de desarrollo para las pruebas de persistencia y concurrencia. Comprueba que el puerto local 55432 esté libre.

```bash
docker compose up -d --wait postgres
PONKI_TEST_DATABASE_URL=postgresql://ponki:ponki_local_only@127.0.0.1:55432/ponki_test uv run pytest

# Dashboard (el cambio de directorio solo dura dentro del paréntesis)
(cd apps/dashboard && npm ci && npm run typecheck && npm test && npm run build)
```

## Ejecutar la API con PostgreSQL local

Con el contenedor en marcha, aplica las migraciones a `ponki_dev`. Las pruebas usan otra base, `ponki_test`. Las credenciales de estos ejemplos corresponden exclusivamente al [contenedor local](../docker-compose.yml).

Para la autenticación, define `PONKI_ADMIN_USER_ID` (UUID), `PONKI_TOKEN_PEPPER` y `PONKI_ADMIN_TOKEN_HASH` en tu entorno de desarrollo. Consulta [cómo se genera el hash](../apps/api/src/ponki_api/security/tokens.py) y [los requisitos de configuración](../apps/api/src/ponki_api/settings.py). Usa credenciales distintas de producción.

```bash
export PONKI_MIGRATIONS_DATABASE_URL=postgresql://ponki_migrator:migrator_local_only@127.0.0.1:55432/ponki_dev
infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head
PONKI_DATABASE_URL=postgresql://ponki_app:app_local_only@127.0.0.1:55432/ponki_dev \
  uv run uvicorn ponki_api.asgi:create_local_app --factory
```

Desde otra terminal, comprueba que `curl -fsS http://127.0.0.1:8000/health` responde. Para probar rutas protegidas, consulta los [contratos de la API](CONTRACTS.md).
