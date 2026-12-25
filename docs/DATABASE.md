# PostgreSQL en PonkiOS

[Contratos de la API](CONTRACTS.md) · [Repositorios SQL](../apps/api/src/ponki_api/repositories/interfaces.py) · [Migraciones](../infrastructure/docs/migrations.md)

La [última verificación en Neon](PROGRESS.md#producción-y-cicd) registra PostgreSQL 18 con las migraciones `0001` a `0005` aplicadas. Para entender cómo dos workers evitan reservar el mismo trabajo, consulta la [cola transaccional](#cola-transaccional).

La [migración 0006](../apps/api/migrations/versions/0006_antigravity.py) amplía las restricciones de tipos y capacidades para admitir `agent_antigravity`. No modifica registros existentes. PostgreSQL rechazará el retroceso si hay trabajos o workers que usan esa capacidad.

## Motor y acceso

- En producción, la API en Vercel abre una conexión directa a Neon por petición con `asyncpg` ([ADR-0008](decisions/0008-vercel-hosting-and-eco-polling.md)).
- La configuración alternativa para Cloudflare Workers usa Hyperdrive con la caché SQL desactivada. Ambos entornos usan repositorios SQL parametrizados.
- Migraciones Alembic desde CPython convencional, con driver compatible y URL directa de migraciones; no ejecutarlas desde un Worker ni iniciar migraciones al recibir una petición.
- Desarrollo: PostgreSQL aislado de desarrollo o contenedor opcional; CI y pruebas de concurrencia con PostgreSQL real. Los mocks solo sirven para pruebas unitarias.
- Mantener TLS para conexión directa y el tramo Hyperdrive-origen según documentación. Usar el binding y su configuración documentada dentro de Workers; no extrapolar la configuración TLS del socket interno a conexiones directas.
- Roles separados: migrador con DDL; aplicación con permisos mínimos DML. No entregar credenciales de PostgreSQL al worker local.

## Convenciones

UUID para identificadores, TIMESTAMPTZ en UTC, JSONB para payloads/resultados, TEXT para estados con CHECK, NOT NULL y DEFAULT donde corresponda, claves foráneas explícitas, índices por acceso real. Generar UUID con un método compatible verificado. Usar tiempo de la base de datos para reservas y programación. No guardar binarios grandes ni sesiones de navegador. No crear extensiones ni tablas futuras sin necesidad.

## Tablas de Foundation

### `users`

| Columna | Tipo | Restricción |
|---|---|---|
| id | UUID | PK |
| name | TEXT | NOT NULL |
| email | TEXT | NOT NULL, único normalizado |
| role | TEXT | CHECK, admin en MVP |
| created_at, updated_at | TIMESTAMPTZ | NOT NULL |

Usuario inicial único, creado de forma autorizada. No abrir registro público. El mecanismo de autenticación del administrador se define y prueba en Foundation; no guardar contraseñas o tokens en claro.

### `workers`

| Columna | Tipo | Restricción |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK users, NOT NULL |
| name | TEXT | NOT NULL |
| capabilities | JSONB | Array validado, capacidades permitidas |
| enabled | BOOLEAN | NOT NULL |
| last_heartbeat | TIMESTAMPTZ | Nullable hasta primer heartbeat |
| created_at, updated_at | TIMESTAMPTZ | NOT NULL |

Estado online/offline derivado del heartbeat, no de una bandera que pueda quedar obsoleta.

### `worker_tokens`

| Columna | Tipo | Restricción |
|---|---|---|
| id | UUID | PK |
| worker_id | UUID | FK workers, NOT NULL |
| token_hash | TEXT | NOT NULL, UNIQUE |
| expires_at | TIMESTAMPTZ | NOT NULL |
| revoked_at | TIMESTAMPTZ | Nullable |
| created_at | TIMESTAMPTZ | NOT NULL |

Tokens opacos de alta entropía, hash o HMAC con secreto administrado; registrar solo hash, no token original. Enrollment con autorización administrativa, credencial de un uso o mecanismo equivalente documentado.

### `jobs`

| Columna | Tipo | Restricción |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK users, NOT NULL |
| type | TEXT | NOT NULL, handler permitido |
| status | TEXT | CHECK estados MVP |
| priority | INTEGER | NOT NULL, rango validado |
| payload | JSONB | NOT NULL, validado por tipo |
| result | JSONB | Nullable |
| required_capabilities | JSONB | Array validado |
| assigned_worker_id | UUID | FK workers, nullable |
| attempts | INTEGER | >= 0 |
| max_attempts | INTEGER | > 0, límite explícito |
| idempotency_key | TEXT | Nullable, UNIQUE (user_id, idempotency_key) |
| lease_token | UUID | Nullable |
| lease_expires_at | TIMESTAMPTZ | Nullable |
| scheduled_at | TIMESTAMPTZ | NOT NULL |
| deadline_at | TIMESTAMPTZ | Nullable |
| error | JSONB | Nullable, saneado |
| created_at, updated_at | TIMESTAMPTZ | NOT NULL |
| completed_at | TIMESTAMPTZ | Nullable |

Definir CHECK de coherencia: RUNNING requiere worker y reserva completa; fuera de RUNNING no existe reserva activa. En estados terminales puede conservarse el último worker para trazabilidad, sin token activo. Proteger pertenencia al mismo usuario mediante consultas y constraints adecuados. No exponer lease_token en respuestas administrativas ni logs.

### `job_events`

| Columna | Tipo | Restricción |
|---|---|---|
| id | UUID | PK |
| job_id | UUID | FK jobs, NOT NULL |
| worker_id | UUID | FK workers, nullable |
| event_type | TEXT | NOT NULL |
| metadata | JSONB | NOT NULL, saneado |
| created_at | TIMESTAMPTZ | NOT NULL |

Eventos append-only para transiciones y auditoría. Escribirlos en la misma transacción que el cambio de trabajo. Definir política de retención y borrado sin eliminar historial accidentalmente.

### Decisiones de Foundation (ADR-0006)

- `jobs.required_capabilities`: array JSONB de strings; elegibilidad con `required_capabilities <@ $worker_capabilities::jsonb`.
- Reserva por defecto 120 s, heartbeat recomendado 40 s; reintento `min(30 s · 2^(attempts-1), 15 min)`.
- El evento terminal guarda `lease_token_sha256` en `metadata` para finalizaciones idempotentes; el token en claro no sale de `jobs.lease_token`.
- `worker_tokens.token_hash` = HMAC-SHA256 hex con `PONKI_TOKEN_PEPPER` (ADR-0005).
- Sin estados de aprobación en el CHECK de Fase 1 (`0001`); los añade `0002`.

## Tablas de Fase 2 (ADR-0010, migración `0002`)

- `artifacts`: metadatos por trabajo (`name` relativo, `media_type`, `size_bytes`, `sha256`), únicos por `(job_id, name)`. El archivo permanece en la PC del worker.
- `approvals`: una decisión por trabajo, ligada al SHA-256 del resultado revisado.
- Ambas son de solo inserción: triggers rechazan UPDATE, DELETE y TRUNCATE, y `ponki_app` solo recibe SELECT e INSERT.
- `jobs.status` admite `WAITING_APPROVAL` (con resultado, sin reserva) y `REJECTED` (terminal). Finalizar e insertar artefactos ocurre en una sola sentencia.

## Tablas de Moodle AI Quiz Engine (ADR-0027, migraciones `0004` y `0005`)

- Amplía los CHECK de `workers.capabilities` y `jobs.type` / `jobs.required_capabilities` con `quiz_moodle`, `quiz.moodle` y `quiz.moodle.sync_grades` (migración `0005` renombra las tablas/tipos originales `benchmark_*` de `0004` sin pérdida de datos).
- `quiz_targets`: conexiones Moodle autorizadas por usuario (y opcionalmente `worker_id`), con modalidad (`credentials|persistent_session|api_token`), `account_label`, `is_default` para múltiples cuentas por dominio y estado (`connected|disconnected|session_expired|authentication_required|awaiting_manual_auth|access_denied|quiz_unavailable`), sin contraseñas, cookies ni tokens.
- `quiz_user_defaults`: configuración predeterminada por usuario (target, modalidad, motor, proveedor, modelo, timeouts y multimodal) usada al lanzar cuestionarios desde enlaces o comandos breves.
- `quiz_runs`: ejecuciones ligadas a `jobs.id`, con `execution_status` (`pending|running|completed|partially_completed|failed|cancelled`) y `evaluation_status` (`pending|partially_graded|graded|unavailable`) independientes, progreso y métricas JSONB.
- `quiz_attempts`, `quiz_questions` (con `question_key` y `option_key` SHA-256 estables frente a aleatorización), `quiz_results` (campos `correct`, `score`, `max_score` nulos mientras no haya calificación) y `quiz_events` (append-only mediante `reject_row_mutation()`, clave única `(run_id, event_uid)` para sincronización idempotente del outbox local).
- Rol `ponki_app`: `SELECT, INSERT, UPDATE` en las 6 tablas mutables y solo `SELECT, INSERT` en `quiz_events`.

## Sesiones del dashboard (ADR-0029, migración `0007`)

- `dashboard_sessions`: una fila por código de acceso. Guarda `code_hash` y, tras el canje, `token_hash` (HMAC), con vencimientos y `revoked_at`. Un `CHECK` exige que canje, token y vencimiento aparezcan juntos.
- El canje es un `UPDATE` condicional atómico. Rol `ponki_app`: `SELECT, INSERT, UPDATE`.

## Índices iniciales propuestos

- `jobs (user_id, priority DESC, scheduled_at, created_at, id) WHERE status = 'QUEUED'` para adquisición; validar con EXPLAIN.
- `jobs (lease_expires_at) WHERE status = 'RUNNING'` para recuperación.
- `jobs (user_id, status, created_at)` para listados; índice de `assigned_worker_id` si se consulta.
- `job_events (job_id, created_at)` y `worker_tokens (worker_id)`.
- Índices para FK y unicidad donde proceda; no duplicar índices creados por PK/UNIQUE.

## Cola transaccional

Estados MVP: QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED. La fase 2 añade WAITING_APPROVAL y REJECTED.

1. Crear trabajo QUEUED; la clave de idempotencia se limita al usuario. Si se repite con un payload diferente, devolver conflicto; si coincide, devolver el trabajo original.
2. Adquirir dentro de una transacción: seleccionar candidato del usuario, con capacidades compatibles y plazo válido, `scheduled_at <= now()`, intentos disponibles, ordenar por prioridad y antigüedad y bloquear con `FOR UPDATE SKIP LOCKED`. Actualizar a RUNNING, incrementar attempts, asignar worker, token nuevo y vencimiento; registrar evento; commit. Nunca separar selección y actualización en conexiones distintas.
3. Heartbeat de trabajo: renovar únicamente si identidad, token, estado y vencimiento son válidos. El heartbeat del dispositivo no renueva por sí solo todas sus reservas.
4. Completar/fallar: UPDATE condicional con identidad, token y reserva vigente, verificar filas afectadas y registrar evento en la misma transacción. Una finalización repetida debe ser idempotente si corresponde a la misma ejecución ya registrada, sin sobrescribir resultados ni reabrir reservas. Usar un identificador de ejecución o evidencia auditada si se requiere esta semántica.
5. Recuperar reservas vencidas y trabajos con plazo agotado de forma transaccional. Reencolar con backoff solo si quedan intentos y la operación es reintentable; de lo contrario FAILED o CANCELLED según política documentada. El trabajo cancelado no puede ser finalizado por un worker antiguo.
6. Cancelar invalida la reserva y el worker debe intentar detener cooperativamente su proceso. No garantiza que una acción externa ya iniciada sea reversible.

No prometer exactly-once: la reserva evita adquisiciones vigentes simultáneas, pero un proceso desconectado puede seguir ejecutándose. Las acciones externas con efectos deben ser idempotentes o reconciliadas antes de repetirlas. La fase 1 solo ejecuta echo.

## Módulos posteriores

- Fase 2: `artifacts` y `approvals` (en `0002`); `agents` se pospone hasta que haya configuración que guardar.
- Fase 3: courses, assignments, grades, materials, integrations.
- Fase 4: notifications, conversations, messages.
- Fase 5: lectures, transcripts, knowledge_entries; evaluar pgvector después de justificar búsqueda semántica.

Definir FK de propiedad, identificadores externos únicos por plataforma/usuario y retención al incorporar cada módulo. Guardar documentos y grabaciones autorizadas en Drive o local; PostgreSQL mantiene referencias, checksum y metadatos.

## Migraciones y pruebas

Alembic con revisiones versionadas en `apps/api/migrations/`; ejecutar desde entorno convencional. Probar upgrade de base vacía, restricciones, rollbacks de transacción, idempotencia, autenticación, dos conexiones reales concurrentes, expiración, cancelación y recuperación. No migraciones destructivas ni despliegues sin autorización. Usar base de pruebas separada y no datos reales.

## Referencias

- https://developers.cloudflare.com/hyperdrive/examples/python-workers/
- https://developers.cloudflare.com/hyperdrive/concepts/query-caching/
- https://www.postgresql.org/docs/current/sql-select.html
- https://alembic.sqlalchemy.org/en/latest/
