# ADR-0027: Local Multimodal AI Quiz Engine with MCP and Deferred Evaluation

## Estado

**Proposed** (2026-12-06); ampliado por [ADR-0028](0028-auto-draft-and-deadline-fallback-submission.md) con respaldo programado opcional y práctica nocturna (`p:practica`). Implementado con pruebas unitarias, de integración (PostgreSQL 18 real, MCP STDIO/IPC, Telegram, Dashboard Vitest) y migraciones Alembic `0004` y `0005`; pendiente de validación contra una instancia Moodle real del propietario antes de desplegar.

## Contexto

PonkiOS necesita un motor de evaluación automatizada de modelos y agentes de IA contra instancias **Moodle de laboratorio autorizadas**, reutilizando la arquitectura híbrida existente (FastAPI en Vercel + PostgreSQL/Neon como plano de control; Worker local Python como plano de ejecución; Telegram y Dashboard React existentes como interfaces de control).

El diseño debe resolver cuatro retos críticos:

1. Incorporar y auditar el código fuente útil de **MoodleSolver** (`v2.4.9`, licencia MIT) sin instalarlo como dependencia externa ni heredar sus riesgos de seguridad (`keypool.py`, `cdn.py`, estado global MCP, evasión anti-automatización).
2. Soportar modalidades diferenciadas (**Direct**, **MCP** y **Browser**) y **procesamiento multimodal real** desde la primera entrega (imágenes en enunciados y opciones, fórmulas MathJax/MathML/LaTeX, tablas, SVG seguro).
3. **Separar completamente ejecución y calificación**: muchos cuestionarios Moodle publican notas horas o semanas después (o nunca), por lo que la ejecución debe cerrarse sin esperar notas y permitir sincronización diferida, importación de claves y calificación manual con puntuación parcial.
4. Integrarse con el bot de Telegram existente (sin duplicar bots), la cola de trabajos y el dashboard sin exponer contraseñas, cookies ni tokens de Moodle.

## Decisión

### 1. Reutilización auditada de MoodleSolver y procedencia

Se incorporan y adaptan únicamente los módulos auditados del paquete canónico `moodlesolver/` (commit `236f99f1622a17a6315f07e51c26818ad3e0d2b5`, v2.4.9) dentro de `workers/local/src/ponki_worker/integrations/moodle/`, conservando la licencia MIT y el registro de auditoría en [`third_party/moodlesolver/LICENSE`](../../third_party/moodlesolver/LICENSE) y [`third_party/moodlesolver/UPSTREAM.md`](../../third_party/moodlesolver/UPSTREAM.md). Se excluyen `keypool.py`, `cdn.py`, `aipreview.py`, `visionroute.py` y `dbglog.py`.

### 2. Arquitectura y separación de responsabilidades

- **Contratos compartidos (`packages/contracts`):** `quizzes.py` y `quiz_eval.py` (Python puro + Pydantic, compatible con Pyodide) definen modelos, estados independientes (`ExecutionStatus` y `EvaluationStatus`), rutas y lógica de calificación/métricas compartida.
- **Plano de control (`apps/api` + migraciones `0004` y `0005`):** reutiliza `jobs` (`quiz.moodle` y `quiz.moodle.sync_grades`, capacidad `quiz_moodle`) para programación, reservas y cancelación, y mantiene `quiz_targets`, `quiz_user_defaults`, `quiz_runs`, `quiz_attempts`, `quiz_questions`, `quiz_results` y `quiz_events` (append-only por trigger).
- **Plano de ejecución (`workers/local`):** el ciclo de extracción DOM, procesamiento multimedia, inferencia, validación y envío corre íntegramente en local sin depender de una llamada a Vercel/Neon por pregunta.

### 3. Navegador persistente y Moodle Core

- `MoodleService` es la única fuente de verdad compartida por los tres runners y el servidor MCP.
- Interfaz de transporte desacoplada (`BrowserSession`, `MoodleTransport`): `PlaywrightBrowserSession` (navegador persistente con contextos aislados por intento), `CamofoxBrowserSession` (adaptador HTTP opcional sin mecanismos stealth/evasión) y `MoodleRestTransport` (HTTPX con pooling).
- Extracción DOM agrupada en un único script controlado por el Worker (`scripts/extract_question.js`) con soporte estructural para Moodle en español e inglés, 8 tipos de pregunta e identificadores estables SHA-256 (`question_key`, `option_key`) inmunes a la aleatorización de Moodle.

### 4. MCP Server acotado y aislamiento

- Implementado sobre el SDK oficial `mcp` (`FastMCP`) con 13 herramientas (`quiz_info`, `quiz_start`, `quiz_status`, `get_question`, `get_question_visual`, `get_remaining_time`, `get_image`, `submit_answer`, `answer_and_next`, `skip_question`, `quiz_finish`, `quiz_results`, `quiz_command`) y respuestas multimodales (`TextContent` + `ImageContent`).
- Sin estado global: cada ejecución abre un `MoodleIpcServer` en un Unix Domain Socket privado (`0600`) autenticado por token efímero por intento. El proceso MCP nunca accede a credenciales de Moodle ni al resto del Worker.
- Soporta STDIO (predeterminado) y Streamable HTTP; genera configuración programática para OpenCode (`opencode serve --hostname 127.0.0.1 --port <ephemeral>`, `OPENCODE_CONFIG_CONTENT`) y Codex (`-c mcp_servers.moodle_quiz.*`), reutilizando los adaptadores existentes.

