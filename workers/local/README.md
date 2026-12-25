# PonkiOS — Worker local (`ponki`)

El worker recoge trabajos de la API y los ejecuta en tu PC. La herramienta `ponki` permite registrar el equipo, consultar trabajos y administrar integraciones. El worker se comunica con la API por HTTP(S) y nunca se conecta a PostgreSQL.

Para configurar Moodle, Telegram o los servicios automáticos, sigue la [guía de instalación](../../docs/SETUP.md). Para explorar los comandos disponibles, ejecuta `uv run ponki --help` desde la raíz del repositorio.

## Uso

```bash
uv sync --all-packages --all-groups

# 1) Enrollment (una vez). El token admin se lee de PONKI_ADMIN_TOKEN o se pide oculto;
#    nunca se acepta como argumento ni se guarda.
uv run ponki --api-url https://api.ejemplo.dev worker register --name mi-pc

# 2) Ejecutar el worker (Ctrl-C / SIGTERM = apagado ordenado)
uv run ponki worker start --concurrency 1 --log-format console

# Administración (requiere PONKI_ADMIN_TOKEN)
uv run ponki status
uv run ponki worker status
uv run ponki jobs create -m "hola"
uv run ponki jobs list --status QUEUED
uv run ponki jobs show <job_id>
```

El registro recuerda la API en `worker.json`. Puedes comprobarla con `uv run ponki status` al abrir otra terminal. Una opción `--api-url` explícita tiene prioridad sobre `PONKI_API_URL`, y ambas sobre la URL guardada.

## Diseño

| Módulo | Responsabilidad |
|---|---|
| `client.py` | Cliente HTTPX tipado construido desde `ponki_contracts.routes`; mapea el sobre de error a excepciones; no sigue redirecciones. |
| `credentials.py` | Token del worker en `$PONKI_CONFIG_DIR` o `~/.config/ponki/worker.json` (0600, directorio 0700); rechaza archivos legibles por otros. |
| `handlers.py` | Registro **explícito** de handlers. Fase 1: solo `echo`. Payload y resultado se validan con los modelos del contrato. |
| `executor.py` | Ejecuta un trabajo: heartbeat de reserva, timeout, cancelación cooperativa, `complete`/`fail` con reintentos. |
| `runtime.py` | Heartbeat del worker, polling adaptativo, concurrencia limitada, reconexión, apagado ordenado. |
| `backoff.py` | Backoff exponencial con jitter y polling adaptativo (puros, testeables). |
| `logs.py` | Logs estructurados JSON/consola con redacción de secretos. |
| `cli.py` | Comandos Typer/Rich. |

### Comportamiento

- **Autenticación:** el primer heartbeat valida el token. 401/403 en rutas de worker detienen el worker (token revocado/expirado o worker deshabilitado); no se reintenta en bucle.
- **Capacidades:** se declaran al registrar (las del registro local). En el claim, `job_types` se acota a la intersección entre handlers locales y capacidades concedidas.
- **Polling:** con trabajo, se vuelve a reclamar de inmediato; con cola vacía, la espera crece de `--poll-min` a `--poll-max`. `retry_after_seconds` y `poll_interval_seconds` del servidor son un **suelo**; el jitter solo alarga.
- **Modo ahorro (por defecto):** tras 10 min sin trabajos, consulta y aviso de vida van juntos cada 30 min para que Neon pueda suspenderse (ADR-0008). `--no-eco` lo desactiva. `ponki worker poke`, o `ponki jobs create` en la misma PC, hace que el worker revise en ~2 s.
- **Errores de red / 5xx / 429:** backoff exponencial con jitter (respeta `Retry-After`); se registran `api.disconnected` y `api.reconnected` una sola vez por corte.
- **Reservas:** el vencimiento se calcula con reloj monotónico a partir de `expires_at - server_time` (inmune al desfase de reloj). Se renueva cada `min(heartbeat_interval, restante/3)`.
- **`LEASE_LOST`** (cancelado, reemplazado, vencido, finalizado) en heartbeat o al reportar: se detiene el handler y se descarta el resultado. Si la red cae y la reserva vence localmente, el trabajo se abandona sin reportar; el servidor lo recupera.
- **Reporte:** `complete`/`fail` se reintentan mientras la reserva sigue vigente; la API responde la misma confirmación a una réplica (ADR-0006).
- **Timeout:** `min(timeout del handler, --job-timeout, deadline_at)`. Al vencer, se cancela el handler y se reporta `fail` con `timeout` (reintentable).
- **Apagado:** deja de reclamar, espera a los trabajos en curso durante `shutdown_grace_seconds` y luego los cancela reportando `worker_shutdown` (reintentable) para que se reencolen sin esperar a que venza la reserva.
- **Tipos desconocidos:** nunca se ejecutan. Si el servidor entrega uno, se reporta `fail` con `unsupported_job_type` (no reintentable).

