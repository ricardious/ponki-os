# ADR-0026: Telegram Safe HTML Formatting and Mobile-First Messages

## Estado

**Accepted** por el propietario (2026-12-06). Actualiza únicamente la regla de texto plano sin `parse_mode` de [ADR-0014](0014-telegram-academic-alerts.md) y [ADR-0015](0015-telegram-bot-with-ai.md); el resto de las garantías de seguridad y alcance de ambos ADRs se mantienen intactos.

## Contexto

Con [ADR-0014](0014-telegram-academic-alerts.md) y [ADR-0015](0015-telegram-bot-with-ai.md), todos los mensajes a Telegram se enviaban como texto plano sin `parse_mode` para evitar que nombres o descripciones provenientes de Moodle pudieran inyectar formato o enlaces.

En el uso diario desde el teléfono, los mensajes resultaban difíciles de leer:

- Bloques largos sin jerarquía visual ni separación entre días, cursos o ítems.
- Cambios de UEDi en inglés técnico (`new or updated file`, `due date changed for`) repitiendo el nombre completo del curso en cada línea sin agrupar.
- Nombres extensos de cursos (código numérico, mayúsculas completas, `Sección X`) rompiendo líneas en pantalla angosta.
- Recordatorios sin distinción visual de urgencia (3 h frente a 24 h) y comandos de aprobación que había que reescribir manualmente.
- Respuestas de la IA mostrando sintaxis Markdown cruda (`**negritas**`, `### títulos`) cuando el modelo la incluía.

## Decisión

1. **HTML seguro en Telegram (`parse_mode="HTML"`):**
   - `TelegramSender.send(..., html=True)` envía mensajes con `parse_mode="HTML"` manteniendo `link_preview_options: {"is_disabled": True}` y el modo silencioso nocturno.
   - Todo contenido externo o no confiable (cursos, tareas, eventos, rutas de archivos, transcripciones, respuestas de agentes y errores) pasa obligatoriamente por `html.escape(..., quote=False)` a través de `Fmt` en `ponki_worker/telegram.py` antes de envolverse en etiquetas permitidas (`<b>`, `<i>`, `<code>`, `<pre>`, `<blockquote>`).
   - Las respuestas de la IA se escapan primero y luego se convierte únicamente un subconjunto mínimo y seguro de Markdown (`**negrita**`, `*cursiva*`, `` `código` ``, bloques ```` ``` ````, títulos `#`, viñetas `-`/`*`) a HTML balanceado o texto plano limpio.
   - `split_html()` divide mensajes largos (límite de 4000 caracteres) sin partir etiquetas ni entidades HTML, cerrando y reabriendo etiquetas abiertas entre fragmentos.
   - Las salidas locales de terminal (`--dry-run`, `ponki bot ask`, `ponki notes plan`) y del puente del dashboard (`dashboard.py`) siguen recibiendo texto plano limpio (`html=False`), sin etiquetas HTML crudas.

2. **Estructura orientada a lectura móvil en español:**
   - **Cambios de UEDi:** `collect_changes()` produce cambios estructurados y `format_changes()` los agrupa por curso en español con iconos claros, estados traducidos y fechas; nunca incluye valores de calificaciones (se conserva ADR-0014). La salida de consola `ponki academic sync` conserva su formato en inglés (`to_english()`).
   - **Recordatorios:** separación por bloques, indicador de urgencia (`🔴` ≤ 3 h, `🟡` ≤ 24 h), hora en `<code>` y fechas relativas (`Hoy`, `Mañana`).
   - **Resumen diario, `/tareas` y `/resumen`:** contador de pendientes, encabezados relativos por día (`Hoy · ...`, `Mañana · ...`), hora destacada y curso en segunda línea en cursiva.
   - **Plan semanal (`/plan`):** bloques separados por sección y curso con nombres limpios y horas en `<code>`.
   - **Bot, aprobaciones y clase en vivo:** ayuda agrupada con comandos clickeables, aprobaciones con identificador corto, tamaños legibles (`KB`/`MB`) y `/aprobar CÓDIGO` en `<code>` (copiable con un toque sin habilitar aprobación accidental por botón, conservando ADR-0016).

## Alternativas

- **Mantener texto plano puro y mejorar solo espaciado y redacción:** mejoraría algo la lectura, pero seguiría sin contraste visual (negritas/cursivas) ni comandos copiables con un toque.
- **Usar `MarkdownV2` de Telegram:** exige escapar 18 caracteres reservados (`_`, `*`, `[`, `]`, `(`, `)`, `~`, `` ` ``, `>`, `#`, `+`, `-`, `=`, `|`, `{`, `}`, `.`, `!`), lo que es mucho más propenso a errores `400 can't parse entities` con nombres de tareas y fórmulas matemáticas que el modo HTML (que solo requiere escapar `<`, `>` y `&`).
- **Activar botones inline (`callback_query`) para aprobaciones:** descartado por ahora por ADR-0016 para evitar aprobaciones accidentales de un toque.

## Consecuencias

- Mensajes sustancialmente más legibles y rápidos de escanear en el teléfono.
- Se mantiene intacta la protección contra inyección de formato o enlaces desde Moodle, transcripciones o agentes.
- Ningún cambio en base de datos, contratos cloud ni API de Vercel; el cambio vive completamente en `workers/local`.

## Validación

- Pruebas unitarias de escape anti-inyección HTML (`<b>`, `<a href=...>`, `&`, `<`), `split_html()` con etiquetas abiertas y entidades, `clean_course_name()`, `format_ai_reply()`, agrupación en español de cambios UEDi y cada plantilla (`alerts`, `summary`, `plan`, `bot`, `approvals`, `live`, `notices`).
- Verificación de ausencia de etiquetas HTML crudas en `--dry-run`, `ponki notes plan`, `ponki bot ask` y `dashboard.py`.
- Pendiente: valoración visual del propietario en Telegram real tras actualizar el servicio local.

## Referencias

[ADR-0014](0014-telegram-academic-alerts.md), [ADR-0015](0015-telegram-bot-with-ai.md), [ADR-0016](0016-telegram-approvals.md), [ADR-0019](0019-live-class-captions.md), [ADR-0023](0023-weekly-study-plan-and-dedupe.md), [Telegram Bot API — HTML style](https://core.telegram.org/bots/api#html-style).