### 5. Procesamiento multimodal

Pipeline ordenado en 6 pasos (`multimodal/`): caché SHA-256 por intento → descarga autenticada HTTPX con protección SSRF/redirecciones/host allowlist → data URIs/canvas → SVG sanitizado y fórmulas MathJax/MathML/LaTeX → captura localizada → captura completa de pregunta. Validación Pillow en `asyncio.to_thread` con límite `MAX_IMAGE_PIXELS`. OCR con Tesseract (`spa+eng`) desactivado por defecto (solo opt-in experimental).

### 6. Modo Directo optimizado, temporizadores y validación estricta

- **Ruta rápida en Modo Directo (predeterminado):** el Worker extrae directamente texto, opciones, fórmulas e imágenes del DOM mediante el conector Moodle, construye en memoria un prompt compacto con el esquema JSON exclusivo del tipo de pregunta (sin HTML completo, cookies ni herramientas de navegación), llama al proveedor configurado reutilizando conexiones/procesos persistentes (`HTTPX` pool, `opencode serve`), valida estrictamente el JSON y registra la respuesta en Moodle.
- **Eliminación de bloqueos en el camino crítico:** `MediaCache` mantiene un índice acotado en RAM (64 MiB por intento) para lecturas O(1) sin escaneo de disco; las imágenes múltiples en enunciados y opciones se descargan y procesan en paralelo (`asyncio.gather`); el outbox hacia FastAPI se sincroniza de forma coalescida en segundo plano durante el examen y se drena al cierre; `OpenCodeProvider` elimina sesiones efímeras en segundo plano; `BrowserMoodleTransport` usa sondeo adaptativo (`20 ms → 80 ms`) en lugar de esperas fijas.
- **Métricas granulares separadas:** cada pregunta registra `extraction_ms`, `download_ms`, `processing_ms`, `prompt_build_ms`, `inference_ms`, `validation_ms`, `submission_ms` y `total_ms` (persistidos en SQLite local, PostgreSQL y exportaciones CSV/JSON/Excel).
- **MCP y Browser preservados:** los modos `mcp` y `browser` permanecen íntegros para evaluación de agentes con herramientas y comparativas directas frente a `direct`.
- Relojes monotónicos (`time.monotonic()`), 4 mediciones independientes (examen, pregunta, inferencia, envío), 5 modalidades (`immediate`, `fixed_delay`, `timeout`, `adaptive`, `unlimited_per_question`) y presupuesto `min(exam_deadline, moodle_remaining, question_deadline) - submission_reserve`. Respuestas tardías e inválidas son rechazadas y registradas explícitamente, sin selección aleatoria silenciosa.

### 7. Evaluación diferida, persistencia local y exportaciones

- Estados independientes: `execution_status` (`pending|running|completed|partially_completed|failed|cancelled`) y `evaluation_status` (`pending|partially_graded|graded|unavailable`).
- `correct`, `score` y `accuracy` admiten `NULL`; preguntas pendientes nunca se contabilizan como incorrectas.
- Prohibido consultar respuestas correctas antes de cerrar el intento (`E_EARLY_RESULTS_FORBIDDEN`); nunca se mantiene el navegador ni el agente abiertos esperando notas.
- Persistencia local durable en SQLite WAL (`quizzes.db` + `outbox.db`, modo `0600`) con sincronización idempotente por lotes y reintentos independientes de la inferencia.
- Sincronización posterior de notas Moodle mediante `quiz.moodle.sync_grades` sin re-ejecutar el examen ni consumir tokens; importación de claves JSON y calificación manual desde el dashboard con soporte de crédito parcial y selección múltiple; exportación JSON, CSV, Excel (`.xlsx`) y ZIP con imágenes y manifiesto SHA-256.

### 8. Autenticación, gestión persistente de conexiones, Telegram y Dashboard

