# Migraciones Alembic

El esquema y `apps/api/migrations/` pertenecen al workstream PostgreSQL (02). Este documento define **cómo se ejecutan** en cada entorno.

## Reglas

- Solo desde **CPython convencional** (grupo `migrations` de `apps/api`: alembic + sqlalchemy[asyncio], conexión asyncpg). Nunca desde el Worker ni al recibir una petición.
- Rol `ponki_migrator` (DDL) por `PONKI_MIGRATIONS_DATABASE_URL`, con conexión **directa** (sin pooler) y TLS en Neon.
- La URL nunca se escribe en `alembic.ini`, logs ni el repositorio; `env.py` la lee del entorno.
- `downgrade` es destructivo: `migrate.sh` lo bloquea salvo `PONKI_ALLOW_DOWNGRADE=1`, y las revisiones exigen `-x allow_destructive=true`. Solo en bases desechables.
- Migrar **antes** de desplegar código que dependa del nuevo esquema; los cambios incompatibles se hacen en dos pasos (expandir → desplegar → contraer).

## Comandos

```bash
# Local (Docker Compose)
export PONKI_MIGRATIONS_DATABASE_URL=postgresql://ponki_migrator:migrator_local_only@127.0.0.1:55432/ponki_dev
infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head
infrastructure/scripts/migrate.sh current
infrastructure/scripts/migrate.sh history

# Base desechable: comprobar reversibilidad
PONKI_ALLOW_DOWNGRADE=1 infrastructure/scripts/migrate.sh -x allow_destructive=true downgrade base

# Equivalente sin el script
uv run --package ponki-api --group migrations alembic -c apps/api/alembic.ini upgrade head
```

## Neon (producción) — solo con autorización

1. Crear una rama de respaldo `pre-<revisión>` en Neon.
2. `read -rs PONKI_MIGRATIONS_DATABASE_URL && export PONKI_MIGRATIONS_DATABASE_URL` (no queda en el historial del shell).
3. `infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head`.
4. `infrastructure/scripts/migrate.sh current` y comprobar que la API responde.
5. `unset PONKI_MIGRATIONS_DATABASE_URL`; borrar la rama de respaldo cuando se valide.

No existe un job de CI que migre producción: requeriría guardar la URL del migrador en GitHub. Si se automatiza en el futuro, usar un GitHub Environment con revisores obligatorios y `workflow_dispatch`.

## CI

El job `tests` ejecuta, si existe `apps/api/alembic.ini`, sobre una base vacía del servicio PostgreSQL 18: `upgrade head` → `downgrade base` → `upgrade head` → `current`. Las pruebas de repositorio del workstream 02 usan sus propios esquemas temporales con `PONKI_TEST_DATABASE_URL`.

Validado localmente (2026-12-01) con una copia de las migraciones del workstream 02 en un directorio temporal: la secuencia anterior y `upgrade head` como `ponki_migrator` con `-x app_role=ponki_app` funcionan; `ponki_app` consulta `jobs` y no puede crear tablas.
