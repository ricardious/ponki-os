# Instalar PonkiOS en una PC

[Inicio](../README.md) · [Actualizar una PC](#actualizar) · [Diagnóstico y recuperación](OPERATIONS.md)

Esta guía conecta tu PC a una API de PonkiOS ya instalada. Necesitas Git y, al registrar la máquina, un token de administrador de esa instancia. Para ejecutar tu propia API en local, consulta [Desarrollo](DEVELOPMENT.md).

## Instalación guiada

El instalador admite Linux y macOS. Los ejemplos manuales usan Fedora. Los servicios automáticos de esta guía requieren `systemd --user` y el aislamiento de agentes con `bwrap` y `pasta` requiere Linux.

```bash
git clone https://github.com/ricardious/ponki-os.git ~/ponki-os
cd ~/ponki-os
./install.sh --check
```

Revisa el resultado y elige **una** de estas opciones.

| Si quieres conectar… | Ejecuta |
|---|---|
| La instancia del proyecto | `./install.sh` |
| Otra instancia | `./install.sh --api-url https://tu-api.vercel.app` con la URL de tu API |

El asistente detecta el gestor de paquetes, instala dependencias y te guía para registrar la PC y conectar UEDi, Telegram y Obsidian. En equipos con systemd también ofrece activar los servicios.

Al terminar, ejecuta `uv run ponki status` para comprobar la conexión y `uv run ponki doctor` para revisar permisos y herramientas. Si algo falla, consulta [recuperación ante fallos](OPERATIONS.md#3-recuperación-ante-fallos).

### Obsidian y Ponki Atlas

En el asistente, acepta configurar Obsidian y elige **Ponki Atlas**. Si prefieres usar tu propia bóveda, rechaza Atlas e indica la ruta existente. Si ya instalaste PonkiOS, puedes preparar solo Atlas desde la raíz de PonkiOS con Git y uv.

```bash
./install.sh --atlas
```

1. El instalador clona [Ponki Atlas](https://github.com/ricardious/ponki-atlas) en `~/ponki-atlas`. Incluye el tema, el plugin compilado, las carpetas PARA, las Bases y las plantillas. Si faltan los archivos locales de plugins principales y distribución, los inicializa con Bases, Notas diarias, Plantillas y las tres pestañas.
2. Abre esa carpeta como bóveda en Obsidian 1.10 o posterior. Instala la aplicación por separado si aún no la tienes. Revisa y autoriza Ponki Atlas si confías en el código. Deberías ver **Navegación**, **Inicio** y **Focus y diario**. Puedes recuperarlos con **Ctrl+P → Ponki Atlas: Mostrar los tres paneles**.
3. Si el worker no tenía una ruta de notas, queda conectado a Atlas. Si ya usaba otra, se conserva. Para cambiarla explícitamente usa `uv run ponki notes configure --vault "$HOME/ponki-atlas"`. Los apuntes previos permanecen en su ubicación original.

Puedes repetir `--atlas` con Obsidian cerrado. El instalador reconoce el clon por su origen HTTPS y conserva tus preferencias y pestañas. Si otra carpeta ocupa esa ruta, se detiene. Tanto `--atlas` como `--update` dejan intacta la versión de un clon existente. Para actualizar la bóveda consulta el [README de Atlas](https://github.com/ricardious/ponki-atlas#actualizar-y-proteger-tus-datos).

## Instalación manual

Si ya usaste el asistente, puedes saltar a las opciones de [clases en vivo](#7-clases-en-vivo-opcional) o consultar los pasos individuales para completar un acceso pendiente.

### 1. Programas

```bash
sudo dnf install git ffmpeg rclone poppler-utils bubblewrap passt graphviz tesseract tesseract-langpack-spa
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

### 2. Código

```bash
git clone https://github.com/ricardious/ponki-os.git ~/ponki-os
cd ~/ponki-os
uv sync --locked --all-packages
uv run ponki status
```

`ponki status` debe decir que la API responde.

### 3. Registrar la PC como worker

Hace falta el token de administrador una sola vez:

```bash
export PONKI_API_URL=https://ponki-api.vercel.app
uv run ponki worker register --name otra-pc   # pide el token admin (pka_…)
```

El registro guarda la URL junto a las credenciales. En una terminal nueva, incluso después de reiniciar la PC, ejecuta `uv run ponki status`. La línea `API reachable at` indica qué instancia respondió. No necesitas exportar la URL en cada sesión.

La CLI usa primero `--api-url`, luego `PONKI_API_URL` y después la URL registrada. Sin registro ni configuración explícita, la CLI conserva `http://127.0.0.1:8000` para desarrollo. Si habías exportado una URL temporal, usa `unset PONKI_API_URL` para volver a la registrada. El worker solo usa su token con la API que lo emitió.

El token del worker queda en `~/.config/ponki/worker.json` (0600). Cada PC tiene su propio worker; no copies ese archivo de otra PC.

### 4. Accesos

Cada acceso se crea de nuevo en la PC. Ninguno pide tu contraseña a PonkiOS.

| Acceso | Cómo | Dónde queda |
|---|---|---|
| UEDi | `uv run ponki academic login` (en tu navegador) | `~/.config/ponki/academic/` |
| Telegram | Crea `telegram.token` (token de @BotFather) y `telegram.json` con `{"chat_id": N}`, ambos con `chmod 600` | `~/.config/ponki/` |
| Drive | `rclone config create usac drive scope=drive.readonly --config ~/.config/ponki/rclone.conf` y luego `chmod 600` | `~/.config/ponki/rclone.conf` |
| Cuestionarios y aprobaciones por Telegram (opcional) | `./install.sh --telegram-admin` después de configurar el bot | `~/.config/ponki/admin.token` |
| Obsidian | `uv run ponki notes configure --vault RUTA_DE_TU_BOVEDA` | — |

### 5. Agente de IA

#### Antigravity con tu cuenta de Google

El asistente de Linux ofrece configurar Antigravity antes de registrar el worker. Si ya instalaste PonkiOS, actualiza primero el código y ejecuta `./install.sh --agy`. Si falta `agy`, el asistente pide permiso para ejecutar el [instalador oficial de Google](https://antigravity.google/docs/getting-started/). El inicio de sesión se hace en la PC de destino.

Si ya tienes la CLI y prefieres hacerlo manualmente, ejecuta lo siguiente desde la raíz del proyecto.

```bash
uv run ponki agent login antigravity
uv run ponki agent status
```

Abre el enlace de Google y pega el código únicamente en la terminal que lo solicitó. PonkiOS usa un directorio exclusivo en `~/.config/ponki/agents/antigravity/` y mantiene el llavero de escritorio fuera del proceso. Si no se guarda una sesión privada o falla el aislamiento, el worker no ofrece el agente.

**Si v1.1.0 mostró `Signed in` y después `login did not finish`**, actualiza a v1.1.1 o posterior. El aviso del llavero puede aparecer porque el perfil está aislado. Prueba primero a seleccionar la sesión que Google ya guardó.

```bash
uv run ponki agent primary antigravity
uv run ponki agent status
```

Si ves `antigravity: ready`, conserva la sesión. Si falta o caducó, vuelve a ejecutar `./install.sh --agy`. No renombres los archivos de sesión ni compartas códigos de autorización.

El estado `ready` indica que PonkiOS detectó la sesión local. Para comprobar la conexión con el modelo, envía «Responde solo OK» al bot. Esta prueba consume cuota de tu cuenta. Si falla, revisa el registro en la PC que ejecuta el bot.

```bash
journalctl --user -u ponki-telegram-bot.service --since "5 min ago" --no-pager -o cat | grep -A 2 -E 'proxy\.|agent failed|isolation'
```

Desde v1.1.3, el proxy de Antigravity permite conexiones por el puerto 443 a `aicode.googleapis.com` y `www.googleapis.com`. Si ves `proxy.denied` para esos destinos, actualiza con `./install.sh --update` y repite la prueba. Un aviso aislado para `play.googleapis.com` puede aparecer porque ese destino sigue bloqueado. Si necesitas ayuda, comparte solo los dominios y el tipo de error.

Tras el inicio de sesión correcto, Antigravity queda como principal para el bot, notas, fechas y clases en vivo. El bot sigue al agente principal salvo que elijas otro en el menú del chat. Reinicia las clases en vivo para aplicar cambios del agente principal. Si la sesión caduca, vuelve a iniciar sesión. No se reenvían datos a otro proveedor automáticamente. Las entregas preautorizadas y los cuestionarios conservan su propia configuración.

```bash
uv run ponki agent antigravity models
uv run ponki agent antigravity select --model ID_DEL_MODELO
uv run ponki agent antigravity usage
```

Sustituye `ID_DEL_MODELO` por un identificador de la lista. Sin selección explícita, se usa el modelo predeterminado de Antigravity. Para cambiar de agente, usa `uv run ponki agent primary opencode` o `uv run ponki agent primary antigravity`.

**Trabajos remotos.** Antes de encolarlos, aplica la [migración 0006](DATABASE.md), actualiza la API y registra un worker con la capacidad `agent_antigravity`. Los registros existentes conservan sus capacidades. En el panel, consulta **Integraciones** para verificar la conexión local y **Agentes** para elegir Antigravity. No incluyas material académico privado en trabajos enviados a la nube.

#### OpenCode con DeepSeek

Usa el binario nativo de [OpenCode 2.x](https://opencode.ai/docs/) en el `PATH` del worker. La integración se comprobó con 2.4.6. PonkiOS reutiliza la clave de OpenCode Go guardada en su propia sesión. Solo necesitas iniciar sesión si el diagnóstico indica que falta el proveedor.

```bash
opencode --version
uv run ponki agent configure-opencode --model opencode-go/deepseek-v4.1-flash --host opencode.ai --variant max
uv run ponki agent status
# Solo si falta la sesión
uv run ponki agent login opencode
```

El agente ejecuta `opencode run --standalone` con `opencode-go/deepseek-v4.1-flash#max`. El esfuerzo máximo puede consumir más cuota y aumentar la latencia. Para usarlo en el bot y las notas, elige `uv run ponki agent primary opencode`.

Cada ejecución importa únicamente la integración elegida a un perfil temporal. Los [permisos de OpenCode](https://opencode.ai/docs/permissions/) deniegan todo por defecto y permiten consultar archivos dentro del espacio de trabajo. Solo se permite editar cuando el trabajo lo solicita. Los cuestionarios locales ejecutan la CLI por turno y reutilizan un perfil temporal independiente. En modo acumulativo se conserva la sesión mediante `--session`. El arranque por turno puede añadir latencia.

#### Elegir la IA del chat

En el chat privado, envía `/provider` y toca el proveedor que recibirá tus preguntas y el contexto académico. Después elige el modelo y el esfuerzo. También puedes abrir el mismo menú en la PC con `uv run ponki agent menu`. Los cambios se aplican en la siguiente pregunta, incluso si el bot ya está abierto.

| Comando | Qué puedes hacer |
|---|---|
| `/provider` | Elegir Antigravity, Codex o un proveedor de OpenCode configurado en esta PC. `/provider default` vuelve a seguir al agente principal. |
| `/model` | Consultar el catálogo de la sesión de PonkiOS mediante `agy models`, [Codex model/list](https://developers.openai.com/codex/app-server/) u [OpenCode models](https://opencode.ai/docs/cli/). Usa los botones de página o escribe `/model ID`. |
| `/effort` | Cambiar el esfuerzo, por ejemplo con `/effort high`. Usa `/effort default` para recuperar el valor del perfil. |
| `/usage` | Consultar las preguntas del día, el límite del bot y los tokens que hayan reportado los agentes. Antigravity también muestra porcentajes si su CLI los devuelve en un formato reconocible. En los demás casos consulta la cuota en la cuenta del proveedor. |

La cuenta aislada puede ofrecer modelos distintos de la aplicación personal. Antigravity y Codex muestran el nombre de la CLI cuando está disponible y guardan su identificador. OpenCode consulta solo la integración configurada, mantiene los perfiles guardados y reutiliza los hosts del perfil elegido. Si falla la consulta, puedes usar los perfiles guardados o escribir un identificador en Codex y Antigravity.

Los botones caducan al abrir otro menú o después de cinco minutos. El menú no genera respuestas de IA. La disponibilidad de un modelo y sus niveles de esfuerzo dependen de tu cuenta. Si el modelo falla, vuelve a `/model default` en Codex o Antigravity, o elige otro perfil en OpenCode. Cambiar de modelo restablece el esfuerzo.

Cada vez que ejecutas `configure-opencode`, PonkiOS guarda el modelo y sus dominios permitidos en la PC. Repite ese paso para añadir opciones al menú. La última configuración también queda activa para los demás usos de OpenCode. Inicia sesión en cada proveedor desde la terminal. Nunca envíes claves por Telegram.

La selección del chat se guarda en `~/.config/ponki/agents/chat.json` con permisos privados. Al cambiar de proveedor, el bot empieza sin el historial anterior. Las notas, las clases y las automatizaciones conservan su configuración.

### 6. Servicios automáticos y PC de escritorio Fedora 24/7

```bash
infrastructure/scripts/install-user-units.sh          # instala; no activa nada
systemctl --user enable --now ponki-worker.service
systemctl --user enable --now ponki-telegram-bot.service
systemctl --user enable --now ponki-dashboard-bridge.service
systemctl --user enable --now ponki-academic-sync.timer
systemctl --user enable --now ponki-academic-alerts.timer
systemctl --user enable --now ponki-classes-watch.timer   # si configuraste Drive
loginctl enable-linger "$USER"                         # que sigan sin sesión gráfica abierta
```

| Servicio | Qué hace |
|---|---|
| `ponki-worker` | Ejecuta los trabajos de la cola y el motor de cuestionarios |
| `ponki-telegram-bot` | Responde tus mensajes y comandos de Telegram |
| `ponki-dashboard-bridge` | Puente local en `127.0.0.1:8766` para cursos, tareas, notas y `p:practica` en `https://ponki-dashboard.pages.dev` |
| `ponki-academic-sync.timer` | Sincroniza UEDi cada 6 h y avisa cambios |
| `ponki-academic-alerts.timer` | Recordatorios 24 h/3 h, resumen diario, plan semanal y aviso nocturno de prácticas (20:00), cada 30 min |
| `ponki-classes-watch.timer` | Busca clases nuevas en Drive cada hora y avisa con botones, sin IA ([ADR-0033](decisions/0033-automatic-class-recordings.md)) |
| `ponki-academic-autosubmit.timer` *(opcional)* | Borradores y respaldo de tareas cada 5 min. Activa también el temporizador de cuestionarios (ADR-0028; inactivo mientras `enabled: false`) |

Para dejar una **PC de escritorio con Fedora** encendida mientras trabajas:

1. **Sin suspensión automática:** en *Configuración → Energía*, desactiva la suspensión automática y deja que solo se apague la pantalla a los 5 min.
2. **Bajo consumo:** `powerprofilesctl set power-saver`.
3. **Recuperación tras corte de luz:** en la BIOS/UEFI activa `Restore on AC Power Loss → Power On`; al volver la luz, `enable-linger` levanta los servicios solo.
4. **Acceso remoto sin abrir puertos (opcional):** usa **Tailscale** si quieres acceder por SSH o al puente local desde otra red.

> **Solo una PC** debe tener activos el bot y los timers de alertas, sincronización y autosubmit. Telegram no permite dos lectores del mismo bot a la vez, y las alertas llegarían dobles. En una segunda PC activa solo `ponki-worker`.

## 7. Clases en vivo (opcional)

1. Pon Brave o Chrome como navegador predeterminado, con tu cuenta de la universidad abierta. Playwright, que se usa en los cuestionarios, abre otro navegador aparte y no necesita la extensión.
2. Ejecuta `./install.sh --meet`. Clona [Ponki Meet](https://github.com/ricardious/ponki-meet) en `~/ponki-meet` y abre una página que te guía para cargarla, conectarla sin copiar el token y probarla con una reunión tuya. Para abrirla otra vez: `uv run ponki classes setup`.
3. En cada clase ejecuta `uv run ponki classes live --title "CURSO"` y activa CC en Meet (ADR-0019).

**Que la PC entre sola ([ADR-0034](decisions/0034-automatic-notes-and-class-attendance.md)).** Si tenías la extensión anterior, de `apps/meet-captions`, quítala y conecta la nueva. Pide un permiso para bloquear el micrófono y la cámara. Después conecta tu calendario y activa el temporizador. En Google Calendar abre **Configuración**, elige el calendario de tus clases y copia **Dirección secreta en formato iCal**. Es una contraseña: pégala solo en la terminal de la PC, que no la muestra.

```bash
uv run ponki classes calendar            # añade --account 1 si usas varias cuentas en el navegador
systemctl --user enable --now ponki-classes-attend.timer
```

El comando muestra las clases reconocidas y los eventos ignorados. Si ignora una clase tuya, compara su nombre y sección con la lista de cursos activos que aparece debajo. Comprueba la lista antes de activar el temporizador. `--set` cambia la dirección y `--forget` la borra; si se filtra, restablécela en Google Calendar. Para una clase que no esté en el calendario, envía al bot `/horario 123 lun mie 07:10-08:50 https://meet.google.com/abc-defg-hij`.

El bot te avisa antes, por si no quieres entrar ese día. Entra con micrófono y cámara bloqueados por el navegador durante toda la clase, activa los subtítulos, te reenvía los enlaces y avisos que escriban en el chat, y sale al terminar. Apareces como conectado, pero no responde asistencia ni preguntas. La PC debe tener la sesión abierta y el navegador con tu cuenta de la universidad. Pruébalo primero con una reunión tuya: `uv run ponki classes attend --test ENLACE` entra 5 minutos y muestra todo en la terminal, sin IA ni Telegram.

### Menú y cursos en Telegram

Escribe `/menu` en el chat privado. Los botones abren tareas, plan semanal, clases, borradores, procesos, cursos, resumen y ayuda sin gastar cuota de IA.

1. Abre **Cursos** y toca **Archivar** junto al curso que quieres ocultar. También puedes usar `/archivar ID` con el número de `/cursos`.
2. Para deshacerlo, toca **Restaurar** en la respuesta o abre **Archivados**. Por texto usa `/archivados` y `/restaurar ID`.

Cada sincronización archiva los cursos cuya fecha de fin en UEDi ya pasó. Si falta esa fecha, puedes archivarlos a mano. La elección manual se guarda en la PC y prevalece sobre la fecha. Tras actualizar, ejecuta `.venv/bin/ponki academic sync` para leer las fechas. Al restaurar un curso antiguo, la siguiente sincronización vuelve a consultar su contenido. `sync --all` actualiza también los archivados sin cambiar su visibilidad.

El archivo afecta a las consultas académicas, las alertas de curso, el plan, el contexto académico de la IA y el panel local. Se conservan los materiales, las notas y el historial de clases. Archivar manualmente limpia la conversación reciente que recuerda el bot y la tarea seleccionada. Los mensajes de Telegram se conservan.

**Archivar mantiene las entregas y los cuestionarios ya programados.** Revisa los borradores con `/borradores` si necesitas cancelar alguno.

### Consultar clases de Meet por Telegram

En el chat privado, envía `/clases` y copia el ID corto de la clase. El historial incluye las capturas en vivo ya terminadas y las transcripciones de Drive. Con `ponki-classes-watch.timer` activo, las clases nuevas de tus cursos llegan solas con botones para el resumen, los apuntes y las fechas. Se lee solo el texto, sin descargar el video. Las grabaciones sin transcripción de Google también se avisan.

| Mensaje | Resultado |
|---|---|
| `/clases` | Historial local de más reciente a más antigua. |
| `/clases hoy` | Clases de hoy según la hora de Guatemala. |
| `/clase ID` | Muestra el resumen final. Si falta, lo genera con IA y lo guarda para próximas consultas. |
| `/transcripcion ID` | Envía un archivo de texto con minutos e interlocutores al chat privado. |
| `/apuntes ID` | Genera borradores enlazados en Obsidian, en `Universidad/<curso>/`. Si el curso es ambiguo, elige uno con `/apuntes ID ID_CURSO`. |
| `/fechas ID` | Busca con IA las fechas anunciadas y las muestra con su cita. Se agregan a tus avisos solo si lo confirmas. |
| `/frases` | Frases con las que cada catedrático deja algo. Se aprenden al terminar cada clase y se usan en los avisos en vivo. `/frases quitar N` borra una. |
| `/apuntes auto si` o `no` | Genera los apuntes de cada clase nueva sin pedirlos. Viene activado y usa tu cuota. |
| `/estudiar ID` | Activa preguntas sobre la transcripción. Usa `/salir` para volver al chat normal. |

También puedes preguntar «¿Qué explicó el profesor en la última clase de Sistemas Operativos?». El bot toma la clase guardada más reciente que coincide con el nombre o la abreviatura. Durante el estudio mantiene el turno anterior en memoria. `/olvidar` borra ese contexto y el del chat general.

Listar, descargar y leer un resumen guardado no consume cuota. Para generar contenido, el bot envía la transcripción al proveedor seleccionado. Si procede de Drive, sigue la confirmación que muestra el bot. Una clase larga puede requerir varias llamadas para los apuntes. Consulta `/procesos` o usa `/detener ID_PROCESO`. Los subtítulos pueden contener errores y nombres mencionados en voz alta. Revisa las citas antes de usar los apuntes.

## 8. Moodle AI Quiz Engine (laboratorio autorizado, ADR-0027)

Solo para instancias Moodle de laboratorio autorizadas con cuentas dedicadas de prueba. Las contraseñas, cookies y claves de proveedores permanecen localmente en `~/.config/ponki/quizzes/` (`0600`) y nunca se envían a FastAPI ni por Telegram.

1. (Opcional para navegador Playwright) Instala el extra de navegador y Chromium:

```bash
uv sync --all-packages --extra browser
uv run playwright install chromium
```

2. **Elige cómo conectar Moodle.** Si ya iniciaste sesión con `ponki academic login` en la cuenta de laboratorio autorizada, vincúlala una sola vez en la PC del bot. El identificador predeterminado es `academic`. Para mostrar la conexión en Telegram usa `--sync-api`, que solicita el token admin de PonkiOS y sincroniza solo los metadatos. Omite esa opción en ambos comandos si solo la necesitas en la PC.

```bash
uv run ponki quiz connections link-academic --sync-api
uv run ponki quiz connections verify academic --sync-api
```

La verificación consulta la identidad en Moodle sin abrir un intento. Puedes comprobar el registro con `/quiz conexiones`. Para renovar el acceso basta con `ponki academic login` en el mismo sitio y cuenta. Si cierras sesión, el vínculo pierde acceso. Si el nombre ya está ocupado, usa `--slug otro-nombre` y verifica ese nombre. Las conexiones anteriores conservan su configuración.

El vínculo reutiliza el token de servicios web. El estado `connected` acredita acceso a la API de Moodle. Algunas páginas de cuestionario requieren cookies incluso si se consultan por HTTP. Para el motor de navegador, usa una conexión independiente con sesión web autorizada. El vínculo no activa el respaldo automático ni reintenta registros `rejected`.

**Conexión independiente.** Para otra cuenta, usa `credentials`, `persistent_session` para SSO/2FA o `api_token` de servicios web. Por ejemplo:

```bash
uv run ponki quiz connections add \
  --slug moodle-lab \
  --label "Moodle Lab Local" \
  --account-label "cuenta-lab-1" \
  --url https://moodle-lab.example.edu \
  --auth-mode credentials \
  --username lab_student \
  --prompt-password \
  --default \
  --sync-api

uv run ponki quiz connections verify moodle-lab --sync-api
uv run ponki quiz connections login moodle-lab          # para SSO / 2FA (persistent_session o api_token)
uv run ponki quiz connections quiz-password moodle-lab 42  # opcional: contraseña adicional local (0600)
uv run ponki quiz doctor
```

3. Configura el proveedor de IA (variable `PONKI_OPENAI_API_KEY`, Ollama local en `http://127.0.0.1:11434`, u OpenCode/Codex del paso 5) y habilita el worker:

```bash
uv run ponki worker register --name mi-pc --quizzes --force
uv run ponki quiz defaults set --mode mcp --provider openai --model gpt-4o-mini --sync-api
uv run ponki quiz create --url "https://moodle-lab.example.edu/mod/quiz/view.php?id=42"
uv run ponki quiz status
uv run ponki quiz sync-grades <RUN_ID>      # sincronización diferida sin re-ejecutar ni gastar tokens
uv run ponki quiz export <RUN_ID> --format zip --output evidencia.zip
```

**Activar el control desde Telegram.** Si el bot dice que los controles están desactivados, ejecuta `./install.sh --telegram-admin` en la PC del bot. La instalación guiada también lo ofrece. Usa el token admin de PonkiOS (`pka_…`) en el prompt oculto de la terminal. Si ya exportaste `PONKI_ADMIN_TOKEN`, se usará ese valor. El registro del worker por sí solo no guarda esta credencial. Nunca la envíes por chat.

Con `admin.token` también puedes entrar al dashboard sin copiar tokens: `/entrar` en Telegram desde cualquier equipo, o `uv run ponki dashboard open` en la PC, que además conecta el puente local. `/cerrarsesiones` cierra el dashboard en todos los equipos ([ADR-0029](decisions/0029-dashboard-login-codes.md)).

**Tareas que solo tú puedes hacer.** Si una consigna pide repositorio, capturas, video o un proyecto funcionando, el bot lo avisa al verla y lo recuerda desde 3 días antes. `/alertas` muestra la lista, `/alertar ID` añade una y `/silenciar ID` deja solo los avisos normales. `/partes ID` es la lista de lo que lleva la entrega: marca lo que ya tienes con los botones, o añade algo con `/partes ID descripción`. Los avisos nombran solo lo que falta. Las consignas en foto o PDF escaneado se leen con OCR si `tesseract` está instalado.

**Estudiar para exámenes ([ADR-0031](decisions/0031-exam-study.md), sin IA).** `/repaso` te da las preguntas que tocan hoy, `/simulacro [curso] [N]` un examen de prueba y `/dominio` tu avance por tema. Las preguntas salen de tus notas «Preguntas», de los cuestionarios calificados y de tus borradores.

El comando crea `admin.token` con permisos `0600` sin reemplazar archivos existentes. Esto también habilita las aprobaciones de resultados de agentes (ADR-0016). Cuando terminen los procesos del bot, acepta el reinicio o ejecuta `systemctl --user restart ponki-telegram-bot.service`. Si lo ejecutas a mano, vuelve a iniciar `ponki bot serve`.

- `./install.sh --check` comprueba formato y permisos locales. La API valida la credencial al usarla.
- En el chat privado, usa `/quiz estado` y `/quiz conexiones` para consultar ejecuciones y conexiones registradas sin gastar intentos. Si falta una conexión, sigue el paso 2. Comprueba también el worker y el proveedor del paso 3.
- **Un enlace puede iniciar o retomar un intento y enviar respuestas.** Para practicar con cuestionarios guardados usa `/practicar`.

También puedes pegar directamente un enlace Moodle (solo o con instrucciones de modelo/modo/timeout) en el bot de Telegram existente (`/quiz` o mensaje normal) y en la ventana `q:quizzes` del dashboard web (incluyendo calificación manual, importación de claves JSON y predeterminados por usuario). Si el dominio del enlace no está registrado, PonkiOS pedirá configurar primero la conexión autorizada.

4. **Prácticas nocturnas (autoevaluación personal sin respuestas visibles):** cada cuestionario guardado localmente aparece automáticamente en la ventana `p:practica` del dashboard web (vía puente local `127.0.0.1`) y en Telegram (`/practicar`) con las respuestas ocultas hasta que entregues tu intento; además `ponki academic alerts` te recuerda cada noche a las 20:00 (configurable con `ponki quiz practice reminder-hour <HORA>`) mientras tengas prácticas pendientes, sin bloquear ninguna otra función:

```bash
uv run ponki quiz practice list                               # pendientes, completadas y tu mejor nota
uv run ponki quiz practice export <RUN_ID> -o practica.html   # hoja HTML offline con imágenes embebidas
uv run ponki quiz practice reminder-hour 20                   # hora local del recordatorio nocturno
```

## Preparar una tarea desde Telegram

En el chat privado, prueba «Revisa qué archivos necesita la tarea de sistemas operativos». PonkiOS busca el nombre en la última sincronización, pide el ID si hay varias coincidencias y consulta en vivo el enunciado, los adjuntos y los formatos admitidos en UEDi. Si falta la tarea, ejecuta `uv run ponki academic sync` en la PC.

| Mensaje de ejemplo | Comando equivalente | Resultado |
|---|---|---|
| Revisa qué archivos necesita la tarea de álgebra | `/requisitos álgebra` | Consulta la tarea sin llamar al modelo. |
| Haz la tarea de álgebra | `/hacer álgebra` | Genera un borrador y manda el archivo o el texto a Telegram. |
| Corrige el segundo apartado | `/corregir CÓDIGO cambios` | Crea otra versión a partir del contenido anterior. |
| Muéstrame cómo quedó | `/ver CÓDIGO` | Reenvía el entregable vigente sin generar otro. |

Tras consultar los requisitos también puedes escribir «Genera el documento y mándamelo». Telegram confirma cuando recibe la solicitud y avisa cuando el agente empieza a generar. Espera el archivo o el aviso de error antes de repetir el comando. Usa `/olvidar` para borrar el contexto de la tarea. `/borradores` muestra los códigos y `/repasar CÓDIGO` muestra la guía de aprendizaje por separado.

### Tareas con instrucciones de clase o archivos propios

Si UEDi solo muestra el título, PonkiOS pausa la preparación. Puedes tocar **Añadir instrucciones** o **Adjuntar archivo** y responder al mensaje del bot. **Ignorar** deja la tarea sin enviar. Para hacerlo por comandos, sustituye `123` por el ID de la tarea.

1. Escribe `/consigna 123 Explica qué hace cada método del archivo adjunto y da un ejemplo de uso.`
2. Envía el documento por Telegram con `/adjuntar 123` como pie del archivo. Repite para cada documento.
3. Comprueba la consigna y los nombres de los archivos con `/materiales 123`. Otra consigna sustituye a la anterior y un archivo del mismo nombre reemplaza al previo.
4. Envía `/hacer 123`. Si ya hay un borrador manual usa `/corregir CÓDIGO Usa los materiales nuevos`.

Se aceptan PDF con texto, TXT, Markdown, CSV, JSON y archivos de código como Java, Python, SQL y JavaScript. Envía los documentos como archivos. Las fotos, los PDF escaneados y los ZIP requieren pasar el contenido a texto. El límite por tarea es de cinco archivos, 4 MiB por archivo y 18 000 caracteres extraídos en total. La consigna admite 3 000 caracteres.

Los mensajes y documentos pasan por Telegram. La PC guarda el texto extraído en archivos privados por tarea. Al solicitar la generación o revisión, el proveedor de IA recibe el texto. Evita incluir contraseñas, tokens y datos personales. Los archivos aportados no se adjuntan a la entrega de UEDi. El respaldo automático se detiene si hay materiales privados pendientes. Usa `/limpiar_materiales 123` para borrar los insumos locales. Esto no borra mensajes ni borradores y tendrás que volver a validar el contenido si cambiaste los materiales.

**Control antes de enviar.** Una tarea nueva con información suficiente consume normalmente dos consultas, una para redactar y otra para contrastar el contenido con la consigna. El límite de tiempo se aplica a cada consulta. Si la revisión falla, es ambigua o detecta un caso inventado, el borrador no queda listo para enviar. El agente evalúa texto y puede equivocarse. Revisa también el PDF, los diagramas, las fuentes y los cálculos. Una corrección de diseño puede reutilizar la revisión si el contenido y la consigna siguen iguales.

**Recuperar un borrador cancelado.** Busca su código en `/borradores` y usa `/reactivar CÓDIGO`. Obtendrás un código nuevo. Comprueba el resultado con `/ver NUEVO_CÓDIGO` y decide si quieres usar `/entregar NUEVO_CÓDIGO`. Reactivar mantiene desactivado el envío automático. Las tareas grupales siguen siendo privadas.

**Al actualizar a v1.6.0**, los respaldos antiguos sin revisión quedan bloqueados para entrega automática. Usa `/reactivar CÓDIGO` para revisarlos con el agente cuando conserven su fuente. Si falta, genera otro borrador con `/hacer ID` tras comprobar si ya hay trabajo guardado en UEDi.

### Consultar y detener procesos en Telegram

Cuando envías `/hacer`, `/corregir` o `/revisar`, el bot te da un ID de proceso y un botón **Detener**. Puedes seguir usando comandos mientras trabaja. Las preguntas normales de IA también aparecen en `/estado`. Solo el propietario puede usar los controles en su chat privado.

| Comando | Qué hace |
| --- | --- |
| `/procesos` o `/estado` | Muestra la actividad actual, la fase, el tiempo transcurrido y cuántas solicitudes esperan. |
| `/estado ID` | Busca una solicitud activa o en espera. |
| `/cola` | Lista las solicitudes pendientes en orden de llegada y sus IDs. |
| `/detener ID` | Interrumpe el proceso activo o retira una solicitud de la cola. Admite también `#ID`. |

Por ejemplo, si recibes `#ab12cd34`, usa `/estado ab12cd34` y, si hace falta, `/detener ab12cd34`. Durante la generación se muestran el proveedor y el tiempo de IA frente al límite configurado, en minutos y segundos. El límite corresponde al agente. La comprobación de UEDi y el envío a Telegram pueden añadir tiempo.

**El ID del proceso y el código del borrador sirven para acciones distintas.** Si detienes una corrección antes de guardar, sigue vigente el borrador anterior. Una vez guardado, el bot termina de enviar el resultado. Usa `/borradores` para consultar su código. `/cancelar CÓDIGO` cancela un borrador listo o su entrega automática.

El bot atiende una ejecución de IA por vez y admite hasta cinco solicitudes en espera. Usa la configuración vigente al iniciar cada solicitud. Retirar una solicitud en espera no consume cuota. Interrumpir una ejecución iniciada no recupera el consumo previo.

La cola vive en memoria en la PC del bot. Al reiniciar, los procesos pendientes se pierden y no se vuelven a ejecutar. Consulta `/borradores` antes de repetir una petición. Estos controles no administran los trabajos de la API, los cuestionarios ni los temporizadores de respaldo.

### Borradores para tareas grupales

Si UEDi marca la actividad como grupal, `/requisitos ID` lo indica y puedes pedir `/hacer ID` en el chat privado. PonkiOS prepara el borrador localmente y te lo envía por Telegram con un nombre de archivo neutro. No necesitas cambiar tu perfil.

El PDF omite tu nombre y carné, incluso con portada y después de usar `/corregir CÓDIGO --datos`. Conserva los campos configurados de universidad, facultad, escuela, carrera, docente y sección. Se pide al agente que omita los datos de los estudiantes. Revisa el contenido antes de compartirlo, especialmente si el enunciado o los adjuntos incluyen nombres.

Puedes usar `/ver`, `/corregir`, `/revisar` y `/repasar` con el código del borrador. La entrega corresponde al equipo en UEDi. PonkiOS no guarda un borrador en Moodle ni permite `/entregar` o el respaldo automático para el grupo. Las demás restricciones de la actividad siguen vigentes.

### Redacción y revisión de borradores

El estilo controla cómo redacta la IA. La plantilla controla cómo se ve el PDF. Elige el estilo en el chat privado antes de pedir `/hacer` o una corrección de contenido.

| Comando | Efecto |
| --- | --- |
| `/estilo academico` | Opción inicial. Explica conceptos y sustenta las conclusiones. |
| `/estilo tecnico` | Da prioridad a precisión, unidades, condiciones y casos límite. |
| `/estilo personal` | Usa las muestras confirmadas, incluso al cambiar de proveedor o modelo. |
| `/estilo ver` | Muestra la configuración actual y la propuesta pendiente. |
| `/estilo voz primera`, `/estilo voz impersonal` o `/estilo voz auto` | Ajusta la voz del estilo personal o vuelve a la estimación automática. |
| `/estilo olvidar` | Borra el perfil de escritura y vuelve al estilo académico. Conserva los datos de portada, los borradores y los mensajes. |

#### Enseñarle tu estilo

1. Elige un fragmento tuyo de al menos 40 palabras, por ejemplo un párrafo que hayas corregido. Envía `/estilo aprender` seguido del texto en el mismo mensaje, hasta 2000 caracteres contando el comando. El mensaje pasa por Telegram. También puedes elegir un archivo en la PC como se indica abajo.
2. Lee la propuesta. Usa `/estilo confirmar` para incorporarla al perfil y activar el estilo personal, o `/estilo descartar` para mantener el perfil anterior.
3. Repite con otros fragmentos propios. Confirma cada uno antes de proponer el siguiente. Una nueva muestra válida sustituye la propuesta pendiente. Las conversaciones y correcciones no se incorporan automáticamente.

Para procesar una nota de Obsidian directamente en la PC del bot, indica la ruta de **un archivo**. Se admite Markdown, texto UTF-8 o PDF con texto extraíble, hasta 100 000 caracteres. El bot no recorre la bóveda. Confirma la propuesta en Telegram.

```bash
uv run ponki academic style-sample "$HOME/ponki-atlas/Mis notas/Ejemplo.md"
```

El análisis local estima la longitud media de oraciones y párrafos, el uso de primera persona y la frecuencia de algunos conectores en español. Son aproximaciones que pueden variar según las muestras. PonkiOS guarda solo estadísticas y preferencias en `writing_profile.json` con permisos `0600`. En modo personal el agente recibe una descripción breve. La muestra original no se copia al perfil ni se envía al modelo para entrenarlo.

#### Revisar sin modificar

El agente revisa los requisitos en una segunda consulta durante la preparación. Para pedir un informe adicional usa `/revisar CÓDIGO` con el código vigente de `/borradores`. Esta consulta adicional consume cuota y envía al proveedor el contenido guardado, el enunciado actual de UEDi y extractos de adjuntos compatibles. La revisión se refiere al contenido, no a la apariencia del PDF. Comprueba tú las fuentes, los cálculos y los requisitos que dependan de material no disponible.

La revisión mantiene el código y el borrador. Para aplicar un cambio concreto usa, por ejemplo, `/corregir CÓDIGO Explica cómo se calculó la media`. Esta acción genera otra versión. Ninguna de las dos acciones entrega la tarea.

Los borradores PDF nuevos piden al agente bloques JSON de párrafo, título, lista, pasos, cita, ecuación Unicode, tabla o código. PonkiOS valida su estructura y aplica la plantilla localmente. También admite respuestas y borradores anteriores en Markdown. Los respaldos nuevos usan la plantilla del curso o la global y añaden el perfil guardado al PDF individual antes de programarlo.

### Plantillas PDF e instrucciones

`/hacer ID -- instrucciones` pasa instrucciones al agente al crear el borrador. Añade `--plantilla laboratorio` antes de `--` para elegir el diseño de ese documento.

```text
/hacer 123 --plantilla laboratorio -- Incluye una portada y una tabla de resultados.
/plantilla 45 ejercicios
/corregir CÓDIGO --plantilla academico -- Resume las conclusiones.
```

`academico` es la opción predeterminada. `laboratorio` propone objetivos, procedimiento, resultados y conclusiones. `ejercicios` organiza problemas con desarrollo y respuesta. `/plantilla` muestra las opciones, y `/plantilla ID_CURSO default` restaura el diseño predeterminado del curso. Puedes ver los IDs de curso con `uv run ponki academic courses`.

#### Dos diseños sencillos

`/plantilla global minimalista` deja el título en negro y reúne tus datos en una línea si caben. `/plantilla global word` usa títulos azules y tablas con cuadrícula en un PDF de estilo Word. Ambos empiezan sin carátula. Puedes pedirla con `--portada`.

![Minimalista a la izquierda y Word a la derecha, con datos ficticios](simple-templates.png)

En un borrador nuevo, la plantilla indicada en `/hacer` tiene prioridad sobre la del curso y esta sobre la global. Usa `/plantilla ID_CURSO default` para volver a heredar la global y `/plantilla global default` para recuperar `academico`.

#### Guardar tus datos una sola vez

En el chat privado del bot, envía cada línea por separado con los valores que quieras incluir. Todos los campos son opcionales. Sustituye `45` por el ID del curso para guardar docente y sección.

```text
/perfil nombre Tu nombre
/perfil carne Tu carné
/perfil universidad Tu universidad
/perfil facultad Tu facultad
/perfil escuela Tu escuela
/perfil carrera Tu carrera
/perfil 45 docente Nombre del docente
/perfil 45 seccion A
```

- Consulta los datos generales con `/perfil` o los de una materia con `/perfil 45`.
- Para cambiar un valor, vuelve a enviar ese campo. Para quitarlo usa `/perfil carne -` o `/perfil 45 seccion -`.
- El bot añade los datos en la portada o bajo el título de cada PDF individual, tanto manual como automático. Los PDF grupales omiten el nombre y el carné. Para actualizar un PDF manual existente usa `/corregir CÓDIGO --datos`. Recibirás una versión nueva sin gastar cuota.
- El perfil se guarda en `pdf_profile.json` dentro del directorio de configuración de PonkiOS, con permisos `0600`. No se incluye en el mensaje que recibe el modelo. Evita escribir tus datos en las instrucciones de la IA. Los comandos y los archivos sí pasan por Telegram.
- `/perfil borrar` vacía el perfil local, incluidos los datos por curso. Los mensajes, PDF y entregas anteriores se conservan.

#### Cambiar el aspecto de un PDF que ya tienes

Busca el código vigente con `/borradores`. Elige **una** de estas opciones y sustituye `CÓDIGO` por el del borrador, no por el ID de la tarea.

| Comando de Telegram | Resultado |
| --- | --- |
| `/corregir CÓDIGO --plantilla universitaria` | Carátula centrada, tipografía clásica y títulos en vino. |
| `/corregir CÓDIGO --plantilla latex` | Artículo con título centrado, texto justificado y tablas en blanco y negro. |
| `/corregir CÓDIGO --plantilla informe` | Carátula alineada a la izquierda y tablas con encabezados azules. |
| `/corregir CÓDIGO --portada` | Añade una portada al diseño actual. |
| `/corregir CÓDIGO --sin-portada` | Quita la portada del diseño actual. |

![Universitaria, artículo e informe con el mismo ejemplo ficticio](pdf-templates.png)

Si solo cambias el diseño, PonkiOS reutiliza el texto y la guía de estudio **sin llamar a la IA**. Comprueba los requisitos en UEDi y devuelve el PDF por Telegram con un código nuevo. El código anterior deja de funcionar. No se entrega nada. Este cambio requiere un borrador manual con su fuente guardada en la PC. También puedes convertir un borrador manual anterior `.txt` o `.md` si la tarea admite PDF. Las correcciones de contenido mantienen la portada actual mientras no cambies de plantilla ni indiques otra opción.

Si el teclado cambia los guiones, `/corregir CÓDIGO —plantilla word` también funciona. Puedes combinar contenido y diseño con `/corregir CÓDIGO --plantilla latex -- Revisa el último párrafo`.

**Borradores con respaldo automático.** Si usas `/corregir CÓDIGO --datos` o `/corregir CÓDIGO --plantilla word` recibirás una copia privada con el diseño elegido y tu perfil actual. El archivo congelado, su código y la entrega programada permanecen intactos. En respaldos antiguos sin fuente se recupera el texto del PDF mediante `pdftotext`. Revisa los saltos de línea.

**Si el bot no responde.** Envía `/borradores` y copia el código vigente en `/ver CÓDIGO`. El bot anuncia la plantilla antes de enviar el archivo. En la PC que ejecuta el bot, comprueba si recibió el comando y respondió sin mostrar el contenido del borrador.

```bash
systemctl --user is-active ponki-telegram-bot.service
journalctl --user -u ponki-telegram-bot.service --since "10 min ago" -o cat --no-pager | grep -E 'draft[.]preview|draft attachment or notice failed'
```

Puedes combinar las opciones, por ejemplo `/hacer 123 --plantilla latex --portada`. Las carátulas usan el curso y el título de la tarea. Las ocho plantillas de PDF manuales se generan localmente con Typst, instalado por `uv`. La opción `latex` reproduce el estilo visual de un artículo y trata las fórmulas como texto Unicode. No ejecuta código TeX.

#### Si el PDF muestra marcas de Markdown

Para regenerar un PDF manual anterior, busca su código en `/borradores` y envía `/corregir CÓDIGO --datos`. El bot usa el contenido guardado, la misma plantilla y el perfil actual. Devuelve el PDF con un código nuevo sin llamar a la IA. `/ver` solo reenvía el archivo guardado.

Las plantillas interpretan encabezados, negrita, cursiva, listas, citas, tablas y código. Las comillas invertidas que delimitan código desaparecen y se conserva la sangría dentro de los bloques. Los símbolos que pertenecen al código se mantienen. Los enlaces y las referencias a imágenes se muestran como texto, sin descargar archivos externos. Esto se aplica al PDF generado. Los archivos fuente y el texto en línea conservan su formato.

![El mismo borrador antes y después de interpretar Markdown](pdf-markdown.png)

Las correcciones conservan la plantilla del borrador salvo que elijas otra. Los márgenes, fuentes, encabezados, tablas y números de página dependen de la plantilla. El modelo prepara el contenido siguiendo los requisitos de la tarea. Las plantillas se aplican únicamente a los PDF.

**Privacidad y consumo.** Generar y corregir el contenido usan la cuota del agente de `/provider` y cuentan para el límite diario. El modelo recibe el enunciado, extractos de adjuntos compatibles y, al corregir, el contenido anterior. PonkiOS prepara un archivo PDF o de texto según el formato admitido, texto en línea o ambos. No genera archivos de Office ni ZIP. Si ya hay trabajo tuyo en Moodle, el bot lo respeta.

**Entrega manual.** No hace falta habilitar `autosubmit`. Un borrador creado por chat queda fuera del respaldo automático, incluso si tienes el temporizador activo. Si la tarea ya tiene un borrador automático pendiente, el bot lo muestra y conserva su programación. Para sustituirlo, revisa y cancela primero ese respaldo con `/cancelar CÓDIGO`.

Revisa los archivos y usa `/entregar CÓDIGO` solo cuando quieras enviarlos a UEDi. Cada corrección válida reemplaza el código de la versión anterior. Si Moodle exige una declaración, lee el texto y escribe `/entregar CÓDIGO acepto` únicamente si la aceptas. La guía de estudio nunca se entrega.

### Consultar e iniciar exámenes en Telegram

Abre **Exámenes** en `/menu` o envía `/examenes`. El bot consulta los cuestionarios sin cerrar de los cursos activos. Toca **Ver** o escribe `/iniciarquiz ID` con el número del módulo mostrado. Puedes consultar los requisitos aunque el respaldo esté desactivado.

- **Abrir en UEDi** lleva a la página del cuestionario.
- **Recordarme** o `/recordarquiz ID` guarda un aviso local para cinco minutos antes del inicio recomendado, como pronto al abrir. El aviso requiere que la PC y el bot estén activos. Si cambió el horario, vuelve a programarlo.
- **Confirmar inicio ahora** autoriza al agente a abrir un intento y enviar respuestas. Consume cuota. La confirmación dura dos minutos, se usa una sola vez y se invalida si cambia el horario. El bot vuelve a comprobar el estado en Moodle. No interviene si ya hay un intento.
- Para un respaldo programado, `/correrquiz CÓDIGO` sigue siendo una orden directa de ejecución. `/cancelarquiz CÓDIGO` retira el respaldo. Puedes consultar los códigos con `/quizzespendientes`.

Si aparece **Rechazo anterior** o **Fallo anterior**, toca **Revisar** en `/examenes` o usa `/correrquiz CÓDIGO` con el código anterior. `/iniciarquiz` admite el ID y el código. El bot consulta UEDi y muestra el impedimento actual, si lo hay. Corrige la causa y toca **Volver a comprobar**. Cuando ya no haya bloqueos, **Confirmar reintento** autoriza una nueva ejecución manual. El bot no vuelve a programar el respaldo. Si UEDi registra un intento o la PC no puede descartar que haya comenzado, revisa la actividad en UEDi.

#### IA de los exámenes locales

Por defecto, el inicio manual, el respaldo y `ponki quiz run` toman el agente, modelo y esfuerzo de Telegram al iniciar. La ficha muestra la selección y la confirmación vence si cambia. El agente recibe las preguntas de texto mediante su sesión aislada, sin el historial del chat. Los cambios posteriores se aplican al siguiente intento. Este modo no transmite imágenes y respeta la política de preguntas visuales (omitir por defecto). Los trabajos remotos de laboratorio de `/quiz` conservan su proveedor explícito.

- `uv run ponki quiz defaults set --follow-chat` activa el agente del chat. Si el agente falla, PonkiOS no cambia de proveedor automáticamente.
- `uv run ponki quiz defaults set --independent --provider openai --model gpt-4o-mini` selecciona la API independiente. Configura la clave en la PC mediante `PONKI_OPENAI_API_KEY` o `providers.json`. Para recuperar la configuración independiente guardada basta con `--independent`.
- `uv run ponki quiz defaults show` muestra `follow_chat` y los valores independientes guardados. Elegir un proveedor o modelo con `defaults set` activa el modo independiente salvo que se especifique `--follow-chat`. Los perfiles anteriores con proveedor o modelo personalizado siguen independientes. La pareja predeterminada `openai/gpt-4o-mini` pasa a seguir el chat.

El inicio recomendado reserva la duración publicada por Moodle más cinco minutos, con un mínimo de diez minutos por defecto (`--quiz-fallback`). Si faltan 65 minutos para el cierre de un examen de una hora, ya corresponde iniciar. Nunca se inicia antes de la apertura. Si no hay límite de duración se usa el margen mínimo. Sin hora de cierre, el menú permite consultar UEDi pero bloquea la ejecución.

El respaldo requiere autorización previa en la PC con `--auto-quiz`. El temporizador `ponki-academic-quizzes.timer` comprueba cada minuto, por separado de las tareas. La primera detección avisa y no abre intentos. Si ya se alcanzó la hora recomendada, el respaldo espera a la siguiente comprobación. La PC apagada, otros cuestionarios en curso o una apertura tardía pueden reducir el tiempo disponible.

Se reservan 15 segundos antes del cierre. Se respeta el límite de Moodle y cualquier tope de ejecución local guardado. Para exámenes con duración y sin tope local se permiten hasta cuatro horas. Si un perfil anterior guardó 600 000 ms, seguirá limitando a diez minutos. Comprueba el tope en la ficha del examen y cámbialo si corresponde, por ejemplo con `.venv/bin/ponki quiz defaults set --exam-timeout-ms 5400000` para 90 minutos.

## 9. Borrador automático y respaldo de entregas (opcional, ADR-0028)

Desactivado por defecto hasta que lo preautorices localmente en `~/.config/ponki/auto_submit.json` (`0600`). Cuando está activo:

- Si falta `≤ 60 min` para el cierre de una tarea sin entrega, o se asigna una tarea con plazo `≤ 120 min` y pasan `10 min` sin actividad tuya en Moodle, genera un borrador localmente con tu agente aislado y te lo envía por Telegram junto con una guía de aprendizaje (también guardada en `Propuestas/` de Obsidian si tienes bóveda configurada; **nunca** se sube a Moodle).
- Desde Telegram puedes usar `/borradores`, `/entregar <CÓDIGO>`, `/cancelar <CÓDIGO>` y `/repasar <CÓDIGO>`.
- Si no respondes y faltan `10 min` para el cierre (`T - 10 min`), verifica en vivo que no hayas subido nada tú en Moodle y entrega el borrador como respaldo (aceptando la declaración de autoría por defecto).

```bash
uv run ponki academic autosubmit enable --agent opencode                  # tareas con valores por defecto (0600)
uv run ponki academic autosubmit enable --agent opencode --auto-quiz      # también incluye respaldo de cuestionarios
uv run ponki academic autosubmit status                                   # revisa configuración, borradores y quizzes
uv run ponki academic autosubmit run --dry-run                            # prueba sin llamar IA ni escribir en Moodle
systemctl --user enable --now ponki-academic-autosubmit.timer             # activa el sondeo ligero cada 5 min
uv run ponki academic autosubmit disable                                  # apaga borradores y respaldos
```

## Actualizar los agentes en Linux

Ejecuta el mantenimiento en la PC de PonkiOS cuando no haya trabajos, sincronizaciones ni exámenes en curso o próximos a comenzar. Cierra también las sesiones de trabajo de las aplicaciones que compartan los ejecutables. En versiones anteriores a v1.7.2, ejecuta primero `./install.sh --update` para obtener el nuevo comando.

```bash
./install.sh --update-agents
```

El comando actualiza las CLI instaladas y muestra sus versiones antes y después. Para elegir solo una, añade `agy`, `codex` u `opencode`, por ejemplo `./install.sh --update-agents agy`. PonkiOS usa [agy update](https://antigravity.google/docs/cli/reference/), [codex update](https://developers.openai.com/codex/cli/reference/) u [opencode upgrade](https://opencode.ai/docs/cli/). Si Codex pertenece a la instalación global de npm activa, actualiza `@openai/codex@latest` mediante npm. Cuando el gestor de instalación exige otro procedimiento, usa ese gestor.

La operación pausa el bot, el worker y los temporizadores académicos de sincronización, tareas y exámenes que estén activos en systemd. Intenta restaurarlos al terminar, incluso si alguna CLI falla. Si detecta una sesión de agente ocupada o una comprobación académica en curso, espera a que termine y repite el comando. Ante un fallo parcial, revisa el mensaje y reintenta solo el agente afectado. El cambio de versión afecta al ejecutable compartido en la PC y no requiere volver a configurar las credenciales de PonkiOS.

Comprueba `uv run ponki agent status` y vuelve a abrir `/model` en Telegram. El catálogo depende de la sesión de PonkiOS y del proveedor. Actualizar una CLI no cambia el modelo seleccionado ni garantiza acceso a modelos nuevos. `./install.sh --update` sigue actualizando PonkiOS por separado.

## Actualizar

```bash
./install.sh --update
```

Si hay una sincronización o un cuestionario en curso, no hace nada y te pide esperar. Antes de cambiar algo guarda una copia en `~/.local/state/ponki/backups/` (conserva tres). Si la versión nueva falla, vuelve sola a la anterior y enciende los servicios ([ADR-0032](decisions/0032-safe-updates-and-failure-notices.md)). Si notas el problema más tarde:

```bash
./install.sh --rollback
```

**De v1 a v2, una sola vez.** Trae primero el instalador nuevo para tener ya la vuelta atrás. La v1 no entiende el progreso guardado por la v2: si vuelves y un comando dice que un archivo es ilegible, restaura la copia con `ponki backup restore`.

```bash
git fetch origin main && git checkout origin/main -- install.sh
./install.sh --update
systemctl --user enable --now ponki-classes-watch.timer   # nuevo en la v2, si usas Drive
```

Desde v1.5.1, `--update` detecta Playwright en el entorno de PonkiOS y conserva el soporte para cuestionarios con navegador. Si falta, la actualización normal omite Chromium. Para añadirlo o recuperarlo usa `./install.sh --update --with-browser`.

Si actualizas desde v1.5.0 o anterior y usas el navegador, añade `--with-browser` una última vez. Esa primera actualización todavía se ejecuta con el instalador anterior.

En una PC registrada, la actualización normal conserva la API del worker al regenerar las unidades de systemd. Para comprobarlo después de actualizar, ejecuta `uv run ponki status` en una terminal nueva.

Si prefieres actualizar manualmente en Linux, detén los servicios antes de cambiar el código. Si usas Playwright, añade `--extra browser` al comando `uv sync`.

```bash
systemctl --user stop ponki-telegram-bot ponki-worker ponki-dashboard-bridge
git pull --ff-only && uv sync --locked --all-packages
infrastructure/scripts/install-user-units.sh
systemctl --user start ponki-worker ponki-telegram-bot ponki-dashboard-bridge
```

Después de actualizar, ejecuta `uv run ponki doctor` y comprueba que los servicios que utilizas estén activos.

## Copia de seguridad y diagnóstico

Lo único que no se puede volver a crear es lo que está en `~/.local/share/ponki/`: transcripciones, notas, fechas anunciadas y el estado de alertas. Guárdalo cifrado; contiene material académico privado. `~/.config/ponki/` contiene secretos: no lo subas a ningún sitio. Es mejor volver a crear los accesos que copiarlos.

```bash
uv run ponki doctor                                   # comprueba permisos 0600, API, UEDi y herramientas
uv run ponki backup create -o ponki-data.tar.gz       # empaqueta ~/.local/share/ponki con SHA-256 (0600)
uv run ponki backup verify ponki-data.tar.gz          # verifica integridad antes de cifrar
```

Runbook completo de monitoreo, cifrado, restauración y rotación de credenciales: [OPERATIONS.md](OPERATIONS.md).