- Gestor persistente de conexiones Moodle por usuario y Worker (`quiz_targets` en PostgreSQL para metadatos/estado + `MoodleConnectionManager` / `MoodleTargetStore` en `~/.config/ponki/quizzes/` modo `0600` y perfiles persistentes `0700` en local).
- Tres modalidades de autenticación: `credentials` (usuario/contraseña locales con recuperación ante sesión expirada), `persistent_session` (perfil persistente Playwright `0700` para SSO/2FA mediante intervención manual autorizada) y `api_token` (reutilizando el flujo oficial `admin/tool/mobile/launch.php` de `academic/session.py` y validación POST contra `webservice/rest/server.php`). Soporta múltiples cuentas por dominio con cuenta predeterminada (`is_default`) o selección interactiva, y contraseñas adicionales de cuestionario guardadas localmente (`0600`).
- Una conexión `api_token` puede vincularse explícitamente a la sesión académica local con `ponki quiz connections link-academic`. Se registra el sitio y el identificador local de cuenta. El worker lee la credencial vigente al usar la conexión y comprueba la identidad devuelta por Moodle sin reenviar el token en redirecciones. El registro remoto excluye tanto el token como el identificador académico. Esta autorización no se extiende a perfiles de navegador ni a otros sitios o cuentas.
- Estados explícitos de conexión: `connected`, `disconnected`, `session_expired`, `authentication_required`, `awaiting_manual_auth`, `access_denied` y `quiz_unavailable`, con notificación por Telegram (`manual_auth_required`) cuando se requiera intervención manual (nunca se eluden SSO/2FA/CAPTCHA ni se envían secretos a Codex, OpenCode, MCP, Telegram o proveedores de IA).
- Se extiende el `Bot` y `TelegramSender` existentes (`bot.py`, `telegram.py`) añadiendo comandos `/quiz` (incluyendo `/quiz conexiones`, `/quiz defaults`), detección automática de enlaces Moodle (`/mod/quiz/view|attempt|summary|review|startattempt.php`) solos o con lenguaje natural, selector inline multi-cuenta, envío de documentos JSON/CSV y notificaciones independientes de progreso, **ejecución finalizada**, **evaluación completada** e **intervención manual requerida**.
- Todos los canales (Telegram, CLI, Dashboard y API) comparten `ponki_contracts.moodle_url` para validar identificadores, bloquear SSRF/credenciales embebidas/redirecciones entre dominios, emparejar múltiples instancias Moodle por host + prefijo de ruta y exigir registro previo del dominio autorizado.
- `MoodleRestTransport` y `BrowserMoodleTransport` validan cada salto de redirección contra la lista de hosts permitidos y reglas SSRF, reutilizan cookies de sesión autenticada y permiten reanudar intentos existentes desde enlaces `attempt.php` o sincronizar notas desde `review.php`.
- Se integra la ventana `q:quizzes` en `apps/dashboard` siguiendo la identidad «terminal fósforo».

## Alternativas consideradas

- **Instalar `moodlesolver` desde PyPI:** descartado por riesgos de seguridad (keypool externo, servidor CDN abierto, estado global MCP) y falta de control sobre selectores ES/EN y evaluación diferida.
- **Crear un bot de Telegram o dashboard separados:** descartado para evitar duplicación de credenciales, polling de Telegram y plano de control.
- **Usar Redis/Celery para la cola de cuestionarios:** descartado; la cola transaccional PostgreSQL (`FOR UPDATE SKIP LOCKED`) y el outbox SQLite local cubren todas las garantías sin servicios nuevos.

## Consecuencias

- **Beneficios:** control total de seguridad, reproducibilidad, soporte multimodal nativo, evaluación diferida robusta y trazabilidad completa en local y nube.
- **Riesgos y limitaciones:**
  - `ponki-worker` añade `mcp`, `pillow`, `beautifulsoup4` y `openpyxl` (y extra opcional `playwright`); `ponki-contracts` y `ponki-api` mantienen sus dependencias sin cambios.
  - Si un proveedor remoto (p. ej. API OpenAI) supera el timeout, la cancelación local aborta la espera pero el servidor remoto podría completar la generación internamente (registrado en `cancellation_note`).
  - La recepción nativa de `ImageContent` MCP en versiones futuras de Codex/OpenCode debe revalidarse al actualizar dichos binarios.
  - Requiere aplicar las migraciones `0004` y `0005` en Neon antes de desplegar la API actualizada.

## Estrategia de actualización

Seguir el procedimiento documentado en [`third_party/moodlesolver/UPSTREAM.md`](../../third_party/moodlesolver/UPSTREAM.md): auditar diffs de upstream en un clon temporal, portar solo mejoras seguras y cubrir cada cambio con fixtures HTML en Pytest.

## Validación

- `packages/contracts`, `apps/api` (unitarias + matriz de autorización OpenAPI + 83 pruebas con PostgreSQL 18 real y `0004`–`0005` upgrade→downgrade→upgrade), `workers/local` (parser 8 tipos ES/EN, SSRF/caché, Direct/MCP/Browser, outbox, exportadores JSON/CSV/XLSX/ZIP, Telegram, CLI) y `apps/dashboard` (Vitest + typecheck + build).
- **Pendiente de validar en uso real:** ejecución contra una instancia Moodle de laboratorio en vivo y prueba real con los binarios instalados de OpenCode/Codex (previo aviso por consumo de suscripción).

## Referencias

[UPSTREAM.md](../../third_party/moodlesolver/UPSTREAM.md), [ADR-0008](0008-vercel-hosting-and-eco-polling.md), [ADR-0009](0009-agent-isolation.md), [ADR-0010](0010-agent-jobs-approvals-artifacts.md), [ADR-0015](0015-telegram-bot-with-ai.md), [ADR-0025](0025-hybrid-dashboard.md), [ADR-0026](0026-telegram-html-formatting.md).
