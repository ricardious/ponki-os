# Persistencia PostgreSQL — migraciones y repositorios (Workstream 02)

Implementa [DATABASE.md](../../../docs/DATABASE.md), [ADR-0005](../../../docs/decisions/0005-authentication-and-authorization.md) y [ADR-0006](../../../docs/decisions/0006-job-lifecycle-leases-idempotency.md) sobre las interfaces de `ponki_api.repositories.interfaces`.

| Ruta | Contenido |
|---|---|
| `apps/api/alembic.ini`, `migrations/env.py` | Alembic asíncrono (SQLAlchemy solo como transporte; conexión creada por `asyncpg.connect`). |
| `migrations/versions/0001_initial_schema.py` | `users`, `workers`, `worker_tokens`, `jobs`, `job_events`, CHECKs, índices, trigger append-only, GRANTs opcionales. |
| `migrations/versions/0002_agent_jobs.py` | Tipos, capacidades y estados de Fase 2; `artifacts` y `approvals` de solo inserción. |
| `migrations/versions/0003_app_role_privileges.py` | Reduce los privilegios de `ponki_app` a la lista exacta por tabla. |
| `src/ponki_api/repositories/postgres/` | Implementación asyncpg de todos los Protocols (`PostgresRepositories`, `PostgresRepositoryFactory`). |
| `tests/integration/` | Pruebas con PostgreSQL real (marcador `postgres`). |

## Ejecutar migraciones

Solo desde CPython convencional, nunca desde un Worker ni al atender una petición.

```bash
uv sync --all-packages --all-groups
export PONKI_MIGRATIONS_DATABASE_URL='postgresql://ponki_migrator:…@host/db?sslmode=require'  # rol migrador
uv run alembic -c apps/api/alembic.ini upgrade head                       # esquema
uv run alembic -c apps/api/alembic.ini -x app_role=ponki_app upgrade head # + GRANTs al rol de aplicación
uv run alembic -c apps/api/alembic.ini current
```

- La URL nunca se guarda en el repositorio ni se registra. Con Neon usar el endpoint **directo** (no el pooler) y quitar `channel_binding` del DSN (asyncpg lo trataría como parámetro de servidor).
- `-x schema=<nombre>`: esquema destino (las pruebas lo usan con un esquema desechable).
- `-x url=<dsn>`: solo para pruebas en proceso; en terminal usar la variable de entorno (evita que la URL aparezca en la lista de procesos).
- **Orden**: aplicar `0002` con `-x app_role=ponki_app` antes de desplegar una API con contratos 0.2.0. Con `app_role` se revocan los privilegios por defecto que sobran.
- **Downgrade bloqueado**: `downgrade` de `0001` o `0002` borra tablas y exige `-x allow_destructive=true`. Úsese solo en bases desechables.
- Sin modo offline (`--sql`): la revisión ya es SQL explícito y revisable.

## Roles y mínimo privilegio

| Rol | Privilegios | Uso |
|---|---|---|
| `ponki_migrator` | Propietario del esquema (DDL) | Alembic, mantenimiento |
| `ponki_app` | `USAGE` en el esquema; `SELECT` en `users`; `SELECT, INSERT, UPDATE` en `workers`, `worker_tokens`, `jobs`; `SELECT, INSERT` en `job_events`, `artifacts` y `approvals` | API (Hyperdrive / pool) |
| worker local | **Ninguno** | Solo habla HTTP con la API |

Los roles son objetos del clúster: se crean fuera de la migración (consola de Neon o `CREATE ROLE` por el administrador). La migración solo concede privilegios si se pasa `-x app_role=`. El rol de aplicación no puede `DELETE`, `TRUNCATE`, DDL ni reescribir eventos (verificado en `test_privileges.py`).

## Esquema: decisiones relevantes

