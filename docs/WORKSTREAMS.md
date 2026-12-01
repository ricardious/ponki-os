# PonkiOS — Workstreams de la Fase 1

Base común: el commit de Foundation que contiene este archivo. Cada workstream parte de él en su propio worktree/rama y **no** edita archivos de otro workstream ni del coordinador ([ADR-0004](decisions/0004-monorepo-and-ownership.md)). Cambios de contrato, dependencias o lockfile → solicitud al coordinador.

## Reglas comunes

- Leer `AGENTS.md`, `docs/CONTRACTS.md`, `docs/DATABASE.md` y ADR 0001–0006.
- Antes de entregar: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest` (con `PONKI_TEST_DATABASE_URL` a una base desechable cuando aplique). Informar resultados reales.
- Conventional Commits en inglés. Sin despliegues, sin fusionar a `main`, sin secretos.
- `uv sync --all-packages --all-groups` instala todo el entorno de desarrollo.

## 01 — Backend (`apps/api`)

**Archivos propios:** `apps/api/src/ponki_api/{main.py,settings.py,routes/,services/,dependencies/,security/auth.py,errors.py}`, `apps/api/tests/unit/`, `apps/api/tests/api/`.

**Tareas:**
1. `Settings` desde entorno (pepper, hash admin, admin user id, URL/binding de BD) sin registrar secretos.
2. Dependencias FastAPI de autenticación (admin, worker, worker_self, lease_holder) usando `security.tokens` y `WorkerTokenRepository.resolve`.
3. Manejadores de error → sobre `ErrorResponse`; reescritura de 422; `X-Request-ID`; límite de cuerpo 64 KiB.
4. Todas las rutas de `ROUTES` con sus modelos exactos; servicios que mapean records → views.
5. `ConnectionProvider` para CPython (pool asyncpg) y para Workers (conexión por petición a `HYPERDRIVE`).
6. Pruebas: matriz de autorización iterando `ROUTES`, contratos de respuesta, errores; con fakes de `Repositories` (sin BD).

**Depende de:** contratos (listo). Integra con 02 a través de `RepositoryFactory`.

## 02 — PostgreSQL (`apps/api` persistencia)

**Archivos propios:** `apps/api/alembic.ini`, `apps/api/migrations/`, `apps/api/src/ponki_api/repositories/postgres/`, `apps/api/tests/integration/` (excepto el archivo de viabilidad, que puede sustituir al terminar).

**Tareas:**
1. Migración inicial Alembic (grupo `migrations`, CPython): `users`, `workers`, `worker_tokens`, `jobs`, `job_events`, CHECKs de estado y coherencia de reserva, UNIQUE `(user_id, idempotency_key)`, índices de DATABASE.md. UUID con `gen_random_uuid()` (nativo PG ≥ 13). Roles migrador/aplicación documentados.
2. Implementación asyncpg de todos los Protocols de `interfaces.py`, cumpliendo sus docstrings.
3. Pruebas con PostgreSQL real: upgrade desde vacío, constraints, idempotencia concurrente, claim concurrente (≥ 2 conexiones), expiración/recuperación, cancelación, réplica de finalización, aislamiento por usuario.

**Depende de:** contratos (listo).

## 03 — Worker local (`workers/local`)

**Archivos propios:** `workers/local/**`.

**Tareas:**
1. Cliente HTTPX tipado construido sobre `ponki_contracts.routes` y modelos (sin importar `ponki_api`).
2. Almacenamiento local del token (`~/.config/ponki/`, permisos 0600) y `ponki worker register` (usa token admin una vez).
3. Bucle: heartbeat de worker, claim, handler `echo` validado, heartbeat de reserva, complete/fail, manejo de `LEASE_LOST` (detener), backoff con jitter, timeout, concurrencia limitada, cancelación cooperativa.
4. CLI Typer/Rich: `ponki status`, `ponki worker start|status|register`, `ponki jobs list|create|show`.
5. Pruebas con `httpx.MockTransport` (sin red ni BD).

**Depende de:** contratos (listo). No requiere al backend para sus pruebas.

## 04 — Infraestructura

**Archivos propios:** `infrastructure/`, `.github/workflows/`, `apps/api/wrangler.jsonc` (binding), `docker-compose.yml`, scripts.

**Tareas:**
1. CI GitHub Actions: uv (versión fijada ≥ 0.13.4), servicio `postgres:18`, `ruff check`, `ruff format --check`, `pytest` con `PONKI_TEST_DATABASE_URL`.
2. Docker Compose opcional con PostgreSQL de desarrollo (puerto 55432, credenciales solo locales).
3. Script `pywrangler` que fuerce `UV_NO_EDITABLE=1`; job de CI que ejecute `pywrangler sync` y compruebe que `python_modules/ponki_contracts/` contiene archivos `.py` reales (no `.pth`).
4. Documentar (sin ejecutar) la creación de Neon, roles, Hyperdrive con `--caching-disabled` y secretos; Cron Trigger para recuperación.
5. Revisar límites de Workers Free y tamaño del bundle; documentar alternativa ASGI convencional.

**Depende de:** Foundation. Ejecución en cloud real solo con autorización del propietario.

## 05 — Integración

Tras 01–04 aprobados: fusionar en la rama de integración, cablear `RepositoryFactory` real, prueba end-to-end echo (admin crea → worker reclama/ejecuta → resultado vía API) contra PostgreSQL real, y criterios de aceptación de la Fase 1.