### Códigos de error reportados por el worker

| Código | Reintentable | Causa |
|---|---|---|
| `unsupported_job_type` | no | Tipo sin handler local o desconocido en el contrato |
| `invalid_payload` | no | Payload no cumple el modelo del contrato |
| `invalid_result` | no | El handler devolvió un resultado inválido |
| `deadline_exceeded` | no | `deadline_at` ya pasó al reclamar |
| `handler_error` | sí | Excepción del handler (solo se envía el tipo, nunca el mensaje) |
| `timeout` | sí | Límite de tiempo alcanzado |
| `worker_shutdown` | sí | Worker detenido durante la ejecución |

## Seguridad

- HTTPS obligatorio salvo loopback o `PONKI_ALLOW_INSECURE_HTTP=1` explícito; URLs con credenciales, query o fragmento se rechazan.
- El token del worker queda **anclado** a la URL que lo emitió: `worker start` se niega a enviarlo a otra API.
- Los logs redactan claves sensibles (`token`, `authorization`, `secret`, …), patrones `pka_/pkw_` y `Bearer`. Los payloads no se registran (solo su tamaño); de las excepciones solo se registra el tipo.
- Los payloads son datos no confiables: el handler `echo` los devuelve sin interpretarlos y la CLI los muestra sin interpretar markup.

## Pruebas

```bash
uv run pytest workers/local
```

Usan una API falsa en memoria (`tests/conftest.py`) sobre `httpx.MockTransport` que implementa las rutas de `ponki_contracts.routes`, la matriz de autorización, reservas con razones de `LEASE_LOST`, réplicas idempotentes e inyección de fallos (5xx, 429, errores de conexión). No requieren red, backend ni PostgreSQL.

## Agentes (Fase 2)

Solo Linux con `systemd` de usuario, `pasta` y `bwrap`. Sin aislamiento o sin sesión propia, el worker no ofrece el agente.

```bash
uv run ponki agent login codex                 # sesión separada de ~/.codex
uv run ponki agent configure-opencode --model proveedor/modelo --host api.proveedor.com
uv run ponki agent login opencode
uv run ponki agent status                      # no llama a ningún modelo
uv run ponki agent menu                        # IA del chat y consumo diario
uv run ponki worker register --name mi-pc --force   # concede las capacidades de los agentes listos

uv run ponki agent run codex -p "..."          # consume tu suscripción; el prompt se guarda en Neon
uv run ponki jobs artifacts <job_id>
uv run ponki jobs approve <job_id>             # o reject / cancel
```

Requiere una API con contratos 0.2.0 y la migración 0002. Sesiones en `~/.config/ponki/agents/`; artefactos y logs en `~/.local/share/ponki/` (`PONKI_DATA_DIR` lo cambia). Límites en la [evidencia 0006](../../docs/evidence/0006-agent-adapters.md).

## Clases, estudio y texto no confiable

| Módulo | Responsabilidad | Decisión |
|---|---|---|
| `classes/watch.py`, `classes/partial.py` | Detectan clases nuevas en Drive y leen solo la transcripción | [ADR-0033](../../docs/decisions/0033-automatic-class-recordings.md) |
| `classes/calendar.py`, `classes/schedule.py`, `classes/attend.py` | Horario y entrada a Meet | [ADR-0034](../../docs/decisions/0034-automatic-notes-and-class-attendance.md) |
| `classes/setup.py`, `classes/setup.html` | Página que instala y conecta la extensión | [ADR-0034](../../docs/decisions/0034-automatic-notes-and-class-attendance.md#conexión-guiada) |
| `classes/live.py`, `classes/phrases.py` | Clase en vivo y frases de cada catedrático | [ADR-0035](../../docs/decisions/0035-learned-teacher-phrases.md) |
| `study.py` | Repaso espaciado y simulacros, sin IA | [ADR-0031](../../docs/decisions/0031-exam-study.md) |
| `untrusted.py`, `hidden_text.py` | Texto oculto o dirigido a la IA | [ADR-0030](../../docs/decisions/0030-untrusted-text-and-prompt-injection.md) |

Los comandos de clases están en la [guía de instalación](../../docs/SETUP.md#7-clases-en-vivo-opcional).
