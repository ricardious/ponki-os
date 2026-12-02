# Vercel — guía de despliegue

Ejecutada el 2026-12-02 ([evidencia 0003](../../docs/evidence/0003-vercel-validation.md)).

Decisión: [ADR-0008](../../docs/decisions/0008-vercel-hosting-and-eco-polling.md). **Cada despliegue requiere autorización del propietario.**

## Configuración en el repositorio

| Archivo | Propósito |
|---|---|
| `apps/api/src/index.py` | Entrypoint: `app = create_vercel_app()` |
| `apps/api/vercel.json` | Región `iad1`, 30 s máximo, sin despliegues desde Git, exclusiones del paquete |
| `.vercelignore` | Evita subir `pylock.toml` (pensado para Pyodide), entornos, secretos y código ajeno a la API |

## Pasos

1. El propietario crea la cuenta Hobby e inicia sesión con `npx vercel@68.2.0 login`.
2. Desde la **raíz** del repositorio: `npx vercel@68.2.0 link`, con *Root Directory* `apps/api` y la inclusión de archivos externos a esa carpeta activada (hace falta `packages/contracts` y `uv.lock`).
3. Definir los secretos **solo en Production** y marcados como sensibles, con `vercel env add NOMBRE production` (entrada interactiva, nunca como argumento):
   - `PONKI_DATABASE_URL`: rol `ponki_app`, host directo de Neon. Solo el parámetro `sslmode`; quitar `channel_binding`, que asyncpg no reconoce.
   - `PONKI_TOKEN_PEPPER`, `PONKI_ADMIN_TOKEN_HASH`, `PONKI_ADMIN_USER_ID`.
   - No definir `PONKI_ENABLE_DOCS` ni la URL de migraciones.
4. Con autorización: `npx vercel@68.2.0 deploy --prod`.
5. Comprobar `/health`, `/api/v1/status`, la E2E HTTP y el worker real. El token del worker está ligado a la URL de la API, así que hay que registrarlo de nuevo.
6. Medir CPU activa en Vercel y CU-horas en Neon durante una semana.

Las previews no reciben secretos: solo responde `/health`, el resto falla cerrado.

## Comprobar el build sin desplegar

Usar una copia temporal con `.vercel/project.json` ficticio (`settings.rootDirectory = "apps/api"`) y ejecutar `npx vercel@68.2.0 build --yes` desde su raíz.
