# MoodleSolver — Procedencia y Auditoría (Upstream Provenance)

Este documento registra la incorporación auditada del código fuente del proyecto **MoodleSolver** dentro del motor de evaluación **PonkiOS Moodle AI Benchmark Engine**, conservando su licencia MIT original sin depender de `pip install moodlesolver` en producción.

## Metadatos de origen

- **URL original:** https://github.com/i-execute/MoodleSolver
- **Referencias PyPI:** https://pypi.org/project/moodlesolver/2.1.0/ · https://pypi.org/project/moodlesolver/2.4.9/
- **Commit exacto incorporado:** `236f99f1622a17a6315f07e51c26818ad3e0d2b5`
- **Versión upstream (`pyproject.toml`):** `2.4.9`
- **Licencia original:** MIT License — Copyright (c) 2026 i-execute (ver [LICENSE](LICENSE))
- **Fecha de incorporación:** 2026-12-06

## Estructura canónica analizada

El repositorio upstream contenía archivos duplicados más antiguos en la raíz (`client.py`, `quizapi.py`, `airunner.py`, etc.) y el paquete canónico más reciente dentro de `moodlesolver/`. Se auditó íntegramente el paquete canónico `moodlesolver/`.

## Archivos reutilizados y adaptados

| Archivo upstream (`moodlesolver/`) | Destino en PonkiOS (`workers/local/src/ponki_worker/`) | Adaptaciones realizadas |
|---|---|---|
| `errors.py` | `integrations/moodle/errors.py` | Conserva la taxonomía de códigos (`E_LOGIN`, `E_NO_ATTEMPT`, `E_NOTHING_CHECKED`, `E_NO_MATCH`, `E_NO_INPUT`, `E_NO_OPTION`, `E_NO_IMG`, `E_QUIZ_CLOSED`, `E_UNKNOWN_ACTION`) con clases tipadas, sanitización de mensajes y errores de autorización/evaluación diferida. |
| `client.py` | `integrations/moodle/client.py`, `integrations/moodle/transports/browser.py` | Migrado de `aiohttp` a `httpx`; reemplazado el acoplamiento exclusivo a Camofox por una interfaz `BrowserSession`/`MoodleTransport` con adaptadores Playwright, Chrome DevTools Protocol (CDP), Camofox sin evasión y REST HTTPX; eliminados `open('/tmp/...')`, esperas fijas excesivas y cadenas solo en ruso. |
| `quizapi.py`, `ctx.py`, `watcher.py` | `integrations/moodle/quiz.py`, `integrations/moodle/service.py`, `integrations/moodle/scripts/extract_question.js` | Extracción DOM agrupada en un solo script JS controlado por el Worker; soporte estructural español/inglés; recuperación de intentos y sesiones; validación de estado antes de contestar; separación estricta entre cierre del intento y lectura diferida de calificaciones. |
| `parse.py` | `integrations/moodle/parser.py` | Conserva el parseo de snapshots de accesibilidad (ES/EN) y lo amplía con parseo HTML estructural (BeautifulSoup4) para selección única, selección múltiple, verdadero/falso, texto, numérico, desplegables, emparejamiento, imágenes en enunciado y opciones, tablas y fórmulas (MathJax/MathML/LaTeX), generando identificadores estables SHA-256 frente a la aleatorización de Moodle. |
| `jsonapi.py` | `integrations/moodle/jsonapi.py` | Conserva el protocolo estructurado de comandos (`state`, `select`, `text`, `selects`, `confirm`, `resume`, `submit`) y el hashing de estado de pregunta, migrado de MD5 a SHA-256, sin URLs enmascaradas de CDN ni OCR implícito. |
| `vision.py` | `integrations/moodle/vision.py`, `multimodal/` | Conserva únicamente el soporte opcional de Tesseract OCR (opt-in explícito, desactivado por defecto, con soporte `spa+eng`). Reemplaza el manejo inseguro de archivos (`/tmp/ocr_*`, `tempfile.mktemp`) por caché SHA-256 aislada por intento, HTTPX con protección SSRF y validación Pillow con límite anti-decompression-bomb. |
| `mcp_server.py` | `integrations/moodle/mcp_server.py`, `integrations/moodle/ipc.py` | Reescrito sobre el SDK oficial `mcp` (`FastMCP`) delegando exclusivamente en `MoodleService` mediante puente IPC por Unix Domain Socket autenticado por ejecución. Elimina el estado global `_state = {}`, las herramientas peligrosas y añade respuestas multimodales (`TextContent` + `ImageContent`). |
| `airunner.py` | `benchmark/runner.py`, `benchmark/direct_runner.py`, `benchmark/mcp_runner.py`, `benchmark/browser_runner.py` | Reemplaza el bucle monolítico por `BenchmarkRunner` integrado en el dispatcher de PonkiOS con relojes monotónicos (`Deadline`), validación estricta sin selección aleatoria silenciosa, separación ejecución/evaluación y outbox SQLite durable. |

