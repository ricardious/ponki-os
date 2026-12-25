# PonkiOS — Infraestructura

La API de producción corre en [Vercel Functions](docs/vercel.md) y usa [PostgreSQL en Neon](docs/neon.md). La configuración de Cloudflare Workers con Hyperdrive se conserva como alternativa histórica ([ADR-0008](../docs/decisions/0008-vercel-hosting-and-eco-polling.md)).

Para trabajar en tu equipo, empieza por [Desarrollo local](../docs/DEVELOPMENT.md). Para cambiar el esquema, consulta la [guía de migraciones](docs/migrations.md).

## Contenido

| Ruta | Propósito |
|---|---|
| `../docker-compose.yml` | PostgreSQL 18 local opcional (`127.0.0.1:55432`), roles `ponki_migrator`/`ponki_app`. |
| `docker/postgres-init/` | Inicialización local: roles y bases `ponki_dev` / `ponki_test`. |
| `docker/postgres-init/sql/app-grants.sql` | Privilegios mínimos del rol de aplicación (compartido con la guía de Neon). |
| `docker/compose.env.example` | Overrides opcionales de puerto/contraseñas locales. |
| `scripts/pywrangler.sh` | Pywrangler con `UV_NO_EDITABLE=1`, comprobación uv ≥ 0.13.4 y bloqueo de `deploy` real. |
| `scripts/check_worker_bundle.py` | Verifica `python_modules/`: contratos como `.py` reales, sin paquetes CPython/dev, tamaño. |
| `scripts/check_dependency_boundaries.py` | Verifica en `uv.lock` las fronteras runtime / migraciones / worker local. |
| `scripts/assert_junit.py` | Falla CI si las pruebas PostgreSQL se omitieron. |
| `scripts/check_schema_revision.py` | Compara la última migración con `PONKI_SCHEMA_REVISION` antes de desplegar la API. |
| `scripts/notify-failure.sh` | Avisa por Telegram cuando falla un servicio de la PC. |
| `systemd/` | Servicios y temporizadores de usuario que instala `install.sh`. |
| `scripts/migrate.sh` | Alembic desde CPython (`PONKI_MIGRATIONS_DATABASE_URL`), downgrade protegido. |
| `tests/` | Pruebas de los scripts (`uv run pytest infrastructure/tests`). |
| `../.github/workflows/ci.yml` | CI: lint, fronteras, PostgreSQL real, migraciones, bundle del Worker sin desplegar. |
| `../apps/api/wrangler.jsonc` | Worker `ponki-api` con binding `HYPERDRIVE` (configuración sin caché). |
| `../apps/api/.env.example`, `../apps/api/.dev.vars.example` | Cadena Hyperdrive local y secretos locales del Worker. |
| `docs/neon.md` · `docs/cloudflare.md` · `docs/migrations.md` · `docs/costs.md` | Guías y análisis de cuotas. |

## Requisitos

- uv **0.13.10** (CI). El monorepo funciona con uv ≥ 0.12.5, pero `pywrangler` exige ≥ 0.13.4 (`uv self update`).
- Python 3.14 (`.python-version`; uv lo descarga).
- Node.js 22 (solo para `pywrangler`/wrangler).
- Docker (opcional) para PostgreSQL local.

## Desarrollo local

```bash
uv sync --all-packages --all-groups

# PostgreSQL local opcional (credenciales *_local_only, solo 127.0.0.1)
docker compose up -d --wait postgres
# Si 55432 está ocupado: PONKI_PG_PORT=55440 docker compose up -d --wait postgres

# Calidad y pruebas (igual que CI)
uv run ruff check . && uv run ruff format --check .
uv run python infrastructure/scripts/check_dependency_boundaries.py
uv run pytest infrastructure/tests
PONKI_TEST_DATABASE_URL=postgresql://ponki:ponki_local_only@127.0.0.1:55432/ponki_test \
  uv run pytest

# Migraciones (cuando exista apps/api/alembic.ini; ver docs/migrations.md)
PONKI_MIGRATIONS_DATABASE_URL=postgresql://ponki_migrator:migrator_local_only@127.0.0.1:55432/ponki_dev \
  infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head

# Runtime Cloudflare local (workerd, sin desplegar)
cp apps/api/.env.example apps/api/.env              # Hyperdrive local → ponki_app@ponki_dev
cp apps/api/.dev.vars.example apps/api/.dev.vars    # rellenar secretos locales
infrastructure/scripts/pywrangler.sh sync
python3 infrastructure/scripts/check_worker_bundle.py
infrastructure/scripts/pywrangler.sh dev
infrastructure/scripts/pywrangler.sh deploy --dry-run --outdir /tmp/ponki-worker-dist  # solo build

# Limpiar PostgreSQL local (borra datos locales)
docker compose down -v
```

