# ADR-0006: Job Lifecycle, Leases, Retries, Idempotency and Error Contract

## Estado

Accepted (Foundation).

## Contexto

PostgreSQL es la cola (ADR-0002). La semántica es *al menos una vez*. Hay que fijar estados, transiciones, reservas, reintentos, idempotencia y errores antes de paralelizar.

## Decisión

**Estados** (`JobStatus`): `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`. Terminales: los tres últimos. `WAITING_APPROVAL/APPROVED/REJECTED` reservados para fase 2 (no en el `CHECK` de fase 1). Programación diferida = `QUEUED` con `scheduled_at` futuro (no hay `PENDING`).

**Transiciones** (`ponki_contracts.lifecycle.TRANSITIONS`):

```mermaid
stateDiagram-v2
    [*] --> QUEUED: create
    QUEUED --> RUNNING: claim
    QUEUED --> CANCELLED: cancel
    QUEUED --> FAILED: deadline_exceeded
    RUNNING --> COMPLETED: complete
    RUNNING --> QUEUED: fail_retry / lease_expired_retry
    RUNNING --> FAILED: fail_final / lease_expired_final / deadline_exceeded
    RUNNING --> CANCELLED: cancel
```

**Reserva (lease):** al reclamar se genera `lease_token` (UUID aleatorio) y `lease_expires_at = now() + 120 s` (reloj de la BD). Heartbeat recomendado cada 40 s (`heartbeat_interval_seconds` en la respuesta). El heartbeat de trabajo renueva solo esa reserva; el heartbeat del worker solo actualiza `last_heartbeat`. Toda mutación del worker incluye `lease_token` y se aplica con `UPDATE` condicional (estado, worker, token, vencimiento) comprobando filas afectadas.

**Reintentos:** `attempts` se incrementa al reclamar. `resolve_failure()` decide: plazo vencido → `deadline_exceeded`; reserva vencida (si el handler es `retryable`) o fallo `retryable` (del worker **y** del handler) con `attempts < max_attempts` → reencolar con `scheduled_at = now() + min(30 s · 2^(attempts-1), 15 min)`; si no → `FAILED`. Un handler con `retryable=False` (acciones externas irreversibles, fases futuras) nunca se reintenta automáticamente.

**Recuperación:** `recover_expired()` (SKIP LOCKED) se invoca de forma oportunista antes de cada `claim` y por Cron Trigger cuando exista infraestructura.

**Cancelación:** invalida la reserva; el siguiente heartbeat/complete del worker recibe 409 `LEASE_LOST` con `reason = cancelled`, y el worker debe detenerse cooperativamente. No revierte efectos externos ya producidos.

**Idempotencia:**

- Creación: `idempotency_key` opcional, única por `(user_id, idempotency_key)`. Repetición idéntica → 200 con el trabajo original; distinta → 409 `IDEMPOTENCY_CONFLICT`. Concurrencia resuelta por la restricción UNIQUE (`INSERT ... ON CONFLICT`), no por lectura previa.
- Finalización: repetir `complete`/`fail` con el mismo `lease_token` tras éxito devuelve el mismo `JobAck` (200) sin sobrescribir. Como el token se borra al salir de `RUNNING`, el evento terminal guarda `lease_token_sha256` (`lease_token_fingerprint`) en `job_events.metadata` para reconocer la repetición. El token en claro nunca se guarda fuera de `jobs.lease_token` ni se registra en logs.

**Errores:** sobre `{"error": {code, message, request_id, details[]}}` (`ponki_contracts.errors`). Códigos y estados HTTP en `ERROR_HTTP_STATUS`. Validación de FastAPI (422) se reescribe a `VALIDATION_ERROR` con el mismo sobre. `LEASE_LOST` lleva `details[0].reason ∈ {expired, superseded, cancelled, finished, not_owner}`. Recursos de otro usuario → 404 (no 403) para no filtrar existencia.

**Claim sin trabajo:** 200 con `job: null` y `retry_after_seconds` (pista de polling adaptativo; el worker aplica backoff con jitter).

> Corrección 2026-12-01 (contratos 0.1.1): `resolve_failure` ya no fuerza el reintento tras una expiración de reserva; el llamador pasa el `retryable` del handler. Detectado por el workstream PostgreSQL.

## Alternativas

- Estado `PENDING` separado: duplicaría `QUEUED` con `scheduled_at`.
- Guardar el último `lease_token` en estados terminales: contradice "sin token activo fuera de RUNNING" de DATABASE.md.
- `LISTEN/NOTIFY` o long polling: incompatibles con conexiones por petición en Workers y con la suspensión de Neon.

## Consecuencias

Sin exactly-once: un worker desconectado puede seguir ejecutando un trabajo ya reasignado; sus resultados serán rechazados. Las acciones con efectos externos deberán ser idempotentes o reconciliarse (fases posteriores).

## Validación

`packages/contracts/tests/test_lifecycle.py` (máquina de estados, reintentos) y `apps/api/tests/integration/test_queue_feasibility.py` (SKIP LOCKED con conexiones reales, reserva obsoleta, recuperación). Pendiente: implementación de repositorios y pruebas end-to-end.
