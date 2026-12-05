# PonkiOS Dashboard

Interfaz web de PonkiOS en dark mode (React, TypeScript, Vite, Tailwind CSS v4 y TanStack Query). Ver [ADR-0025](../../docs/decisions/0025-hybrid-dashboard.md).

## Desarrollo local

```bash
cd apps/dashboard
npm ci
PONKI_DEV_API_URL=https://ponki-api.vercel.app npm run dev
```

Abre `http://127.0.0.1:5173`, deja `/api-proxy` como URL de la API e introduce tu token de administrador (`pka_…`). El token se guarda únicamente en `sessionStorage` de la pestaña activa.

## Verificación

```bash
cd apps/dashboard
npm run typecheck
npm test
npm run build
```