Notas:

- `docker-entrypoint-initdb.d` solo se ejecuta con el volumen vacío. Tras cambiar contraseñas o roles: `docker compose down -v`.
- `pywrangler.sh` reinstala `ponki-contracts` como no editable en `.venv`; el siguiente `uv run` lo vuelve a editable ("Uninstalled/Installed 2 packages"). Es esperado.
- pywrangler invoca `npx --yes wrangler` **sin fijar versión** (hoy resuelve 4.169.1). Para operaciones cloud, usar `npx wrangler@<versión>` explícito como en [docs/cloudflare.md](docs/cloudflare.md).
- `pywrangler sync` es incremental: si se ejecutó alguna vez sin el wrapper, borrar `apps/api/python_modules` y `apps/api/.venv-workers` antes de volver a sincronizar.

## Variables y secretos

| Variable | Dónde | Secreto | Uso |
|---|---|---|---|
| `PONKI_TEST_DATABASE_URL` | `.env` raíz / CI | local | Pruebas PostgreSQL desechables. |
| `PONKI_DATABASE_URL` | `.env` raíz | sí | API en CPython (uvicorn), rol `ponki_app`. |
| `PONKI_MIGRATIONS_DATABASE_URL` | shell / `.env` raíz | sí | Alembic, rol `ponki_migrator`, conexión **directa**. |
| `PONKI_TOKEN_PEPPER` | `.dev.vars` / `wrangler secret put` | sí | HMAC de tokens (ADR-0005). |
| `PONKI_ADMIN_TOKEN_HASH` | `.dev.vars` / `wrangler secret put` | sí | Hash del token de administrador. |
| `PONKI_ADMIN_USER_ID` | `.dev.vars` / secret o var | no | Usuario administrador único del MVP. |
| `CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE` | `apps/api/.env` | local | Respaldo local del binding en `pywrangler dev`. |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | shell del propietario | sí | Solo para operaciones cloud autorizadas; **no** están en CI. |
| `PONKI_DEPLOY_APPROVED=1` | shell del propietario | no | Desbloquea `pywrangler.sh deploy` real. |

`.env`, `.env.*`, `.dev.vars*` e `infrastructure/docker/compose.env` están ignorados (salvo `*.example`), y CI falla si se versionan.

## CI (`.github/workflows/ci.yml`)

| Job | Qué valida |
|---|---|
| `quality` | `uv sync --locked`, Ruff lint/format, fronteras de dependencias, pruebas de scripts, ausencia de archivos de secretos. |
| `tests` | Servicio `postgres:18-alpine`; `pytest` completo con `PONKI_TEST_DATABASE_URL`; falla si alguna prueba se omitió por falta de BD; si existe `alembic.ini`: upgrade → downgrade → upgrade en base vacía. |
| `worker-bundle` | `pywrangler sync` con `UV_NO_EDITABLE=1`; contratos vendorizados como `.py` reales; sin Alembic/SQLAlchemy/uvicorn/worker local; `pylock.toml` sin deriva; `deploy --dry-run` (sin credenciales, sin subir). |

Acciones fijadas por SHA, `permissions: contents: read`, `persist-credentials: false`. No hay jobs de despliegue: el despliegue será manual y autorizado ([docs/cloudflare.md](docs/cloudflare.md)).

## Estado de validación

| Elemento | Estado |
|---|---|
| Compose + roles mínimos (DDL denegado a `ponki_app`) | Validado localmente (PostgreSQL 18.6). |
| `pywrangler sync` + verificación de bundle (positivo y negativo sin `UV_NO_EDITABLE`) | Validado localmente. |
| Binding `HYPERDRIVE` con id de marcador + cadena local en `pywrangler dev` | Validado localmente (workerd, wrangler 4.169.1): consulta como `ponki_app` a `ponki_dev`. |
| `deploy --dry-run` sin credenciales | Validado localmente: 10 990 KiB, 2 740 KiB gzip. |
| Migraciones del workstream 02 vía `migrate.sh` (rol migrador, `app_role`) | Validado localmente con una copia en scratch; CI lo ejecutará cuando se integren. |
| Workflow de CI | Validado con actionlint y simulando sus pasos localmente; **no ejecutado en GitHub** todavía. |
| Hyperdrive real, Neon real, `pywrangler deploy`, CPU real por petición, Cron Triggers | **Pendiente**: requiere cuentas y autorización del propietario. |
