# PonkiOS — Operaciones, copias de seguridad y recuperación

[Inicio](../README.md) · [Instalación y actualización](SETUP.md) · [Política de seguridad](../SECURITY.md)

| ¿Qué necesitas hacer? | Por dónde empezar |
|---|---|
| Comprobar si todo funciona | [Diagnóstico diario](#1-monitoreo-y-diagnóstico-diario) |
| Cambiar de PC | [Crear y verificar una copia](#crear-y-verificar-un-respaldo) y [restaurarla](#restaurar-un-respaldo) |
| Recuperar la conexión o los datos del panel | [Fallos frecuentes](#3-recuperación-ante-fallos) |
| Responder a una credencial expuesta | [Rotación y respuesta a incidentes](#4-rotación-de-credenciales-y-respuesta-a-incidentes) |

## 1. Monitoreo y diagnóstico diario

Desde la raíz del repositorio, empieza por estas dos comprobaciones. Ninguna llama a modelos de IA.

```bash
uv run ponki doctor
uv run ponki status
```

- **`doctor`** revisa permisos, herramientas, la conexión a la API y la antigüedad de la última sincronización. Sale con código `1` si detecta un fallo crítico.
- **`status`** muestra si la API responde y el estado del worker local. Los detalles del servidor y la base de datos requieren el token de administrador.

Si la API responde pero faltan alertas o datos, revisa los servicios locales en Linux.

```bash
systemctl --user status ponki-worker ponki-telegram-bot ponki-dashboard-bridge
systemctl --user status ponki-academic-sync.timer ponki-academic-alerts.timer
```

Si un servicio falla, el bot te escribe «🚨 PonkiOS: falló…», como máximo una vez cada 6 horas por servicio. El aviso no depende de Python, pero sí de que la PC tenga red. Mira el motivo con el comando que incluye el mensaje.

### Revisión de cuotas (planes gratuitos)

| Servicio | Qué revisar mensualmente | Señal de alerta |
|---|---|---|
| **Vercel (Hobby)** | Invocaciones de función y CPU activa de `ponki-api` | Aumento brusco si el worker sale de modo eco (ADR-0008) |
| **Neon (Free)** | Horas de cómputo (CU-hours) y almacenamiento | Neon no suspende entre sondeos si el intervalo de polling baja de 30 min |
| **Cloudflare Pages** | Despliegues y solicitudes estáticas de `ponki-dashboard` | Sin costo por ancho de banda estático; revisar cabeceras de seguridad |
| **OpenCode / Codex** | Uso de tu suscripción de modelos | Las llamadas a modelos siempre requieren confirmación o consulta explícita en Telegram |

## 2. Copias de seguridad y recuperación

Lo único irremplazable vive en `~/.local/share/ponki/` (transcripciones anonimizadas, fechas anunciadas `notices.json`, registro `ledger` de notas, estado de alertas y conversación del bot) y en tu bóveda de Obsidian. Los secretos de `~/.config/ponki/` **nunca** se incluyen en el respaldo: en una PC nueva se regeneran según [SETUP.md](SETUP.md).

### Crear y verificar un respaldo

```bash
uv run ponki backup create -o ~/ponki-data-$(date +%Y%m%d).tar.gz
uv run ponki backup verify ~/ponki-data-$(date +%Y%m%d).tar.gz
```

El archivo se crea con permisos `0600` e incluye `manifest.json` con el SHA-256 de cada archivo. **Cífralo antes de copiarlo fuera de la PC:**

```bash
age -p -o ~/ponki-data-$(date +%Y%m%d).tar.gz.age ~/ponki-data-$(date +%Y%m%d).tar.gz
# o con GPG:
gpg --symmetric --cipher-algo AES256 ~/ponki-data-$(date +%Y%m%d).tar.gz
```

Guarda también una copia cifrada fuera de la PC de `~/.config/ponki-cloud/cloud.env` y de tu bóveda de Obsidian.

### Restaurar un respaldo

```bash
# 1. Detener servicios locales
systemctl --user stop ponki-telegram-bot ponki-worker ponki-dashboard-bridge 2>/dev/null || true

# 2. Descifrar y verificar integridad antes de tocar los datos
age -d -o ponki-data.tar.gz ponki-data.tar.gz.age
uv run ponki backup verify ponki-data.tar.gz

# 3. Restaurar (pide confirmación; --overwrite solo si el directorio ya tiene archivos)
uv run ponki backup restore ponki-data.tar.gz --overwrite

# 4. Reiniciar servicios y comprobar
systemctl --user start ponki-worker ponki-telegram-bot ponki-dashboard-bridge
uv run ponki doctor
```

## 3. Recuperación ante fallos

- **Una actualización salió mal:** `./install.sh --rollback` vuelve a la versión anterior.
- **PC apagada o reiniciada:** los trabajos encolados permanecen `QUEUED` en Neon; reservas expiradas se recuperan automáticamente. Al encender, `loginctl enable-linger` reinicia `ponki-worker` y `ponki-telegram-bot`.
- **Token de UEDi caducado:** `ponki academic sync` avisa; vuelve a ejecutar `uv run ponki academic login`.
- **Dashboard sin datos académicos:** comprueba que el puente local esté corriendo (`uv run ponki dashboard serve --origin https://ponki-dashboard.pages.dev`) y que el token coincida con `uv run ponki dashboard token`.
- **Despliegue de la API (Vercel):** automático con el workflow `API deploy` ([api-deploy.yml](../.github/workflows/api-deploy.yml)) en cada push a `main` que toque `apps/api/`, `packages/contracts/`, `pyproject.toml` o `uv.lock` (secretos `VERCEL_TOKEN`, `VERCEL_ORG_ID` y `VERCEL_PROJECT_ID`; los secretos de runtime siguen exclusivamente en Vercel). Despliegue manual de respaldo: `npx --yes vercel@68.2.0 deploy --prod --yes`.
- **Migraciones en Neon:** siempre antes de desplegar cambios de esquema incompatibles, creando una rama temporal `pre-<rev>` y ejecutando `infrastructure/scripts/migrate.sh -x app_role=ponki_app upgrade head` (ver [migrations.md](../infrastructure/docs/migrations.md)). Después confirma la revisión con `migrate.sh current` y regístrala: `gh variable set PONKI_SCHEMA_REVISION --body <rev>`. Sin ese paso, `API deploy` se detiene ([ADR-0032](decisions/0032-safe-updates-and-failure-notices.md)).
- **Despliegue del Dashboard (Cloudflare Pages):** automático con el workflow `Dashboard deploy` en cada push a `main` que toque `apps/dashboard/` (secretos `CLOUDFLARE_API_TOKEN` y `CLOUDFLARE_ACCOUNT_ID`). Si el token caduca o se revoca, el workflow falla en «Check deploy secrets» o en el paso de `wrangler`; renuévalo y relanza con *Run workflow*. Despliegue manual de respaldo:
  ```bash
  cd apps/dashboard && npm ci && npm run build
  wrangler pages deploy dist --project-name ponki-dashboard --branch main
  ```

## 4. Rotación de credenciales y respuesta a incidentes

- **Contraseña de `neondb_owner` (S1):** rotar en la consola de Neon y actualizar `PONKI_MIGRATIONS_DATABASE_URL` únicamente en tu copia local segura (nunca en Vercel ni Git).
- **Token del bot de Telegram (S3):** revocar en `@BotFather` (`/revoke`), sustituir `~/.config/ponki/telegram.token` (`chmod 600`) y reiniciar `ponki-telegram-bot.service`.
- **Token de worker comprometido:** revocar en `worker_tokens` (`revoked_at = now()`) y volver a registrar con `ponki worker register`.
- **Sesiones del dashboard:** `/cerrarsesiones` en Telegram las cierra todas. Rotar el token admin no las cierra.
- **Token del puente local o Meet captions:** borrar `~/.config/ponki/dashboard.token` o `live.token`, generar uno nuevo con `ponki dashboard token` / `ponki classes token` y reiniciar el servicio.
- **Token admin comprometido:** generar un nuevo `pka_…`, recalcular su hash HMAC con `PONKI_TOKEN_PEPPER`, actualizar `PONKI_ADMIN_TOKEN_HASH` en Vercel y redesplegar.

## 5. Checklist de cierre para release estable (`v1.0.0`)

- [x] CI verde en todos los módulos (`Lint/boundaries`, `Tests PostgreSQL 18`, `Cloudflare Worker bundle`, `Dashboard`) y despliegue automático en `main` (`API deploy` + `Dashboard deploy`).
- [x] Auditoría de seguridad y 0 vulnerabilidades en `npm audit` ([evidencia 0013](evidence/0013-security-and-readiness.md)).
- [x] Herramientas locales de diagnóstico y respaldo verificado (`ponki doctor`, `ponki backup`).
- [x] Migración `0005` aplicada y verificada en Neon; API en Vercel y Dashboard en Cloudflare Pages sincronizados.
- [ ] Propietario: rotar token de Telegram (**S3**), contraseña de `neondb_owner` (**S1**) y activar 2FA en Vercel.
- [ ] Propietario: respaldar `~/.config/ponki-cloud/cloud.env` fuera de la PC y hacer el primer `ponki backup create` cifrado.
- [ ] Propietario: actualizar servicios en la PC Fedora y completar las validaciones reales en [PROGRESS.md](PROGRESS.md).
- [ ] Etiquetar `v1.0.0` con autorización explícita del propietario.