- UUID con `gen_random_uuid()` (núcleo de PostgreSQL ≥ 13, sin extensiones). TIMESTAMPTZ con reloj de la BD en todas las comparaciones.
- **Pertenencia por constraint**: FK compuesta `jobs (assigned_worker_id, user_id) → workers (id, user_id)`; es imposible asignar un trabajo a un worker de otro usuario aunque falle el código.
- `jobs_lease_coherent`: `RUNNING ⇔ worker + lease_token + lease_expires_at`; fuera de RUNNING no hay reserva (el último worker se conserva para trazabilidad). `jobs_completed_at_coherent`, `jobs_completed_has_result`, rangos de prioridad/intentos, formato de `idempotency_key` y listas permitidas de `type`, `status` y capacidades. Ampliar una lista = nueva revisión revisada.
- `worker_tokens.token_hash` exige 64 hex (HMAC-SHA256): un token en claro no cabe por diseño.
- `job_events` append-only: triggers rechazan `UPDATE`, `DELETE` y `TRUNCATE` (también al propietario); FK `ON DELETE RESTRICT` impide borrar trabajos con historial. `created_at = clock_timestamp()` preserva el orden real de varios eventos de una transacción.
- **Retención**: no hay purga automática. Una política de retención será una revisión/mantenimiento explícito del migrador (que desactive el trigger dentro de su transacción), nunca un `DELETE` de la aplicación.

## Cola de trabajos: implementación

| Operación | Mecanismo | Round-trips |
|---|---|---|
| `create` | `INSERT … ON CONFLICT ON CONSTRAINT jobs_user_idempotency_key DO NOTHING` + evento en el mismo CTE; si hay conflicto, lectura del original | 1 (2 en réplica) |
| `claim` | CTE `SELECT … ORDER BY priority DESC, scheduled_at, created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED` → `UPDATE … AND status='QUEUED'` → evento `claimed` | 1 |
| `renew_lease` | `UPDATE` condicional (estado, worker, token, `lease_expires_at > now()`); sin evento | 1 |
| `complete` | `UPDATE` condicional + artefactos + evento (`completed` o `approval_requested`) en un CTE | 1 |
| `decide` | Transacción: `SELECT … FOR UPDATE` → estado y SHA-256 → `approvals` + `UPDATE` + evento | 4 |
| `fail` | Transacción: `SELECT … FOR UPDATE` con predicado de reserva → `resolve_failure()` → `UPDATE` + evento | 4 (BEGIN…COMMIT) |
| `cancel` | Transacción: `SELECT … FOR UPDATE` por `(id, user_id)` → validación → `UPDATE` + evento | 4 |
| `recover_expired` | Transacción: `SELECT … FOR UPDATE SKIP LOCKED LIMIT n` → `resolve_failure()` por fila → un `UPDATE … FROM unnest(...)` + eventos | 4 |

- Cada sentencia única es atómica por sí misma (estado + evento confirmados juntos). Las rutas con decisión en Python usan la especificación ejecutable de `ponki_contracts.lifecycle` (`resolve_failure`, `next_status`, `TRIGGER_EVENT`) en lugar de duplicar la lógica en SQL.
- `lease_token` nuevo por reclamación (`uuid4`, CSPRNG del sistema; `crypto.getRandomValues` en Pyodide).
- JSON codificado explícitamente (`$n::jsonb`, `json.loads`): no se registra un codec por conexión porque costaría un round-trip extra en cada conexión nueva de Workers.
- Errores de conectividad (`OSError`, SQLSTATE 08, `TooManyConnections`, timeout) → `DatabaseUnavailableError` (503). Violaciones de constraints y errores de uso del driver se propagan: son defectos, no indisponibilidad.

### Diagnóstico de `LEASE_LOST` y réplicas

Todo evento que inicia o termina una reserva guarda en `metadata` `lease_token_sha256` (`lease_token_fingerprint`), `attempt` y `source ∈ {worker, admin, recovery}`. El token en claro solo vive en `jobs.lease_token` mientras el trabajo está RUNNING. Cuando un `UPDATE` condicional no afecta filas, una lectura (sin cambios de estado) determina:

| Situación | Resultado |
|---|---|
| Trabajo inexistente o de otro usuario | `NotFoundError` (404) |
| Token nunca emitido para ese trabajo, o emitido a otro worker | `LEASE_LOST/not_owner` |
| Misma reserva ya terminó con la misma operación (`complete`→`completed`; `fail`→`failed`/`retry_scheduled`/`deadline_exceeded` de origen worker) | **réplica**: `replayed=True`, sin modificar la fila |
| Misma reserva terminó con otra operación del worker | `LEASE_LOST/finished` |
| Cancelado por el administrador | `LEASE_LOST/cancelled` |
| Recuperada y vuelta a reclamar (`attempts` mayor) | `LEASE_LOST/superseded` |
| Vencida (aún en la fila o recuperada sin nueva reclamación) | `LEASE_LOST/expired` |

