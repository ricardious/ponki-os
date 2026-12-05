# Evidencia 0013 — Revisión de seguridad y preparación para producción (Fase 7)

- Fecha: 2026-12-05 (UTC)
- Alcance: `apps/api`, `workers/local`, `apps/dashboard`, `apps/meet-captions`, `.github/workflows/ci.yml` y configuración de producción desplegada.
- Método: revisión estática orientada a fronteras de confianza, verificación de dependencias y pruebas automatizadas.

## Hallazgos resueltos

| ID | Área | Hallazgo | Resolución |
|---|---|---|---|
| SEC-01 | `apps/dashboard` | `npm audit` reportó 3 vulnerabilidades (2 críticas, 1 moderada) en `vitest` 3.x / `tinypool` / `@vitest/mocker` (solo devDependencies de pruebas). | Actualizado `vitest` a `5.1.2` (`npm audit` → **0 vulnerabilidades**, 5/5 pruebas y build en verde). |
| SEC-02 | `apps/dashboard` | `public/_redirects` con `/* /index.html 200` fallaba en Cloudflare Pages (código `100324`). | Eliminado en PR #31; SPA fallback nativo + cabeceras estrictas en `public/_headers` verificadas en producción ([evidencia 0012](0012-dashboard-deploy.md)). |
| SEC-03 | Operación local | Faltaba comprobación unificada de permisos `0600` y respaldos verificados con protección contra tar-slip. | Implementados `ponki doctor` y `ponki backup create/verify/restore` (sin incluir `~/.config/ponki/`, modo `0600`, manifiesto SHA-256 y rechazo de symlinks/rutas relativas maliciosas). |
| SEC-04 | Documentación | `SECURITY.md` y `docs/OPERATIONS.md` no estaban creados todavía. | Creados `SECURITY.md` y `docs/OPERATIONS.md` con runbook de rotación, cuotas y recuperación. |

## Controles verificados

- **API (`apps/api`):**
  - Autenticación obligatoria en todas las rutas salvo `/health`; `/docs` y `/openapi.json` devuelven `404` en producción.
  - SQL parametrizado con `asyncpg`, `FOR UPDATE SKIP LOCKED`, triggers de solo inserción en `artifacts`/`approvals`, rol `ponki_app` sin DDL ni `DELETE` en tablas de auditoría (migración `0003`).
  - Límite de cuerpo `64 KiB` (`413`), errores sanitizados (`500` nunca filtra secretos) y CORS estricto por lista permitida (`PONKI_CORS_ORIGINS`, sin `*`).
- **Worker local y puentes (`workers/local`):**
  - Agentes aislados con `bwrap` + proxy `pasta` por lista blanca de hosts ([evidencia 0005](evidence/0005-agent-isolation.md)); nunca reciben tokens académicos ni de base de datos.
  - `ponki classes live` y `ponki dashboard serve` escuchan exclusivamente en `127.0.0.1`, validan `Host` contra DNS rebinding, exigen token `0600` con `hmac.compare_digest` y el puente del dashboard es estrictamente `GET` (solo lectura) con `Origin` por lista explícita.
  - Bot de Telegram restringido al chat privado del propietario; aprobaciones ligadas a `result_sha256`, nunca entregas.
  - Sin secretos rastreados en Git (verificado también por job `quality` de CI).
- **Dashboard (`apps/dashboard`):**
  - Tokens en `sessionStorage` de la pestaña activa; sin `dangerouslySetInnerHTML`; cabeceras `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` activas en `https://ponki-dashboard.pages.dev`.

## Pendientes del propietario (bloquean etiqueta `v1.0.0`)

- **S1:** Rotar contraseña de `neondb_owner` en Neon.
- **S3:** Revocar y reemplazar el token del bot de Telegram en `@BotFather`.
- **D4:** Revisar consumo real de 1 semana en Vercel y Neon.
- **Respaldo externo:** guardar copia cifrada de `~/.config/ponki-cloud/cloud.env`, del respaldo generado por `ponki backup create` y de la bóveda de Obsidian.
