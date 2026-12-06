# PonkiOS Dashboard

Interfaz web de PonkiOS en dark mode (React 19, TypeScript estricto, Vite, Tailwind CSS v4 y TanStack Query v5). Ver [ADR-0025](../../docs/decisions/0025-hybrid-dashboard.md).

## Desarrollo local

```bash
# Terminal 1: puente local de solo lectura en 127.0.0.1:8766 (para Cursos, Tareas, Calendario, Conocimiento e Integraciones)
uv run ponki dashboard token
uv run ponki dashboard serve

# Terminal 2: dashboard web
cd apps/dashboard
npm ci
PONKI_DEV_API_URL=https://ponki-api.vercel.app npm run dev
```

Abre `http://127.0.0.1:5173`, deja `/api-proxy` como URL de la API e introduce tu token de administrador (`pka_…`). Para las secciones académicas locales, pega el token de `ponki dashboard token` en **Ajustes** o directamente al abrir Cursos/Tareas/Conocimiento. Ambos tokens se guardan solo en `sessionStorage` de la pestaña activa.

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
