# PonkiOS Dashboard

El [panel web](https://ponki-dashboard.pages.dev) consulta dos fuentes. Puedes comprobar cuál falla según la sección que quieras abrir.

![Resumen del dashboard con datos inventados](../../docs/images/dashboard-overview.png)

Las demás secciones y el flujo de acceso están en [Cómo funciona](../../docs/HOW_IT_WORKS.md#el-dashboard).

| Sección | Conexión | Acceso |
|---|---|---|
| Trabajos, aprobaciones y workers | API de PonkiOS | Código de `/entrar` o token de administrador |
| Cursos, tareas, calendario y apuntes | Puente en `127.0.0.1:8766` | `ponki dashboard open` o token local en **Ajustes** |

Si ves los trabajos pero faltan los cursos, abre el panel en la misma PC que ejecuta el puente y sigue la [guía de diagnóstico](../../docs/OPERATIONS.md#3-recuperación-ante-fallos).

La interfaz usa React 19, TypeScript, Vite, Tailwind CSS v4 y TanStack Query v5. La [decisión de arquitectura](../../docs/decisions/0025-hybrid-dashboard.md) explica la separación de datos.

## Desarrollo local

Inicia primero la [API local](../../docs/DEVELOPMENT.md) y usa credenciales de desarrollo. Si cambias `PONKI_DEV_API_URL` para apuntar a producción, las acciones del panel afectarán a trabajos reales.

```bash
# Terminal 1: puente local de solo lectura en 127.0.0.1:8766 (para Cursos, Tareas, Calendario, Conocimiento e Integraciones)
uv run ponki dashboard token
uv run ponki dashboard serve

# Terminal 2: dashboard web
cd apps/dashboard
npm ci
npm run dev
```

Abre `http://127.0.0.1:5173`, deja `/api-proxy` como URL de la API e introduce tu token de administrador (`pka_…`). Para las secciones académicas locales, pega el token de `ponki dashboard token` en **Ajustes** o directamente al abrir Cursos/Tareas/Conocimiento. Ambos tokens se guardan solo en `sessionStorage` de la pestaña activa.

En uso normal no hace falta copiar tokens: entra con el código de `/entrar` (Telegram) o con `uv run ponki dashboard open` en la PC. La sesión dura 30 días en ese equipo y se guarda en `localStorage` ([ADR-0029](../../docs/decisions/0029-dashboard-login-codes.md)). La CSP de `public/_headers` solo permite conectar con la API desplegada y con loopback; ajústala si usas otro dominio.

## Hosting estático (Cloudflare Pages)

El dashboard está desplegado en `https://ponki-dashboard.pages.dev` (sin archivo `_redirects`, ya que Cloudflare Pages sirve `/index.html` automáticamente para rutas SPA; las cabeceras de seguridad viven en `public/_headers`).

1. **Despliegue automático:** cada push a `main` que modifique `apps/dashboard/` (o el propio workflow) ejecuta [`.github/workflows/dashboard-deploy.yml`](../../.github/workflows/dashboard-deploy.yml): `npm ci`, typecheck, pruebas, build y `wrangler pages deploy dist --branch main`. También se puede lanzar a mano desde *Actions → Dashboard deploy → Run workflow*. Los cambios fuera de esa carpeta no despliegan.

   Requiere dos secretos del repositorio (los configura el propietario):
   - `CLOUDFLARE_API_TOKEN`: token de API de Cloudflare con un único permiso, **Account → Cloudflare Pages → Edit**, limitado a esta cuenta.
   - `CLOUDFLARE_ACCOUNT_ID`: ID de la cuenta (`wrangler whoami`).

   Despliegue manual de respaldo, desde `apps/dashboard`:
   ```bash
   npm run build
   wrangler pages deploy dist --project-name ponki-dashboard --branch main
   ```
2. En `apps/api` (Vercel), `PONKI_CORS_ORIGINS=https://ponki-dashboard.pages.dev` (lista exacta, nunca `*`).
3. En tu PC, inicia el puente permitiendo ese origen:
   ```bash
   uv run ponki dashboard serve --origin https://ponki-dashboard.pages.dev
   ```

## Verificación

```bash
cd apps/dashboard
npm run typecheck
npm test
npm run build
```
