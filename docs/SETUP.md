# Instalar PonkiOS en una PC

Guía para poner en marcha la parte local de PonkiOS (worker, bot, alertas y clases) en una PC con Linux. La API y la base de datos ya están en la nube (Vercel y Neon) y no se reinstalan.

Está escrita a partir de la PC actual (Fedora); todavía no se ha seguido en una PC nueva. En otra distribución cambian los nombres de los paquetes.

## 1. Programas

```bash
sudo dnf install git ffmpeg rclone poppler-utils bubblewrap passt
curl -LsSf https://astral.sh/uv/install.sh | sh   # uv
```

| Programa | Para qué |
|---|---|
| `uv` | Python 3.14 y dependencias |
| `ffmpeg` | Extraer la transcripción de las grabaciones de Meet |
| `rclone` | Leer las grabaciones compartidas en Drive |
| `pdftotext` (poppler) | Leer PDFs para las notas |
| `bwrap`, `pasta` | Aislar a los agentes de IA (ADR-0009) |
| `opencode` | El agente de IA (ver paso 5) |

## 2. Código

```bash
git clone https://github.com/ricardious/ponki-os.git ~/ponki-os
cd ~/ponki-os
uv sync
uv run ponki status
```

`ponki status` debe decir que la API responde.

## 3. Registrar la PC como worker

Hace falta el token de administrador una sola vez:

```bash
export PONKI_API_URL=https://ponki-api.vercel.app
uv run ponki worker register --name otra-pc   # pide el token admin (pka_…)
```

El token del worker queda en `~/.config/ponki/worker.json` (0600). Cada PC tiene su propio worker; no copies ese archivo de otra PC.

## 4. Accesos

Cada acceso se crea de nuevo en la PC. Ninguno pide tu contraseña a PonkiOS.

| Acceso | Cómo | Dónde queda |
|---|---|---|
| UEDi | `uv run ponki academic login` (en tu navegador) | `~/.config/ponki/academic/` |
| Telegram | Crea `telegram.token` (token de @BotFather) y `telegram.json` con `{"chat_id": N}`, ambos con `chmod 600` | `~/.config/ponki/` |
| Drive | `rclone config create usac drive scope=drive.readonly --config ~/.config/ponki/rclone.conf` y luego `chmod 600` | `~/.config/ponki/rclone.conf` |
| Aprobaciones por Telegram (opcional) | Copia el token admin a `admin.token` con `chmod 600` | `~/.config/ponki/admin.token` |
| Obsidian | `uv run ponki notes configure --vault RUTA_DE_TU_BOVEDA` | — |

## 5. Agente de IA

