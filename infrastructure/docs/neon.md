# Neon PostgreSQL — guía de configuración

> **Estado:** ejecutado el 2026-12-01 con autorización del propietario (proyecto `bold-paper-03255873`, PostgreSQL 18, `aws-us-east-1`). Nota: en PostgreSQL ≥ 16, `CREATE DATABASE ponki OWNER ponki_migrator` exige `GRANT ponki_migrator TO neondb_owner WITH SET TRUE` temporal (revocado después). Evidencia: [`docs/evidence/0002-cloud-validation.md`](../../docs/evidence/0002-cloud-validation.md).

## Objetivo

Un proyecto Neon Free con una base `ponki` y dos roles:

| Rol | Privilegios | Lo usa | Conexión |
|---|---|---|---|
| `ponki_migrator` | Propietario de la base y del esquema `public` (DDL) | Alembic desde CPython (PC del propietario o job manual futuro) | Directa, TLS (`sslmode=require`) |
| `ponki_app` | `CONNECT`, `USAGE` en `public`, solo lo que conceden las migraciones por tabla (sin `DELETE`) | Hyperdrive → Worker; uvicorn en CPython | Directa (Hyperdrive hace el pooling), TLS |
| `neondb_owner` (por defecto) | Administración | Solo tareas puntuales del propietario | Consola |

El worker local **nunca** recibe credenciales de PostgreSQL (AGENTS.md, ADR-0001).

## 1. Proyecto

1. Crear un proyecto en <https://console.neon.tech> (plan Free). Región: la más cercana al propietario/usuarios; Hyperdrive se encarga del tramo Cloudflare → origen.
2. Versión de PostgreSQL: **18** si está disponible (coincide con local y CI); si no, la mayor ofrecida, y registrar la diferencia.
3. No activar funciones extra (Data API, Auth, etc.): no forman parte del stack acordado.

## 2. Roles

Neon concede membresía en `neon_superuser` a los roles creados desde la **consola/API/CLI**. Para mínimo privilegio, crear `ponki_app` **por SQL** (SQL Editor como `neondb_owner`). Neon exige contraseñas robustas en roles creados por SQL; generarlas localmente y no pegarlas en chats, issues ni commits:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

```sql
-- Como neondb_owner, en la base por defecto
CREATE ROLE ponki_migrator LOGIN PASSWORD '<generada-1>';
CREATE ROLE ponki_app      LOGIN PASSWORD '<generada-2>';
```

## 3. Base de datos

Crear la base `ponki` con propietario `ponki_migrator` (Consola → Databases → New database → Owner: `ponki_migrator`). Si se prefiere SQL y `CREATE DATABASE ... OWNER` es rechazado por falta de membresía, usar la consola.

Luego, **conectado como `ponki_migrator` a `ponki`**, aplicar los privilegios mínimos (mismo archivo que usa el contenedor local):

```bash
psql "postgresql://ponki_migrator:<pw>@<host-directo>/ponki?sslmode=require" \
  -v ON_ERROR_STOP=1 -f infrastructure/docker/postgres-init/sql/app-grants.sql
```

Revocar a `PUBLIC` la conexión si hay otras bases en el proyecto:

```sql
REVOKE ALL ON DATABASE ponki FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE ponki TO ponki_app;
```

Ejecutar **siempre** las migraciones con `-x app_role=ponki_app`: son las únicas que conceden privilegios sobre tablas ([migrations.md](migrations.md)).

## 4. Cadenas de conexión

En la consola (Connect), **desmarcar "Connection pooling"** para obtener el host directo (sin `-pooler`). Motivos:

- Hyperdrive ya agrupa conexiones; Cloudflare recomienda la cadena directa para Neon.
- Alembic y las transacciones con `FOR UPDATE SKIP LOCKED` no deben pasar por PgBouncer en modo transacción.

| Uso | Formato |
|---|---|
| Migraciones | `postgresql://ponki_migrator:<pw>@<ep>.<region>.aws.neon.tech/ponki?sslmode=require` |
| Hyperdrive | `postgresql://ponki_app:<pw>@<ep>.<region>.aws.neon.tech/ponki` + `--sslmode require` en wrangler ([cloudflare.md](cloudflare.md)) |
| API en CPython | `PONKI_DATABASE_URL=postgresql://ponki_app:<pw>@<host-directo>/ponki?sslmode=require` |

Guardar las cadenas solo en un gestor de contraseñas o en variables de entorno locales; nunca en el repositorio, `wrangler.jsonc` ni logs.

## 5. Ramas

- `main`: producción. Antes de una migración en producción, crear una rama de respaldo (`pre-<revisión>`), que es instantánea y cuenta contra el límite de 10 ramas Free; borrarla tras validar.
- Desarrollo y CI **no** usan Neon: PostgreSQL local (Docker) y el servicio de CI. Así CI no necesita secretos.
- Opcional: una rama `staging` para la validación cloud de la Fase 1 (Hyperdrive de pruebas apuntando a ella).

## 6. Operación y cuotas

- Scale-to-zero tras 5 min sin actividad (no desactivable en Free). Cualquier consulta lo despierta; el primer acceso tras suspensión añade latencia de arranque.
- El polling del worker y los Cron Triggers mantienen el compute despierto: ver el presupuesto en [costs.md](costs.md).
- Si el proyecto agota 100 CU-hours o 5 GB de transferencia al mes, Neon **suspende** el compute hasta el siguiente periodo (no cobra en Free). La cola deja de estar disponible: el worker debe tolerarlo con backoff.
- Restauración: historial de 6 h (Free). Copias lógicas periódicas (`pg_dump` con el rol migrador) se planifican en la Fase 7.
- Monitorizar consumo en Consola → Billing/Usage, o con la herramienta MCP de Neon en modo solo lectura y con autorización.

## 7. Rotación y revocación

- Rotar contraseñas de `ponki_app` con `ALTER ROLE ponki_app PASSWORD '<nueva>'` y actualizar Hyperdrive (`wrangler hyperdrive update <id> --connection-string=...`). Hay un breve corte mientras se propaga.
- Ante filtración: rotar de inmediato y revisar logs de Neon; las credenciales de base nunca deben salir del propietario.