## Archivos upstream excluidos por auditoría de seguridad

| Archivo upstream | Motivo de exclusión |
|---|---|
| `moodlesolver/keypool.py` | Contiene presets de terceros no autorizados (`api.odirouter.ai`, `api.elisart.ru`) y lógica de rotación de múltiples claves para evadir límites de cuota (prohibido por requisitos de seguridad). |
| `moodlesolver/cdn.py` | Levanta un servidor HTTP sin autenticación en `0.0.0.0:8931` con `os.chdir()` y lectura de archivos locales por nombre. |
| `moodlesolver/aipreview.py` | Hardcodea el modelo desconocido `mimo-v2.6-flash-free`, ejecuta `opencode run` fuera de sandbox y usa `urllib.request` con `User-Agent: Mozilla/5.0` falsificado. |
| `moodlesolver/visionroute.py` | Probing implícito con fallback silencioso a OCR y `urllib.request` con `User-Agent` falsificado; reemplazado por declaraciones explícitas en `multimodal/capabilities.py`. |
| `moodlesolver/dbglog.py` | Reemplazado por el logging estructurado y redactado de `ponki_worker.logs`. |

## Dependencias eliminadas o añadidas

- **Eliminadas respecto a upstream:** `aiohttp` (sustituido por `httpx` ya presente en `ponki-worker`), `pix2tex` (pesada y no requerida por defecto), `pytesseract` (se invoca `tesseract` por subproceso seguro solo cuando se habilita OCR explícitamente).
- **Añadidas a `workers/local` (`ponki-worker`):**
  - `mcp>=1.9,<2` (SDK oficial de Model Context Protocol para Python).
  - `pillow>=11,<13` (validación y procesamiento seguro de imágenes con límite de píxeles).
  - `beautifulsoup4>=4.12,<5` (parseo estructural HTML de preguntas Moodle).
  - `openpyxl>=3.1,<4` (exportación nativa a Excel `.xlsx` de resultados y evidencias).
  - Extra opcional `browser`: `playwright>=1.50,<2` (adaptador de navegador persistente convencional).

## Riesgos identificados y mitigaciones

1. **Exposición de credenciales por MCP:** upstream aceptaba `connect(site, username, password, api_key)` desde el agente y guardaba estado en un diccionario global. **Mitigación:** las credenciales de laboratorio viven solo en `~/.config/ponki` (`0600`) en el Worker; el servidor MCP recibe solo un puente UDS acotado al intento autorizado.
2. **Escritura arbitraria en disco:** upstream permitía `download_resource(cmid, path)` y `debug_log` arbitrarios. **Mitigación:** herramientas eliminadas; los artefactos multimedia se guardan únicamente en directorios aislados por `run_id`/`attempt_id` con verificación de rutas.
3. **Selección silenciosa de respuestas erróneas:** upstream elegía la última opción en selects incompletos y hacía fallback silencioso a OCR. **Mitigación:** respuestas inválidas o incompletas se registran como `invalid` o `skipped`, nunca se adivinan.
4. **Inyección de JS y SSRF:** upstream interpolaba parámetros en JS y descargaba URLs sin validar. **Mitigación:** el Worker controla todos los scripts JS; las descargas validan esquema, host autorizado, redirecciones e IP destino.
5. **Dependencia del idioma ruso y esperas fijas:** upstream buscaba textos exclusivamente en ruso y usaba `asyncio.sleep(3..6)`. **Mitigación:** selectores estructurales Moodle con soporte español e inglés y esperas observables con timeouts explícitos.

## Instrucciones de actualización futura

1. Clonar upstream en un directorio temporal (`/tmp/moodlesolver-upstream`) y comparar `git diff 236f99f1622a17a6315f07e51c26818ad3e0d2b5..HEAD -- moodlesolver/`.
2. Auditar cualquier cambio en credenciales, red, subprocesos, selectores DOM o protocolo JSON antes de portar mejoras.
3. Portar únicamente cambios auditados a `workers/local/src/ponki_worker/integrations/moodle/` y añadir pruebas de regresión con fixtures HTML.
4. Actualizar el commit, la versión y la lista de modificaciones en este documento.
