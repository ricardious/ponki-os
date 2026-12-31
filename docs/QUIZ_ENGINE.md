# Motor de cuestionarios de Moodle (`ponki quiz`)

Guía técnica completa de la infraestructura y operación de extremo a extremo del motor local de cuestionarios de PonkiOS: arquitectura por capas, puente **MCP + IPC autenticado**, autenticación y auto-relogin seguro, extracción del DOM/HTML, clasificación de cada tipo de pregunta, pipeline multimodal, frenos de seguridad, envío de respuestas, reglas de tiempo, persistencia SQLite/Outbox y ejecución aislada (sin Telegram ni API).

> **Ámbito y privacidad:** las contraseñas, cookies, perfiles de navegador y resultados locales permanecen en la PC del propietario con permisos privados (`0600`/`0700`). Nunca se suben a la API ni a PostgreSQL. Todos los ejemplos de esta guía usan URLs y preguntas ficticias. Decisiones de diseño: [ADR-0027](decisions/0027-local-multimodal-ai-quiz-engine-with-mcp.md), [ADR-0028](decisions/0028-auto-draft-and-deadline-fallback-submission.md) y [ADR-0030](decisions/0030-untrusted-text-and-prompt-injection.md).

[Infraestructura](#1-infraestructura-y-arquitectura-por-capas) · [Flujo general](#2-flujo-general-de-ejecución) · [MCP e IPC](#3-cómo-opera-mcp-y-el-puente-ipc-autenticado) · [Conexiones y auto-relogin](#4-conexiones-autenticación-y-auto-relogin-seguro) · [Inicio de intento](#5-cómo-inicia-o-reanuda-un-intento) · [Recolección](#6-cómo-recolecta-las-preguntas) · [Tipos de pregunta](#7-cada-tipo-de-pregunta-detección-json-y-envío) · [Multimodal](#8-pipeline-multimodal-y-pdfs) · [Seguridad y sandbox](#9-seguridad-frenos-anti-inyección-y-sandbox) · [Guardado y tiempos](#10-guardado-por-página-cierre-y-reglas-de-tiempo) · [Estados y persistencia](#11-máquina-de-estados-calificación-diferida-y-persistencia) · [Uso aislado](#12-guía-rápida-de-uso-aislado-cli)

---

## 1. Infraestructura y arquitectura por capas

Todo el trabajo pesado (navegador Moodle, extracción DOM, descarga de imágenes, llamadas a IA, validación y envío) ocurre **en el worker local de la PC**. La nube (Vercel Functions + Neon PostgreSQL) actúa únicamente como plano de control opcional para encolar trabajos, mostrar historial/métricas en el Dashboard y enviar avisos por Telegram. **El worker local nunca accede directo a PostgreSQL**, y la nube nunca ve cookies ni contraseñas de Moodle.

```mermaid
flowchart TB
    subgraph CLOUD["Plano de Control Opcional (Nube · Vercel + Neon)"]
        TG["Telegram Bot / Dashboard"]
        API["FastAPI (Vercel Functions)\nJobs · Leases · Resultados · Notas"]
        PG["PostgreSQL (Neon)\nSin cookies ni credenciales Moodle"]
        TG <--> API <--> PG
    end

    subgraph LOCAL["PC Local (ponki_worker)"]
        subgraph ENTRY["Entrada"]
            CLI["CLI local\n(ponki quiz ...)"]
            WORKER["Worker Loop\n(HTTPX + token worker)"]
        end

        subgraph ORCH["Orquestación"]
            RUNNER["QuizRunner\n(try/finally · evaluación diferida · outbox)"]
            DIRECT["DirectQuizRunner"]
            MCPR["MCPQuizRunner"]
            BROWSERR["BrowserQuizRunner"]
            TIMER["QuizTimer & Deadline\n(reloj monotónico + Moodle)"]
        end

        subgraph TRUST["Núcleo Confiable"]
            SVC["MoodleService\n(fuente única de verdad)"]
            CTRL["QuizController\n(cursor · E_EARLY_RESULTS_FORBIDDEN)"]
            BRAKES["brakes.py\n(hidden_text · addresses_ai)"]
            IPCS["MoodleIpcServer\n(Unix Socket 0600 + token 32B)"]
            FMCP["FastMCP Server\n(13 herramientas · STDIO / HTTP)"]
        end

        subgraph IO["Transportes, Multimodal e IA"]
            PW["BrowserMoodleTransport\n(Playwright / Chrome + extract_question.js)"]
            REST["MoodleRestTransport\n(HTTPX HTML/REST)"]
            MM["MultimodalPipeline\n(6 pasos + MediaCache SHA-256)"]
            AI_API["APIs IA\n(OpenAI / Ollama)"]
            AI_SBX["Agentes CLI en Sandbox\n(antigravity · codex · opencode\nbwrap + pasta + systemd-run)"]
        end

        subgraph DATA["Persistencia Privada (0600/0700)"]
            CFG["~/.config/ponki/quizzes/\ntargets.json · providers.json · profiles/"]
            DB["~/.local/share/ponki/quizzes/\nquizzes.db (WAL) · outbox.db · evidence/"]
        end
    end

    API <-->|"HTTPS (opcional)"| WORKER
    WORKER --> RUNNER
    CLI --> RUNNER
    RUNNER --> DIRECT & MCPR & BROWSERR
    DIRECT & MCPR & BROWSERR --> TIMER
    DIRECT & BROWSERR --> SVC
    MCPR --> IPCS <--> FMCP
    IPCS --> SVC
    SVC --> CTRL & MM
    DIRECT & MCPR --> BRAKES
    CTRL --> PW & REST
    DIRECT & MCPR --> AI_API & AI_SBX
    RUNNER --> DB & CFG
    SVC --> CFG
    MM --> DB
    DB -.->|"OutboxStore (sincronización diferida)"| WORKER
```

### Mapa de módulos (`workers/local/src/ponki_worker/`)

| Archivo | Responsabilidad |
|---|---|
| `quizzes/cli.py` | Comandos `ponki quiz ...` (incluye operación 100 % local sin API ni Telegram). |
| `quizzes/runner.py` | `QuizRunner`: ciclo de vida, limpieza `try/finally`, SQLite, outbox y `sync_deferred_grades`. |
| `quizzes/direct_runner.py` | `DirectQuizRunner`: bucle principal rápido (extracción → IA → validación → envío). |
| `quizzes/browser_runner.py` | `BrowserQuizRunner`: modalidad `browser` delegando el núcleo compartido. |
| `quizzes/mcp_runner.py` | `MCPQuizRunner`: levanta `MoodleIpcServer` temporal + `FastMCP` y contabiliza `mcp_calls`. |
| `quizzes/timer.py` | Relojes monotónicos (`Deadline`, `QuizTimer`), presupuestos y espera `--min-duration-minutes`. |
| `quizzes/storage.py` | Persistencia local durable en SQLite WAL (`quizzes.db`) y directorio de evidencia. |
| `integrations/moodle/service.py` | `MoodleService`: fuente única de verdad compartida por Direct, Browser, MCP e `inspect`. |
| `integrations/moodle/ipc.py` | `MoodleIpcServer` y `MoodleIpcClient`: puente Unix Domain Socket (`0600`) con token efímero. |
| `integrations/moodle/mcp_server.py` | Servidor `FastMCP` con 13 herramientas multimodales (`STDIO` y `Streamable HTTP`). |
| `integrations/moodle/jsonapi.py` | Protocolo JSON estructurado (`JsonAPI`) detrás de la herramienta `quiz_command`. |
| `integrations/moodle/session.py` | Almacén local `targets.json` y `defaults.json` (`0600`), `allowed_hosts` y `allowed_login_hosts`. |
| `integrations/moodle/connections.py` | `MoodleConnectionManager`: login manual, verificación de sesión y estados de conexión. |
| `integrations/moodle/browser.py` | `PersistentBrowserService` (Playwright), saneo de `TMPDIR` y `open_manual_login_browser`. |
| `integrations/moodle/quiz.py` | `QuizController`: cursor por pregunta/página, recuperación de sesión y `E_EARLY_RESULTS_FORBIDDEN`. |
| `integrations/moodle/scripts/extract_question.js` | Script único inyectado en el navegador para leer DOM, imágenes, canvas, controles y reloj. |
| `integrations/moodle/parser.py` | Clasificación en 8 tipos (ES/EN), claves SHA-256 (`question_key`, `option_key`) y parser de `review.php`. |
| `integrations/moodle/brakes.py` | Detección de texto oculto y texto dirigido a una IA antes de consultar al modelo. |
| `integrations/moodle/transports/browser.py` | `BrowserMoodleTransport` (Playwright / Camofox): clicks, formularios, editores, `startattempt.php` y auto-relogin seguro. |
| `integrations/moodle/transports/rest.py` | `MoodleRestTransport` (HTTPX): lectura HTML y `POST` directo a `processattempt.php`. |
| `multimodal/extractor.py` | Pipeline multimodal ordenado en 6 pasos con caché SHA-256 y protección SSRF. |
| `providers/base.py` / `providers/chat.py` | Prompts compactos cercados, parseo estricto de JSON y ejecución en sandbox (`ChatProvider`). |

---

## 2. Flujo general de ejecución

```mermaid
flowchart TD
    Start["ponki quiz run / worker"] --> Auth["1. Autenticar transporte\n(persistent_browser o rest)"]
    Auth --> Open["2. Abrir o reanudar intento\n(view.php -> startattempt.php -> attempt.php)"]
    Open --> Extract["3. Extraer página\n(extract_question.js + parser.py)"]
    Extract --> Brakes{"4. Frenos de seguridad\n(texto oculto / prompt injection)"}
    Brakes -->|Detectado| Hold["No se envía a la IA\n(E_LEFT_TO_OWNER)"]
    Brakes -->|Limpio| Media["5. Enriquecer media y PDFs\n(caché SHA-256 + descarga segura)"]
    Media --> Prompt["6. Construir prompt compacto\n(<untrusted_moodle_question>)"]
    Prompt --> AI["7. Consultar proveedor IA\n(respuesta estricta en JSON)"]
    AI --> Validate["8. Validar tipo, índices y plazo\n(nunca adivina si falla)"]
    Validate --> Apply["9. Marcar respuesta en Moodle\n(apply_answer / answer_and_next)"]
    Apply --> Save["10. Guardar local (quizzes.db)\ny avanzar página (next_page)"]
    Hold --> Save
    Save --> More{"¿Quedan preguntas?"}
    More -->|Sí| Extract
    More -->|No: llegó a summary.php| SubmitCheck{"¿Completó todo, >=1 pregunta\ny sin --no-submit?"}
    SubmitCheck -->|No| LeaveOpen["Deja el intento abierto\n(partially_completed)"]
    SubmitCheck -->|Sí| Wait["Espera opcional\n(--min-duration-minutes)"]
    Wait --> Finish["11. Enviar todo y terminar\n(finish_attempt)"]
    Finish --> Review["12. Leer review.php una vez\n(si no hay nota: evaluación diferida)"]
```

---

## 3. Cómo opera MCP y el puente IPC autenticado

En `--mode mcp` (y en el entrypoint independiente `python -m ponki_worker.integrations.moodle.mcp_server`), el acceso de la IA al cuestionario no toca directamente el navegador ni las cookies: pasa por una **frontera de aislamiento IPC** montada por ejecución.

### 3.1 Frontera de confianza IPC + FastMCP

```mermaid
flowchart LR
    subgraph HOST["Proceso Confiable (Worker Host)"]
        CREDS["Cookies · Contraseñas\nPerfil Chrome (0700)"]
        PW["Playwright / HTTPX"]
        SVC["MoodleService\n(1 intento autorizado)"]
        IPCS["MoodleIpcServer\n• Allowlist de 12 métodos\n• Token efímero 32B (hmac.compare_digest)\n• Contador mcp_calls"]
        CREDS --> PW --> SVC --> IPCS
    end

    SOCK["Unix Domain Socket efímero (0600)\n/tmp/ponki-mcp-ipc-*/moodle.sock\nJSON-por-línea · timeout 30 s"]

    subgraph MCP["Proceso / Capa MCP Sin Privilegios"]
        IPCC["MoodleIpcClient\n(solo conoce ruta + token efímero)"]
        FMCP["FastMCP ('Moodle Quiz')\n13 herramientas tipadas\nTextContent + ImageContent\nCero estado global"]
        CONSUMER["MCPQuizRunner o cliente MCP\n(STDIO / Streamable HTTP)"]
        IPCC --> FMCP <--> CONSUMER
    end

    IPCS <--> SOCK <--> IPCC
```

### 3.2 Garantías de aislamiento y protocolo de cable

- **Cero credenciales expuestas:** el proceso MCP nunca recibe `targets.json`, cookies, contraseñas ni acceso al `Worker` completo. Solo conoce la ruta temporal del socket y un secreto efímero generado con `secrets.token_urlsafe(32)`.
- **Protocolo JSON por línea (`ipc.py`):**
  - Petición: `{"token": "<efímero>", "method": "<allowlist>", "params": {...}}\n`
  - Respuesta OK: `{"ok": true, "result": ...}\n`
  - Respuesta error: `{"ok": false, "code": "E_...", "error": "..."}\n`
- **Validación estricta:** `hmac.compare_digest` verifica el token en tiempo constante; `_ALLOWED_METHODS` limita las llamadas únicamente a los 12 métodos autorizados. Al terminar la ejecución (`finally`), `MoodleIpcServer.close()` cierra el servidor y elimina el socket.
- **Cero estado global:** cada llamada a `create_moodle_mcp_server(backend)` crea una instancia nueva de `FastMCP` vinculada exclusivamente a ese intento.

### 3.3 Secuencia de una pregunta en modo MCP

```mermaid
sequenceDiagram
    autonumber
    participant R as MCPQuizRunner
    participant IPC as MoodleIpcServer
    participant S as MoodleService
    participant M as Moodle (Playwright/REST)
    participant AI as Proveedor IA

    R->>IPC: quiz_start (token)
    IPC->>S: quiz_start()
    S->>M: Abrir o reanudar attempt.php
    M-->>R: {attempt_id}

    loop Hasta llegar a summary.php
        R->>IPC: get_question (token)
        IPC->>S: read_question()
        S->>M: extract_question.js + parse + multimodal
        M-->>R: QuizQuestionRecord (incluye remaining_ms y asset_ids)

        opt Si question.has_images y proveedor soporta imágenes
            par Descarga concurrente por asset_id
                R->>IPC: get_image(asset_id_1)
                IPC->>S: Leer de MediaCache (base64 + mime)
                S-->>R: {mime_type, sha256, data_b64}
            and
                R->>IPC: get_image(asset_id_2)
                IPC->>S: Leer de MediaCache (base64 + mime)
                S-->>R: {mime_type, sha256, data_b64}
            end
        end

        R->>R: Frenos (brakes.py) + cercado <untrusted_moodle_question>
        R->>AI: solve(question, images, deadline)
        AI-->>R: Respuesta JSON estricta

        alt Válida y dentro del deadline
            R->>IPC: answer_and_next(question_id, selected/text/fields)
            IPC->>S: validate_answer_payload() + apply + next_page()
            S->>M: Marcar respuesta y avanzar página
            M-->>R: {submitted, has_more}
        else Timeout / Inválida / Freno
            R->>IPC: skip_question()
            IPC->>S: Avanzar sin adivinar
            S->>M: Pulsar Siguiente
            M-->>R: {has_more}
        end
    end

    opt Solo si completed_quiz=True, >=1 pregunta y sin --no-submit
        R->>R: Espera opcional (--min-duration-minutes)
        R->>IPC: quiz_finish()
        IPC->>S: finish_quiz()
        S->>M: Enviar todo y terminar (summary.php)
    end
```

> **Eficiencia:** `get_question` incluye `remaining_ms` para ahorrar un viaje extra a `get_remaining_time`, y `answer_and_next` agrupa validación + aplicación + cambio de página en una sola llamada IPC. El total de viajes por pregunta se guarda en `mcp_calls`.

### 3.4 Catálogo de las 13 herramientas FastMCP

| # | Herramienta MCP | Método IPC | Función | Restricciones / multimodal |
|---|---|---|---|---|
| 1 | `quiz_info` | `quiz_info` | Metadatos del cuestionario (`title`, `available`, `attempts_left`, `time_limit_ms`). | Solo lectura; no abre intento. |
| 2 | `quiz_start` | `quiz_start` | Abre un intento nuevo o reanuda el abierto. | Restringido al `quiz_id` autorizado. |
| 3 | `quiz_status` | `quiz_status` | Estado del cursor, página y reloj restante. | Sin cookies ni rutas privadas. |
| 4 | `get_question` | `get_question` | Pregunta estructurada (`QuizQuestionRecord`). | `{finished: true}` en `summary.php`. |
| 5 | `get_question_visual` | `get_question` + `get_image` | Bloques nativos ordenados `TextContent` + `ImageContent`. | Preserva orden enunciado → imágenes → opciones → imágenes de opciones; SVG sanitizado como texto. |
| 6 | `get_remaining_time` | `get_remaining_time` | Tiempo restante de Moodle en ms. | `null` si no hay límite. |
| 7 | `get_image(asset_id)` | `get_image` | Devuelve un asset visual ya cacheado (`TextContent` + `ImageContent`). | Solo acepta `asset_id` opacos; nunca URLs arbitrarias. |
| 8 | `submit_answer(...)` | `submit_answer` | Valida y aplica respuesta sin avanzar página. | Valida `question_id`, tipo, rango e índices. |
| 9 | `answer_and_next(...)` | `answer_and_next` | Valida, aplica y avanza página en un solo viaje IPC. | Usada por defecto por `MCPQuizRunner`. |
| 10 | `skip_question` | `skip_question` | Omite pregunta actual y avanza. | Evita selecciones al azar. |
| 11 | `quiz_finish` | `quiz_finish` | Cierra y envía el intento en `summary.php`. | Solo cierra el intento autorizado. |
| 12 | `quiz_results` | `quiz_results` | Lee `review.php` tras el cierre. | **Bloqueado con `E_EARLY_RESULTS_FORBIDDEN`** si el intento sigue abierto. |
| 13 | `quiz_command(command)` | `quiz_command` | Protocolo JSON estructurado (`JsonAPI`). | Acciones: `state`, `select`, `text`, `selects`, `answer_and_next`, `skip`, `confirm`, `resume`, `submit`. |

---

## 4. Conexiones, autenticación y auto-relogin seguro

Cada sitio Moodle autorizado se registra en `~/.config/ponki/quizzes/targets.json` (`0600`). Nunca se envían contraseñas, cookies ni tokens a la API, a Telegram ni a los modelos de IA.

```mermaid
flowchart TD
    Nav["Abrir /my/ o URL del quiz\n(perfil persistente 0700)"] --> OK{"¿Sesión activa?"}
    OK -->|Sí| Ready["Sesión lista\n(extrae cookies para SafeMediaDownloader)"]
    OK -->|No: redirigido a login| MFA{"¿Detecta 2FA / MFA /\nCAPTCHA / Turnstile?"}
    MFA -->|Sí| Stop["Detener con E_MANUAL_AUTH_REQUIRED\n(nunca elude 2FA ni CAPTCHA)"]
    MFA -->|No| Allow{"¿Host en allowed_login_hosts\ny credenciales locales configuradas?"}
    Allow -->|No| Stop
    Allow -->|Sí| Form{"¿Formulario usuario +\ncontraseña visible?"}
    Form -->|Sí| Fill["Rellenar y enviar formulario"]
    Form -->|No| SSO{"¿Botón/enlace SSO hacia\nhost en allowed_login_hosts?"}
    SSO -->|Sí| Follow["Seguir enlace SSO autorizado"] --> MFA
    SSO -->|No| Stop
    Fill --> Back{"¿Volvió autenticado\na Moodle?"}
    Back -->|Sí| Ready
    Back -->|No| Stop
```

### Modos de autenticación (`MoodleAuthMode`)

| Modo | Cuándo usarlo | Cómo autentica |
|---|---|---|
| `persistent_session` | Campus con SSO, OAuth2, Google o 2FA. | `ponki quiz connections login <slug>` abre Chrome visible con perfil persistente (`0700` en `~/.config/ponki/quizzes/profiles/<slug>`). Tras iniciar sesión y pulsar Enter, guarda perfil y cookies (`0600`). Opcionalmente puedes guardar credenciales + `allowed_login_hosts` con `ponki quiz connections credentials <slug>` para reautenticación automática en portales externos autorizados **sin** 2FA ni CAPTCHA. |
| `credentials` | Cuentas locales de laboratorio con usuario/contraseña. | Guarda contraseña local (`0600`), envía `login/index.php` con `logintoken` y recupera sesión automáticamente si expira. |
| `api_token` | Acceso por servicios web de Moodle (`wstoken`). | Flujo oficial móvil (`admin/tool/mobile/launch.php`) o vínculo con `ponki quiz connections link-academic` (solo REST/API). |

### Motores de transporte (`QuizEngine`)

- **`persistent_browser` (recomendado para campus web):** Playwright sobre Chrome/Chromium con perfil persistente. Soporta JavaScript, modales, SSO silencioso, captura de `<canvas>` y capturas de respaldo. Incluye saneo automático de `TMPDIR` inválido.
- **`rest`:** `HTTPX` sobre HTML/REST (`view.php`, `startattempt.php`, `attempt.php`, `processattempt.php`, `review.php`). Más liviano, sin JS ni capturas de `<canvas>`.

En ambos transportes se validan todos los saltos de redirección contra `allowed_hosts`, se bloquean IPs privadas (SSRF), credenciales embebidas en URL y degradaciones de HTTPS a HTTP.

---

## 5. Cómo inicia o reanuda un intento

`start_or_resume_attempt()` tiene dos caminos según el enlace entregado:

1. **Enlace a intento abierto (`attempt.php?attempt=ID&cmid=CMID&page=N`):**
   - Navega directo a esa página `N` sin pasar por `view.php`. Permite reanudar exactamente desde una pregunta específica si una ejecución anterior se detuvo.
2. **Enlace al cuestionario (`view.php?id=CMID`):**
   - Comprueba si hay redirección a login, acceso denegado o cuestionario cerrado (`detect_auth_challenge`).
   - Busca en este orden:
     1. Campo de contraseña del cuestionario (`input[name=quizpassword], #id_quizpassword`) — si falta contraseña local (`ponki quiz connections quiz-password`), detiene con `E_QUIZ_PASSWORD_REQUIRED`.
     2. Botón de continuar/reanudar intento existente (`/continue|continuar|reanudar/i`).
     3. Formulario de inicio `form[action*="startattempt.php"]`.
   - Tras pulsar iniciar, muchos cuestionarios muestran un **diálogo o página previa** (`#mod_quiz_preflight_form`, `#id_submitbutton`, diálogo Bootstrap `.modal.show` o YUI `.moodle-dialogue`, frecuentemente en `/mod/quiz/startattempt.php`). El transporte verifica `location.pathname.endsWith('/attempt.php')` (para no confundirlo con `startattempt.php`), confirma el inicio y espera a que aparezca `.que`, `summary.php` o `review.php`.

---

## 6. Cómo recolecta las preguntas

### En el navegador (`extract_question.js`)

En una sola llamada JS por página, el worker extrae:

- **Bloques de pregunta (`.que`):** `id` / `data-question-id`, número (`.info .no .qno`), clases CSS de Moodle (`multichoice`, `match`, `ddwtos`, `essay`, etc.), `outerHTML` y `.qtext`.
- **Imágenes y canvas del enunciado:** todos los `<img>` y `<canvas>` dentro de `.qtext`, más fondos de arrastrar/soltar (`.ddarea img.dropbackground, .droparea img`). Si el `<img>` es del mismo origen, lo convierte a `data:image/png;base64,...` en memoria con un `<canvas>` temporal; si falla por CORS, conserva la URL para descarga autenticada.
- **Controles de respuesta** dentro de `.answer` (o `.ablock`):
  - Radios y checkboxes, filtrando botones `clearchoice` (`Quitar mi elección`), incluyendo imágenes dentro de cada etiqueta.
  - Campos de texto y número (`input[type=text], input[type=number], textarea`), filtrando `sesskey`.
  - Desplegables (`select`), excluyendo menús de navegación (`.othernav, #quiznav, nav`), junto con el texto de su fila y todas sus `<option>`.
  - Detección de arrastrar/soltar (`.draghome, .drag, .dropzone, .droppreview`).
- **Temporizador y navegación:** lee `#quiz-time-left`, `#quiz-timer`, `.quiztimer` (`HH:MM:SS` o `MM:SS`), botones `next` / `previous` / `finishattempt` y `.qn_buttons a.qnbutton`.

### Parseo estructural e identificadores estables (`parser.py`)

Tanto `parse_extracted_dom()` como `parse_quiz_html()` normalizan cada `.que` en un `QuizQuestionRecord`:

- **Bloques ordenados (`ContentBlock`):** `text`, `image` (URL resuelta o `data:` URI + `alt`; `<svg>` en línea), `latex` (`math/tex`, `<math>`, `<mjx-container>`, `<annotation>` o delimitadores TeX) y `table` (Markdown + `<img>` dentro de celdas).
- **PDFs adjuntos:** detecta enlaces `<a>`, `<iframe>`, `<embed>` u `<object>` hacia `.pdf` del mismo sitio (hasta 3 por pregunta).
- **Claves deterministas SHA-256:**
  - `option_key` (24 hex): hash semántico sin prefijos (`a.`, `b)`, `1.`), inmune a la aleatorización de opciones.
  - `question_key` (32 hex): hash del tipo + enunciado + `option_key` ordenados, inmune al orden de páginas.

---

## 7. Cada tipo de pregunta: detección, JSON y envío

Antes de aplicar cualquier respuesta en Moodle, `parse_model_answer()` parsea estrictamente el JSON devuelto por el modelo y `MoodleService.validate_answer_payload()` verifica tipo, índices y formato. **Si falla, la pregunta se marca como `invalid` y nunca se selecciona una opción al azar.**

| Tipo (`QuestionType`) | Cómo se clasifica en `parser.py` | JSON pedido al modelo | Cómo se aplica en `BrowserMoodleTransport` | Cómo se aplica en `MoodleRestTransport` |
|---|---|---|---|---|
| `single_choice` | `input[type=radio]` (que no sea verdadero/falso). | `{"selected": [<int>]}` (1 índice, base 0). | Busca `.answer input[type=radio]` (sin `clearchoice`) y ejecuta `el.click()`. | Guarda `option_inputs[idx].input_name = input_value` en `_pending_form_data`. |
| `true_false` | Clase CSS `truefalse`, o exactamente 2 radios con etiquetas `true`/`false`/`verdadero`/`falso`. | `{"selected": [<int>]}` (1 índice). | Igual que `single_choice` (`el.click()`). | Igual que `single_choice`. |
| `multiple_choice` | `input[type=checkbox]` en `.answer`. | `{"selected": [<int>, ...]}` (1 o más índices). | Hace `el.click()` solo en los checkboxes cuyo estado difiere del conjunto deseado. | Añade `input_name = input_value \|\| "1"` por cada índice seleccionado. |
| `text` | `shortanswer` o `essay`, o `input[type=text]` / `textarea` genérico. | `{"text": "<respuesta>"}` (no vacío). | Asigna `el.value`, dispara `input`/`change`/`blur` y sincroniza editores **Atto** (`.editor_atto_content`) y **TinyMCE** (`window.tinymce` / iframe). | Guarda `text_inputs[0].name = text` en `_pending_form_data`. |
| `numeric` | Clase `numerical` o `input[type=number]`. | `{"text": "<número>"}` (`float`, admite coma decimal). | Igual que `text`. | Igual que `text`. |
| `select` | `gapselect` o un único `<select>` en `.answer`. | `{"fields": {"<campo>": "<opción>"}}`. | Busca cada `<select>` (sin navegación), empareja por `name`/fila/índice/`field_N`, elige `<option>` y dispara `change`. | Empareja contra `selects` y escribe `_pending_form_data[name] = opt.value`. |
| `matching` (clásico) | Clase `match`, varios `<select>` o `table.answer` con `<select>`. | `{"fields": {"<campo>": "<opción>"}}`. | Igual que `select`, rellenando cada `<select>` de la tabla. | Igual que `select`. |
| `matching` (`ddwtos` / `ddimageortext`) | Clases `ddwtos` / `ddimageortext` o `.draghome` junto a `input.placeinput` (`placeN`, `groupN`). | `{"fields": {"<campo>": "<opción>"}}` (opciones válidas por `groupN`). | Empareja `input.placeinput`, traduce etiqueta a `choiceN`, asigna valor, dispara `input`/`change` y actualiza `.drop.placeN`. | Escribe `choiceN` en `_pending_form_data[name]`. |
| `unsupported` | `ddmarker` u otros tipos sin controles soportados. | No se envía al modelo. | Registra `status=unsupported` (`E_UNSUPPORTED_QUESTION`) y avanza. | Igual. |

---

## 8. Pipeline multimodal y PDFs

```mermaid
flowchart LR
    Q["Pregunta / Opciones\ncon imágenes"] --> S1["1. MediaCache SHA-256\nRAM (64 MiB) + disco"]
    S1 -->|Miss| S2["2. SafeMediaDownloader\nCookies Moodle + allowlist\n+ bloqueo SSRF"]
    S2 -->|data / canvas| S3["3. Data URI / Canvas\nbase64"]
    S3 -->|SVG / Math| S4["4. SVG sanitizado\ny bloques LaTeX"]
    S4 -->|Fallback 1| S5["5. Captura localizada\n(opción / enunciado)"]
    S5 -->|Fallback 2| S6["6. Captura completa .que\n(screenshot_fallback)"]
    S6 --> PIL["Validación Pillow\n(asyncio.to_thread · MAX_IMAGE_PIXELS)"]
    S1 -->|Hit| PIL
    PIL --> OUT["Entrega al proveedor\n• openai / ollama: nativo multimodal\n• ChatProvider sandbox: /workspace/image_N.png"]
```

- **Ejecución concurrente:** múltiples imágenes por pregunta se procesan en paralelo con `asyncio.gather`.
- **OCR desactivado por defecto:** Tesseract (`spa+eng`) solo corre si se habilita explícitamente.
- **PDFs adjuntos:** `MoodleService._extract_quiz_pdfs()` descarga hasta 3 PDFs del mismo dominio Moodle por pregunta e inserta su texto (máximo 6 000 caracteres) como bloques del enunciado.

---

## 9. Seguridad, frenos anti-inyección y sandbox

Implementado en `integrations/moodle/brakes.py`, `providers/base.py` e `isolation.py` ([ADR-0030](decisions/0030-untrusted-text-and-prompt-injection.md)):

```mermaid
flowchart LR
    DOM["HTML / Texto de Moodle\n(no confiable)"] --> B["brakes.py\n1. hidden_in_question()\n2. addresses_ai()"]
    B -->|Detectado| H["E_LEFT_TO_OWNER\nNo consulta IA\n(leave_held_open si aplica)"]
    B -->|Limpio| F["Cercado explícito\n<untrusted_moodle_question>\n+ instrucciones JSON"]
    F --> P{"Proveedor"}
    P -->|API| API["openai / ollama\n(solo datos cercados)"]
    P -->|Agente CLI| SBX["Sandbox Linux\n• bwrap + pasta\n• proxy allowlist\n• systemd-run\n• copia temporal de sesión\n• sin acceso a HOME ni Moodle"]
    API & SBX --> V["Parser JSON estricto\n+ validate_answer_payload()"]
    V -->|Inválido| INV["status=invalid\n(nunca adivina)"]
    V -->|Válido| OK["Aplicar en Moodle"]
```

### Proveedores soportados en `ponki quiz`

- `openai`: API OpenAI (o compatible vía `PONKI_OPENAI_BASE_URL`), clave en `PONKI_OPENAI_API_KEY` o `providers.json` (`0600`).
- `ollama`: servidor local en `http://127.0.0.1:11434` (o `PONKI_OLLAMA_BASE_URL`).
- `opencode`: CLI local de OpenCode en perfil temporal aislado.
- `codex`: CLI local de Codex en perfil temporal aislado.
- `antigravity`: CLI local `agy` en sandbox `bwrap`+`pasta` (admite `--effort` y funciona únicamente con `--mode direct`).
- Si no pasas `--provider` ni `--model` y `follow_chat` está activo en `defaults.json`, `ponki quiz run` sigue al agente principal configurado (`ponki agent status`).

---

## 10. Guardado por página, cierre y reglas de tiempo

### Cómo se guardan las respuestas en Moodle

- **`apply_answer()`** marca o escribe la respuesta en la página actual (o en `_pending_form_data` en REST).
- **`advance_cursor()` / `next_page()`** persiste la página en Moodle (clic en `next`/`finishattempt` en navegador o `POST /mod/quiz/processattempt.php` en REST).
- Al avanzar desde la **última página**, Moodle guarda la última respuesta y abre **`summary.php`** («Resumen del intento»). Todas las respuestas quedan guardadas en Moodle, pero el intento sigue abierto.

### Cuándo se cierra y envía el intento (`finish_attempt`)

`finish_attempt()` solo presiona el botón final en `summary.php` (y confirma el modal de «Enviar todo y terminar») cuando se cumplen **todas** estas condiciones:

- Se leyó al menos una pregunta (nunca envía un intento `0/0`).
- El bucle recorrió el cuestionario **completo hasta el final** (`completed_quiz == True`).
- No hubo cancelación, ni vencimiento de `--exam-timeout-ms`, ni aborto/error irrecuperable (`partial == False` y `aborted_error is None`).
- No se pasó `--no-submit` (`leave_open == False`).
- No quedó retenido por preguntas `E_LEFT_TO_OWNER` con `leave_held_open=True`.

Si cualquiera no se cumple, el motor **deja el intento abierto en Moodle** (`left_open=True`, `execution_status=partially_completed`) conservando todas las respuestas ya guardadas.

### Parámetros de tiempo (`QuizTimer`, reloj monotónico)

| Parámetro | Qué hace realmente | Valor por defecto en `ponki quiz run` |
|---|---|---|
| `--question-timeout-ms` | Corte máximo por **una pregunta**. Con `response_mode: immediate` no espera si el modelo contesta antes. | `15 000 ms` (para agentes en sandbox como `antigravity` u `opencode`, subir a `45 000`–`120 000 ms`). |
| `--exam-timeout-ms` | Tope global opcional del proceso local. Si vence a mitad de un examen, **detiene el bucle y deja el intento abierto sin enviarlo**. | `14 400 000 ms` (4 h) en ejecuciones locales salvo configuración explícita. |
| Reloj de Moodle (`remaining_ms`) | Leído en cada pregunta; el presupuesto nunca supera el reloj real de Moodle menos la reserva de envío. | Automático si el cuestionario tiene límite. |
| `--min-duration-minutes` | **Opcional.** Si termina todas las preguntas antes de ese tiempo, espera en `summary.php` (cancelable con `Ctrl+C`, respetando el reloj de Moodle con 15 s de margen) antes de enviar. Si tarda más, **nunca corta**. | Desactivado (`None`). |
| `--no-submit` | Responde y guarda todas las preguntas hasta `summary.php`, y **nunca envía** el intento. | Desactivado (`--submit` por defecto). |

---

## 11. Máquina de estados, calificación diferida y persistencia

```mermaid
stateDiagram-v2
    state "Ejecución (execution_status)" as EXEC {
        [*] --> running
        running --> completed: Todas las preguntas + envío OK
        running --> partially_completed: --no-submit / timeout global / E_LEFT_TO_OWNER
        running --> cancelled: Cancelación / Ctrl+C
        running --> failed: Error de red, sesión o 0 preguntas
    }

    state "Evaluación (evaluation_status)" as EVAL {
        [*] --> pending: Intento abierto o sin calificar
        pending --> graded: review.php muestra calificación completa
        pending --> partially_graded: Preguntas manuales pendientes
        pending --> unavailable: Revisión aún oculta en Moodle
        unavailable --> graded: sync-grades (0 tokens IA)
        partially_graded --> graded: sync-grades (0 tokens IA)
    }
```

### Esquema SQLite WAL (`~/.local/share/ponki/quizzes/quizzes.db`)

```mermaid
erDiagram
    local_runs ||--o{ local_questions : "contiene"
    local_runs ||--o{ local_results : "registra"

    local_runs {
        TEXT run_id PK
        TEXT target_slug
        TEXT quiz_id
        TEXT mode
        TEXT engine
        TEXT provider
        TEXT model
        TEXT moodle_attempt_id
        TEXT config_json
        TEXT execution_status
        TEXT evaluation_status
        TEXT metrics_json
        TEXT evidence_dir
        TEXT error_message
        TEXT created_at
        TEXT updated_at
    }

    local_questions {
        TEXT run_id PK
        TEXT question_id PK
        TEXT question_key
        INTEGER question_index
        TEXT payload_json
    }

    local_results {
        TEXT run_id PK
        TEXT question_id PK
        INTEGER question_index
        TEXT payload_json
    }
```

- **Prohibición de lectura temprana (`E_EARLY_RESULTS_FORBIDDEN`):** `QuizController` impide consultar `review.php` mientras el intento esté abierto.
- **Sincronización posterior sin IA:** `ponki quiz sync-grades <RUN_ID> --local` consulta únicamente `review.php`, actualiza las notas y recalcula métricas con cero llamadas a modelos.
- **Evidencia y cola durable (`~/.local/share/ponki/quizzes/`):**
  - `quizzes.db` (SQLite WAL, `0600`): tiempos por fase (`extraction_ms`, `download_ms`, `processing_ms`, `prompt_build_ms`, `inference_ms`, `validation_ms`, `submission_ms`, `total_ms`), `mcp_calls`, tokens y notas.
  - `evidence/<run_id>/media/`: imágenes cacheadas por SHA-256.
  - `outbox.db`: cola durable para sincronizar con la API cuando el worker corre conectado (en modo local puro no falla ni bloquea sin API).

---

## 12. Guía rápida de uso aislado (CLI)

Todos estos comandos corren **sin Telegram, sin bot y sin API**. Para aislar archivos de prueba fuera de `~/.config/ponki` y `~/.local/share/ponki`, exporta `PONKI_CONFIG_DIR` y `PONKI_DATA_DIR`.

```bash
# 0. Instalar soporte de navegador (una vez) y revisar diagnóstico
uv sync --all-packages --extra browser
uv run ponki quiz doctor

# 1. Registrar una conexión Moodle solo en local (ejemplo SSO/2FA con navegador)
uv run ponki quiz connections add \
  --slug moodle-lab \
  --label "Moodle Lab" \
  --url https://moodle-lab.example.edu/campus \
  --auth-mode persistent_session \
  --default \
  --local-only

# 2. Iniciar sesión manualmente en ventana visible (guarda perfil 0700 y cookies 0600)
uv run ponki quiz connections login moodle-lab

# (Opcional) Configurar auto-relogin seguro en portales externos autorizados (sin 2FA/CAPTCHA)
uv run ponki quiz connections credentials moodle-lab \
  --username "mi_usuario" \
  --login-host "sso.example.edu"

# 3. Verificar sesión e inspeccionar un cuestionario SIN abrir intento ni llamar a la IA
uv run ponki quiz connections verify moodle-lab
uv run ponki quiz inspect \
  --url "https://moodle-lab.example.edu/campus/mod/quiz/view.php?id=42" \
  --engine persistent_browser

# 4. Ejecutar en local (con Chrome visible, sin corte de 10 min)
#    Opciones útiles: --no-submit | --min-duration-minutes 20 | --mode mcp
uv run ponki quiz run \
  --url "https://moodle-lab.example.edu/campus/mod/quiz/view.php?id=42" \
  --mode direct \
  --engine persistent_browser \
  --headed \
  --provider antigravity \
  --model gemini-4-neon-medium \
  --question-timeout-ms 45000

# 5. Reanudar un intento abierto desde una página concreta (0-indexada)
uv run ponki quiz run \
  --url "https://moodle-lab.example.edu/campus/mod/quiz/attempt.php?attempt=1001&cmid=42&page=10" \
  --mode direct \
  --engine persistent_browser \
  --headed \
  --provider antigravity \
  --model gemini-4-neon-medium \
  --question-timeout-ms 45000

# 6. Consultar ejecuciones, resultados, notas diferidas y exportar (aceptan prefijo de RUN_ID)
uv run ponki quiz status --local
uv run ponki quiz results <RUN_ID> --local
uv run ponki quiz sync-grades <RUN_ID> --local
uv run ponki quiz export <RUN_ID> --local --format json -o resultado.json
uv run ponki quiz practice list

# 7. Limpiar conexión de prueba cuando termines
uv run ponki quiz connections remove moodle-lab --delete-profile
```
