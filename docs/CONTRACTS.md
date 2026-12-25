# PonkiOS — Contratos (API v1)

Esta guía resume el registro de workers, la cola de trabajos y las aprobaciones. Para consultar todas las rutas, incluidas las de cuestionarios, revisa el [catálogo de rutas](../packages/contracts/src/ponki_contracts/routes.py) y los [modelos compartidos](../packages/contracts/src/ponki_contracts/).

Si integras un cliente, empieza por la [tabla de rutas](#2-rutas-ponki_contractsroutesroutes). Si cambias el esquema, comprueba las [migraciones de PostgreSQL](DATABASE.md) antes de desplegar. Los cambios de contrato se coordinan y versionan.

Los trabajos `agent_antigravity` usan `AgentRunPayload` y `AgentRunResult` y requieren la capacidad homónima. No tienen reintento automático. El modelo y las credenciales se eligen en la PC. La API no acepta argumentos de la CLI ni claves del proveedor.

## 1. Convenciones

- Prefijo `/api/v1`; JSON UTF-8; timestamps RFC 3339 **con zona** (naive → 422).
- Peticiones: `extra="forbid"` (campos desconocidos → 422). Respuestas: `extra="ignore"` (cambios aditivos compatibles).
- Identificadores UUID. `X-Request-ID` opcional en la petición; el API lo devuelve siempre y lo incluye en errores.
- Autenticación `Authorization: Bearer <pka_…|pks_…|pkw_…>` ([ADR-0005](decisions/0005-authentication-and-authorization.md), [ADR-0029](decisions/0029-dashboard-login-codes.md)). `admin` acepta `pka_` y `pks_`; `admin_root`, solo `pka_`.

## 2. Rutas (`ponki_contracts.routes.ROUTES`)

| Método | Ruta | Acceso | Petición | Respuesta (éxito) |
|---|---|---|---|---|
| GET | `/health` | public | — | `HealthResponse` 200 |
| GET | `/api/v1/status` | admin | — | `StatusResponse` 200 |
| POST | `/api/v1/auth/login-codes` | admin_root | — | `LoginCodeResponse` 201 |
| POST | `/api/v1/auth/sessions` | public (código de un uso) | `SessionCreateRequest` | `SessionCreateResponse` 201 |
| POST | `/api/v1/auth/logout` | admin | — | `SessionRevokeResponse` 200 |
| POST | `/api/v1/auth/sessions/revoke-all` | admin_root | — | `SessionRevokeResponse` 200 |
| POST | `/api/v1/workers/register` | admin_root | `WorkerRegisterRequest` | `WorkerRegisterResponse` 201 |
| GET | `/api/v1/workers` | admin | — | `WorkerListResponse` 200 |
| POST | `/api/v1/workers/{worker_id}/heartbeat` | worker_self | `WorkerHeartbeatRequest` | `WorkerHeartbeatResponse` 200 |
| POST | `/api/v1/jobs` | admin | `JobCreateRequest` | `JobView` 201 (200 si réplica idempotente) |
| GET | `/api/v1/jobs?status=&limit=&cursor=` | admin | — | `JobListResponse` 200 |
| GET | `/api/v1/jobs/{job_id}` | admin | — | `JobView` 200 |
| POST | `/api/v1/jobs/claim` | worker | `JobClaimRequest` | `JobClaimResponse` 200 (`job` puede ser `null`) |
| POST | `/api/v1/jobs/{job_id}/heartbeat` | lease_holder | `JobHeartbeatRequest` | `JobHeartbeatResponse` 200 |
| POST | `/api/v1/jobs/{job_id}/complete` | lease_holder | `JobCompleteRequest` | `JobAck` 200 |
| POST | `/api/v1/jobs/{job_id}/fail` | lease_holder | `JobFailRequest` | `JobAck` 200 |
| POST | `/api/v1/jobs/{job_id}/cancel` | admin | `JobCancelRequest` (opcional) | `JobView` 200 |
| GET | `/api/v1/jobs/{job_id}/artifacts` | admin | — | `ArtifactListResponse` 200 (solo metadatos) |
| POST | `/api/v1/jobs/{job_id}/approve` | admin | `JobDecisionRequest` | `JobView` 200 |
| POST | `/api/v1/jobs/{job_id}/reject` | admin | `JobDecisionRequest` | `JobView` 200 |

`limit`: 1–100 (defecto 50). `cursor`: opaco, generado por el servidor (keyset sobre `created_at DESC, id`).

## 3. Errores (`ponki_contracts.errors`)

```json
{"error": {"code": "LEASE_LOST", "message": "lease expired", "request_id": "…",
           "details": [{"field": null, "reason": "expired", "message": null}]}}
```

| Código | HTTP | Cuándo |
|---|---|---|
| `VALIDATION_ERROR` | 422 | Cuerpo/query inválido, payload o result no válido para el tipo |
| `UNAUTHENTICATED` | 401 | Sin token, malformado, desconocido, expirado o revocado |
| `FORBIDDEN` | 403 | Rol incorrecto; `worker_id` de la ruta ≠ token |
| `NOT_FOUND` | 404 | No existe o pertenece a otro usuario |
| `IDEMPOTENCY_CONFLICT` | 409 | Clave repetida con petición distinta |
| `INVALID_TRANSITION` | 409 | p. ej. cancelar un trabajo terminal |
| `LEASE_LOST` | 409 | Reserva vencida, reemplazada, cancelada, finalizada o de otro worker |
| `CONFLICT` | 409 | Otros conflictos; aprobar una versión distinta del resultado |
| `PAYLOAD_TOO_LARGE` | 413 | Cuerpo > 64 KiB |
| `RATE_LIMITED` | 429 | Límite de peticiones (`Retry-After`) |
| `INTERNAL_ERROR` | 500 | Error no previsto (sin trazas ni secretos en la respuesta) |
| `SERVICE_UNAVAILABLE` | 503 | PostgreSQL no disponible |

## 4. Trabajos

- Tipos y handlers: `JobType.ECHO` → `EchoPayload{message: 1..4096}` / `EchoResult{message}`; capacidad requerida `echo`. Registro en `JOB_HANDLERS`; el servidor valida payload al crear y result al completar.
- `priority` 0–100 (defecto 50, mayor primero), `max_attempts` 1–10 (defecto 3), `scheduled_at`/`deadline_at` opcionales (`deadline_at > scheduled_at`), `idempotency_key` `[A-Za-z0-9._:-]{1,128}`.
- Estados, transiciones, reservas, reintentos e idempotencia: [ADR-0006](decisions/0006-job-lifecycle-leases-idempotency.md) y `ponki_contracts.lifecycle`.
- `JobView` **nunca** incluye `lease_token`. `ClaimedJob.lease.token` solo se entrega al worker titular.
- `JobType.AGENT_CODEX` y `AGENT_OPENCODE` → `AgentRunPayload{prompt, mode, timeout_seconds, requires_approval}` / `AgentRunResult{summary, duration_ms, usage, artifacts}`. No reintentables. Sin comandos, rutas, variables, flags ni modelo.
- Aprobación: con `requires_approval` (defecto), `complete` deja el trabajo en `WAITING_APPROVAL`. El administrador decide enviando `subject_sha256` = `JobView.result_sha256`. Repetir la misma decisión es idempotente; la contraria devuelve `INVALID_TRANSITION`.

## 5. Workers

- Online = `last_heartbeat` dentro de 2100 s (derivado, no almacenado); cubre un intervalo de modo ahorro (`ECO_POLL_INTERVAL_SECONDS` = 1800 s, ADR-0008).
- `WorkerHeartbeatResponse.poll_interval_seconds` (defecto 15, máx. 300) y `JobClaimResponse.retry_after_seconds` guían el polling; el worker añade backoff exponencial con jitter ante errores y nunca baja del valor indicado.

## 6. Persistencia (`apps/api/src/ponki_api/repositories/`)

- `interfaces.py`: `ConnectionProvider`, `UserRepository`, `WorkerRepository`, `WorkerTokenRepository`, `JobRepository`, `JobEventRepository`, `ArtifactRepository`, `HealthRepository`, `Repositories`, `RepositoryFactory`. Docstrings = requisitos SQL obligatorios.
- `records.py`: registros internos (pueden contener `lease_token`, nunca se serializan).
- `errors.py`: `NotFoundError`, `IdempotencyConflictError`, `InvalidJobTransitionError`, `LeaseLostError(reason)`, `ApprovalMismatchError`, `DatabaseUnavailableError`; cada uno lleva su `ErrorCode`.
- Complementos al esquema de [DATABASE.md](DATABASE.md): `jobs.required_capabilities` es un array JSONB de strings comparado con `<@` contra las capacidades del worker; el evento terminal guarda `lease_token_sha256` en `metadata`.

## 7. Seguridad (`apps/api/src/ponki_api/security/tokens.py`)

`generate_token(role)`, `hash_token(token, pepper)`, `verify_token(...)`, `lease_token_fingerprint(uuid)`. Biblioteca estándar únicamente.

## 8. Variables de entorno

Ver `.env.example`. Secretos en Cloudflare: `PONKI_TOKEN_PEPPER`, `PONKI_ADMIN_TOKEN_HASH`. Base de datos en Cloudflare: binding `HYPERDRIVE` (caché desactivada). Pruebas: `PONKI_TEST_DATABASE_URL` (base desechable).
