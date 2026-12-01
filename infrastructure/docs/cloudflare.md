# Cloudflare Python Workers + Hyperdrive — configuración y despliegue futuro

> **Estado:** ejecutado el 2026-12-01 con autorización del propietario: Hyperdrive `ponki-coordination` (`55e8413f87164e9893ee667eaddb96d9`, caché desactivada) y Worker `ponki-api` desplegado. Resultados en [`docs/evidence/0002-cloud-validation.md`](../../docs/evidence/0002-cloud-validation.md). Todo paso marcado 🔒 sigue requiriendo autorización explícita del propietario.
>
> **Orden en un Worker nuevo:** `deploy` primero y `secret put` después. Si `secret put` se ejecuta antes, crea una versión provisional que puede atender peticiones durante la propagación (404 observado).

## Piezas

| Elemento | Valor |
|---|---|
| Worker | `ponki-api` (`apps/api/wrangler.jsonc`), entrypoint `src/worker.py` → `asgi.entrypoint(app)` |
| Runtime | `compatibility_date` 2026-11-30, flag `python_workers` → Pyodide con CPython 3.14.2 |
| Binding | `HYPERDRIVE` → configuración `ponki-coordination` **con caché desactivada** |
| Secretos | `PONKI_TOKEN_PEPPER`, `PONKI_ADMIN_TOKEN_HASH` (y `PONKI_ADMIN_USER_ID`) vía `wrangler secret put` |
| Bundle | ~11,0 MiB sin comprimir, ~2,7 MiB gzip (límite 64 MiB); `preview_urls: false`; observabilidad activada |
| Herramientas | uv ≥ 0.13.4 (CI: 0.13.10), workers-py 1.17.9, wrangler 4.169.1 (lo resuelve pywrangler), Node 22 |

Ejecutar Pywrangler **siempre** con `infrastructure/scripts/pywrangler.sh` (fuerza `UV_NO_EDITABLE=1`; sin ello el contrato se vendoriza como `.pth` y el Worker falla — ADR-0003).

## Caché SQL desactivada

Hyperdrive cachea por defecto las lecturas y **no invalida en escrituras**. Una lectura cacheada de `worker_tokens`, `jobs` o permisos podría aceptar un token revocado o mostrar un estado de reserva obsoleto. Por eso:

- La configuración se crea con `--caching-disabled` (flag de CLI; no existe como clave de `wrangler.jsonc`).
- En la Fase 1 hay **un único** binding, el de coordinación. Si en el futuro se quiere caché para lecturas públicas no sensibles, será una configuración y binding distintos (`HYPERDRIVE_CACHED`), aprobados por ADR.
- Tras crearla, verificar con `wrangler hyperdrive get <id>` que `caching.disabled` es `true`.

## Desarrollo local (validado)

```bash
docker compose up -d --wait postgres
cp apps/api/.env.example apps/api/.env              # CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE
cp apps/api/.dev.vars.example apps/api/.dev.vars    # secretos locales
infrastructure/scripts/pywrangler.sh sync
python3 infrastructure/scripts/check_worker_bundle.py
infrastructure/scripts/pywrangler.sh dev            # http://localhost:8787
```

Comprobado el 2026-12-01: con el id de marcador `000…0` y la variable anterior, wrangler muestra `env.HYPERDRIVE … local`, y asyncpg (0.31, Pyodide) conecta a `ponki_dev` como `ponki_app` con `ssl=False` hacia el proxy local. La variable también se puede exportar en el shell; si existe `.dev.vars`, el contenido de `.env` no se expone como variable del Worker. En local no hay pooling ni caché.

## 🔒 Primera puesta en marcha (pendiente de autorización)

Prerrequisitos: proyecto Neon configurado según [neon.md](neon.md); cuenta Cloudflare (Workers Free); uv ≥ 0.13.4.

```bash
cd apps/api
# 1. Sesión del propietario (OAuth en el navegador). No guardar tokens en el repo.
npx wrangler@4.169.1 login

# 2. Hyperdrive de coordinación SIN caché. La cadena se lee sin eco para no dejarla en el historial.
read -rs PONKI_HD_URL   # postgresql://ponki_app:<pw>@<host-directo-neon>/ponki
npx wrangler@4.169.1 hyperdrive create ponki-coordination \
  --connection-string="$PONKI_HD_URL" --caching-disabled --sslmode require
unset PONKI_HD_URL
npx wrangler@4.169.1 hyperdrive get <id>   # comprobar caching disabled
#    Copiar <id> (no es secreto) en wrangler.jsonc mediante un PR.

# 3. Secretos del Worker (prompt interactivo; nunca como argumento)
npx wrangler@4.169.1 secret put PONKI_TOKEN_PEPPER
npx wrangler@4.169.1 secret put PONKI_ADMIN_TOKEN_HASH
npx wrangler@4.169.1 secret put PONKI_ADMIN_USER_ID

# 4. Migrar la base antes de desplegar (migrations.md), luego desplegar
cd ../..
PONKI_DEPLOY_APPROVED=1 infrastructure/scripts/pywrangler.sh deploy
curl -fsS https://ponki-api.<subdominio>.workers.dev/health
```