Instala OpenCode (<https://opencode.ai>) y luego:

```bash
uv run ponki agent login opencode          # sesión solo para PonkiOS
uv run ponki agent configure-opencode --model opencode-go/deepseek-v4.1-flash --host opencode.ai --variant low
uv run ponki agent status                  # debe decir que puede ejecutarse
```

El modelo y el host son los de la PC actual; cámbialos si usas otro proveedor (`opencode models`).

## 6. Servicios automáticos

```bash
infrastructure/scripts/install-user-units.sh          # instala; no activa nada
systemctl --user enable --now ponki-worker.service
systemctl --user enable --now ponki-academic-sync.timer
systemctl --user enable --now ponki-academic-alerts.timer
systemctl --user enable --now ponki-telegram-bot.service
loginctl enable-linger "$USER"                         # que sigan sin sesión abierta
```

| Servicio | Qué hace |
|---|---|
| `ponki-worker` | Ejecuta los trabajos de la cola |
| `ponki-academic-sync.timer` | Sincroniza UEDi cada 6 h y avisa cambios |
| `ponki-academic-alerts.timer` | Recordatorios y resumen diario, cada 30 min |
| `ponki-telegram-bot` | Responde tus mensajes de Telegram |
| `ponki-dashboard-bridge` *(opcional)* | Puente local de solo lectura en `127.0.0.1:8766` para `https://ponki-dashboard.pages.dev` |

> **Solo una PC** debe tener activos el bot y los timers de alertas y sincronización. Telegram no permite dos lectores del mismo bot a la vez, y las alertas llegarían dobles. En una segunda PC activa solo `ponki-worker`.

## 7. Clases en vivo (opcional)

1. En Brave o Chrome abre `brave://extensions` (o `chrome://extensions`), activa el modo de desarrollador y pulsa **Cargar descomprimida**. Elige la carpeta `apps/meet-captions`.
2. Ejecuta `uv run ponki classes token` y pega el token en las opciones de la extensión.
3. En cada clase ejecuta `uv run ponki classes live --title "CURSO"` y activa CC en Meet (ADR-0019).

## 8. Moodle AI Benchmark Engine (laboratorio autorizado, ADR-0027)

Solo para instancias Moodle de laboratorio autorizadas con cuentas dedicadas de prueba. Las contraseñas, cookies y claves de proveedores permanecen localmente en `~/.config/ponki/benchmarks/` (`0600`) y nunca se envían a FastAPI ni por Telegram.

1. (Opcional para navegador Playwright) Instala el extra de navegador y Chromium:

```bash
uv sync --all-packages --extra browser
uv run playwright install chromium
```

2. Registra la conexión Moodle autorizada (`credentials`, `persistent_session` para SSO/2FA o `api_token` de servicios web) y verifica su estado:

```bash
uv run ponki benchmark connections add \
  --slug moodle-lab \
  --label "Moodle Lab Local" \
  --account-label "cuenta-lab-1" \
  --url https://moodle-lab.example.edu \
  --auth-mode credentials \
  --username bench_student \
  --prompt-password \
  --default \
  --sync-api

uv run ponki benchmark connections verify moodle-lab --sync-api
uv run ponki benchmark connections login moodle-lab          # para SSO / 2FA (persistent_session o api_token)
uv run ponki benchmark connections quiz-password moodle-lab 42  # opcional: contraseña adicional local (0600)
uv run ponki benchmark doctor
```

3. Configura el proveedor de IA (variable `PONKI_OPENAI_API_KEY`, Ollama local en `http://127.0.0.1:11434`, u OpenCode/Codex del paso 5) y habilita el worker:

```bash
uv run ponki worker register --name mi-pc --benchmarks --force
uv run ponki benchmark defaults set --mode mcp --provider openai --model gpt-4o-mini --sync-api
uv run ponki benchmark create --url "https://moodle-lab.example.edu/mod/quiz/view.php?id=42"
uv run ponki benchmark status
uv run ponki benchmark sync-grades <RUN_ID>      # sincronización diferida sin re-ejecutar ni gastar tokens
uv run ponki benchmark export <RUN_ID> --format zip --output evidencia.zip
```

También puedes pegar directamente un enlace Moodle (solo o con instrucciones de modelo/modo/timeout) en el bot de Telegram existente (`/bench` o mensaje normal) y en la ventana `b:benchmarks` del dashboard web (incluyendo calificación manual, importación de claves JSON y predeterminados por usuario). Si el dominio del enlace no está registrado, PonkiOS pedirá configurar primero la conexión autorizada.

## Actualizar

```bash
systemctl --user stop ponki-telegram-bot ponki-worker
git pull --ff-only && uv sync
systemctl --user start ponki-worker ponki-telegram-bot
```

Antes de actualizar, comprueba que no haya una sincronización en curso: `systemctl --user is-active ponki-academic-sync.service` tiene que decir `inactive`.

## Copia de seguridad y diagnóstico

Lo único que no se puede volver a crear es lo que está en `~/.local/share/ponki/`: transcripciones, notas, fechas anunciadas y el estado de alertas. Guárdalo cifrado; contiene material académico privado. `~/.config/ponki/` contiene secretos: no lo subas a ningún sitio. Es mejor volver a crear los accesos que copiarlos.

```bash
uv run ponki doctor                                   # comprueba permisos 0600, API, UEDi y herramientas
uv run ponki backup create -o ponki-data.tar.gz       # empaqueta ~/.local/share/ponki con SHA-256 (0600)
uv run ponki backup verify ponki-data.tar.gz          # verifica integridad antes de cifrar
```

Runbook completo de monitoreo, cifrado, restauración y rotación de credenciales: [OPERATIONS.md](OPERATIONS.md).