## Garantías reales (sin exactly-once)

- **Entrega al menos una vez.** Un trabajo puede ejecutarse más de una vez: si un worker pierde la conexión, su reserva vence, el trabajo se reencola y otro worker lo ejecuta mientras el primero quizá sigue ejecutándolo.
- **Exclusión de reservas vigentes**: en ningún instante dos workers poseen una reserva *válida* del mismo trabajo (bloqueo de fila + `SKIP LOCKED` + `UPDATE` condicionado a `status='QUEUED'`).
- **Un solo resultado aceptado por ejecución**: solo el titular de la reserva vigente puede completar o fallar; resultados con reservas vencidas, reemplazadas, canceladas o ajenas se rechazan y no se persisten. La primera finalización válida gana; las carreras con cancelación o recuperación tienen un único ganador (probado).
- **Idempotencia**: creación por `(user_id, idempotency_key)` con UNIQUE (seguro bajo concurrencia) + `request_sha256` del pedido original guardado en el evento `created` (comparación de tipo, payload, prioridad, `max_attempts`, `scheduled_at`, `deadline_at`; resiste reintentos que mueven `scheduled_at`). Finalización por huella de la reserva.
- Los efectos externos de un handler **no** quedan protegidos por estas garantías: deben ser idempotentes o reconciliarse (fases posteriores). Fase 1 solo ejecuta `echo`.

## Pruebas

```bash
# PostgreSQL desechable (nunca producción). Ejemplo local:
docker run -d --name ponki-test-pg -e POSTGRES_USER=ponki -e POSTGRES_PASSWORD=local_only \
  -e POSTGRES_DB=ponki_test -p 127.0.0.1:55434:5432 postgres:18-alpine
export PONKI_TEST_DATABASE_URL=postgresql://ponki:local_only@127.0.0.1:55434/ponki_test
uv run pytest apps/api/tests/integration -m postgres
```

Cada test crea un esquema temporal, aplica la migración real con Alembic y lo borra al final. `test_privileges.py` crea y elimina un rol `NOLOGIN` temporal (se omite si el usuario de pruebas no tiene `CREATEROLE`).

## Rendimiento y límites conocidos

Medido con PostgreSQL 18.6 local y 200 000 trabajos (4 % QUEUED, 1 % RUNNING): `claim` 1,6 ms por `jobs_claim_idx` (7 buffers), barrido de recuperación por `BitmapOr` de `jobs_lease_expiry_idx` y `jobs_deadline_idx`, listados por `jobs_user_status_created_idx`. Riesgos:

1. **Latencia por round-trip** domina sobre Hyperdrive/Neon: `fail`, `cancel` y `recover_expired` cuestan 4; las rutas calientes, 1.
2. **Prepared statements**: asyncpg usa sentencias preparadas con nombre. Funcionó con el binding local de Hyperdrive (evidencia 0001) pero falta validarlo con Hyperdrive real; si fallara, el `ConnectionProvider` (Backend) puede usar `statement_cache_size=0` sin cambiar los repositorios.
3. `claim` filtra `scheduled_at <= now()` y capacidades tras recorrer el índice: muchos trabajos de alta prioridad programados a futuro o con capacidades no disponibles obligan a recorrer más entradas. Aceptable en fase 1; revisar si aparecen colas grandes con capacidades heterogéneas.
4. `SKIP LOCKED` puede devolver `null` transitoriamente aunque haya otros candidatos (si el primero se bloqueó o cambió durante la evaluación); el worker vuelve a sondear según `retry_after_seconds`.
5. Trabajos QUEUED con plazo vencido no se reclaman, pero siguen apareciendo como QUEUED hasta que corre `recover_expired` (oportunista antes de `claim` y Cron Trigger cuando exista).
6. `job_events` crece sin límite hasta definir retención; índice `(job_id, created_at, id)`.
7. La réplica de `fail` devuelve el `JobRecord` **actual** (que pudo cambiar tras un nuevo intento) con el `next_attempt_at` original; la de `complete` es exacta (estado terminal).