Verificar los nombres exactos de los flags con `npx wrangler hyperdrive create --help` antes de ejecutar (por ejemplo, si `--sslmode` se acepta en la versión instalada).

## Validación cloud pendiente (Fase 1, integración)

Registrar los resultados en una nueva evidencia (`docs/evidence/`) a través del coordinador:

1. `GET /health` desde `workers.dev`; cold start con snapshot y en caliente.
2. asyncpg a través de Hyperdrive real: sentencias preparadas con pooling en modo transacción, TLS Hyperdrive → Neon.
3. Transacción con `FOR UPDATE SKIP LOCKED` desde dos clientes concurrentes; rechazo de reservas obsoletas.
4. **CPU por petición** (Workers Logs / métricas: `cpuTime`) frente al límite Free de 10 ms. Es el principal riesgo (ver [costs.md](costs.md)).
5. Comportamiento con Neon suspendido (primer acceso) y con Hyperdrive cerca de ~20 conexiones a origen.
6. Cron Trigger (cuando exista el handler `scheduled`).

## Cron Triggers

El handler Python es `async def scheduled(self, controller, env, ctx)` en una clase `WorkerEntrypoint`. Se añade al integrar `recover_expired` y se declara en `wrangler.jsonc` con `"triggers": {"crons": ["0 * * * *"]}`. Cada ejecución despierta Neon al menos 5 min: preferir intervalos largos y, si el workstream PostgreSQL lo aprueba, recuperación perezosa durante el claim. Free: 5 cron triggers por cuenta y 10 ms de CPU por ejecución. Los cambios tardan hasta 15 min en propagarse.

## Operación

- Versiones y rollback: `npx wrangler versions list`, `npx wrangler rollback [<version-id>]`.
- Logs en vivo: `npx wrangler tail ponki-api` (no registrar tokens ni payloads sensibles).
- Rotación: `wrangler secret put` reemplaza un secreto; `wrangler hyperdrive update <id> --connection-string=...` tras rotar la contraseña de `ponki_app`.
- Baja: `npx wrangler delete ponki-api` y `npx wrangler hyperdrive delete <id>` (destructivo, solo con autorización).

## Despliegue desde CI (futuro, no configurado)

CI actual **no** tiene credenciales ni despliega. Si el propietario lo aprueba más adelante: GitHub Environment `production` con revisores obligatorios, `workflow_dispatch`, token de API Cloudflare con permisos mínimos (Workers Scripts: Edit en la cuenta) guardado como secreto del Environment, y el mismo `pywrangler.sh deploy` con `PONKI_DEPLOY_APPROVED=1`. Las migraciones siguen siendo un paso manual previo.

## Contingencia si Python Workers resulta bloqueante

Señales: CPU real por petición por encima de 10 ms sostenidamente en Free (errores 1102/"exceeded CPU"), incompatibilidad de asyncpg con Hyperdrive real, o cold starts por encima del límite de arranque de 1 s.

Opciones, de menor a mayor cambio, **manteniendo PostgreSQL/Neon y el mismo `create_app()`**:

1. Workers Paid (5 USD/mes, 30 s de CPU por petición). Implica pago: requiere aprobación.
2. Hosting ASGI convencional con nivel gratuito (Uvicorn + pool asyncpg directo a Neon con TLS, sin Hyperdrive). Candidatos a evaluar en su momento con sus cuotas vigentes: Google Cloud Run, Koyeb, Render u otro. Cuotas y condiciones no verificadas en este workstream.
3. API en la PC del propietario expuesta mediante Cloudflare Tunnel: descartado por defecto (PROJECT_SPEC: no abrir puertos de la PC y la nube debe conservar la cola con la PC apagada).

Si se confirma el bloqueo, el coordinador registrará un ADR propuesto con la evidencia, la alternativa elegida, cuotas y costes; no se contratará nada sin aprobación.
