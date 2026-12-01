# ADR-0005: Authentication and Authorization (Phase 1)

## Estado

Accepted (Foundation). Revisar en fase 6 (dashboard) y fase 4 (aprobaciones por mensajería).

## Contexto

Fase 1 tiene un único usuario administrador y uno o varios workers locales. Requisitos: tokens revocables guardados como hash, identidad del worker derivada del token, sin registro público, sin Redis, ejecutable en Pyodide.

## Decisión

**Esquema:** `Authorization: Bearer <token>` en todas las rutas salvo `GET /health`.

**Formato de token:** opaco, `pka_` (admin) o `pkw_` (worker) + 43 caracteres base64url (32 bytes aleatorios de `secrets`). El prefijo solo enruta; la autenticación es la verificación del hash.

**Hash:** `HMAC-SHA256(PONKI_TOKEN_PEPPER, token)` en hexadecimal (`ponki_api.security.tokens.hash_token`). El pepper (≥ 32 bytes) es un secreto del Worker/entorno, nunca en Git ni en la BD. Comparación en tiempo constante.

**Administrador (MVP):** un token admin generado offline; en el entorno solo se guarda `PONKI_ADMIN_TOKEN_HASH` y `PONKI_ADMIN_USER_ID`. Revocación = rotación del secreto. Sin tabla nueva en Fase 1.

**Worker:**

- *Enrollment*: `POST /api/v1/workers/register` exige token **admin**. El administrador ejecuta el registro desde su PC (`ponki worker register`), elige nombre y capacidades de la allowlist (`Capability`), y recibe el token del worker **una sola vez**. Se crean `workers` + `worker_tokens` en una transacción.
- Autenticación: `worker_tokens.token_hash` → identidad (`worker_id`, `user_id`, `capabilities`) solo si `revoked_at IS NULL`, `expires_at > now()` y `workers.enabled`.
- TTL por defecto 90 días (máx. 365). Revocación con `revoked_at`.

**Autorización** (tabla en `ponki_contracts.routes.ROUTES`):

| Acceso | Regla |
|---|---|
| `public` | Solo `/health`, respuesta mínima. |
| `admin` | Token admin. Todo filtrado por `user_id` del admin. |
| `worker` | Token worker válido. |
| `worker_self` | Token worker cuyo `worker_id` coincide con el de la ruta; si no, 403. |
| `lease_holder` | Token worker + `lease_token` del cuerpo + `assigned_worker_id` = worker + reserva vigente; si no, 409 `LEASE_LOST` (o 404 si el trabajo no es del mismo usuario). |

Un token de worker en una ruta admin → 403 `FORBIDDEN`. Token ausente/inválido/expirado/revocado → 401 `UNAUTHENTICATED` (mismo mensaje para no revelar la causa). Las capacidades efectivas son las almacenadas; `job_types` en claim solo restringe.

**Swagger/OpenAPI** deshabilitados por defecto; solo en desarrollo local o tras autenticación admin.

## Alternativas

- Credencial de enrollment de un solo uso: requiere tabla nueva; se pospone hasta que haya varios dispositivos.
- JWT firmados: no son revocables sin lista de revocación; no aportan en un sistema con BD.
- Cloudflare Access/OIDC para admin: buena opción para el dashboard (fase 6); se evaluará entonces.

## Consecuencias

Simple y revocable. El token admin es de larga vida: guardarlo en el gestor de secretos del propietario. Rate limiting de autenticación queda para infraestructura (sin Redis: límites de Cloudflare o tabla PostgreSQL).

## Validación

`apps/api/tests/unit/test_foundation_api.py` (generación, hash, verificación). Pendiente: pruebas de la matriz de autorización por el workstream Backend sobre `ROUTES`.
