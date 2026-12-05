# Evidencia 0012 — Despliegue del Dashboard en Cloudflare Pages y CORS en Vercel

- Fecha: 2026-12-05 (UTC)
- Autorización: explícita del propietario.
- Código desplegado: `main` = `e9d2482` (PR #30, CI 4/4 en verde).

## Recursos

| Recurso | Configuración |
|---|---|
| Cloudflare Pages `ponki-dashboard` | Producción en `https://ponki-dashboard.pages.dev` (`apps/dashboard/dist` + `public/_headers`; sin `_redirects`, que Cloudflare Pages rechaza con código `100324` por bucle al ya servir `/index.html` en SPA) |
| Vercel `ponki-api` (Hobby) | Redesplegado desde archivo limpio (`git archive origin/main`); variable `PONKI_CORS_ORIGINS=https://ponki-dashboard.pages.dev` solo en Production |

## Resultados verificados

| Prueba | Resultado |
|---|---|
| `GET https://ponki-dashboard.pages.dev/` | `HTTP/2 200`, `text/html; charset=utf-8` |
| Cabeceras de seguridad (`public/_headers`) | `x-frame-options: DENY`, `x-content-type-options: nosniff`, `referrer-policy: no-referrer`, `permissions-policy: camera=(), microphone=(), geolocation=()` |
| Fallback SPA `GET /approvals` | `HTTP/2 200`, `text/html; charset=utf-8` |
| `GET https://ponki-api.vercel.app/health` | `200`, `{"status":"ok"}` |
| Preflight `OPTIONS /api/v1/status` con `Origin: https://ponki-dashboard.pages.dev` | `HTTP/2 204`, `access-control-allow-origin: https://ponki-dashboard.pages.dev`, `vary: Origin` |
| Preflight `OPTIONS /api/v1/status` con `Origin: https://evil.test` | `HTTP/2 405`, sin `access-control-allow-origin` |
| Ruta privada sin token y `/docs` | `401` y `404` |

## Pendiente

- Iniciar sesión en `https://ponki-dashboard.pages.dev` desde el navegador del propietario y conectar el puente local con `uv run ponki dashboard serve --origin https://ponki-dashboard.pages.dev`.
