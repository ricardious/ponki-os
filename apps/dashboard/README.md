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

1. Crea el proyecto en Cloudflare Pages apuntando a `apps/dashboard`:
   - Comando de compilación: `npm run build`
   - Directorio de salida: `dist`
   - SPA fallback y cabeceras de seguridad ya incluidos en `public/_redirects` y `public/_headers`.
2. En `apps/api` (Vercel), define `PONKI_CORS_ORIGINS=https://TU-PROYECTO.pages.dev` (lista exacta, nunca `*`).
3. En tu PC, inicia el puente permitiendo ese origen:
   ```bash
   uv run ponki dashboard serve --origin https://TU-PROYECTO.pages.dev
   ```

## Verificación

```bash
cd apps/dashboard
npm run typecheck
npm test
npm run build
```
