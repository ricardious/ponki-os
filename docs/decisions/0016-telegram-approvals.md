# ADR-0016: Approvals from Telegram

## Estado

**Accepted** por el propietario (2026-12-03), al pedir que se completara la Fase 4. Implementado. Todavía no se ha aprobado ningún trabajo real por Telegram. Ampliada por [ADR-0028](0028-auto-draft-and-deadline-fallback-submission.md) (2026-12-12) para permitir `/entregar` y `/cancelar` de borradores locales preautorizados.

## Contexto

La Fase 4 incluye "Aprobaciones autenticadas". PROJECT_SPEC §12 dice que "los mensajes externos no conceden privilegios ni autorizan entregas". También exige que las aprobaciones estén "asociadas a una acción y versión concretas".

Con ADR-0010, lo único que se aprueba hoy es el resultado de un trabajo de agente en `WAITING_APPROVAL`. Esa aprobación usa el token admin y queda ligada a `subject_sha256`. Aprobar no ejecuta nada: solo acepta un entregable.

## Decisión

### Qué se puede aprobar

- Solo resultados de trabajos de agente en `WAITING_APPROVAL`.
- **Las entregas de UEDi quedan fuera**: siguen siendo solo en la PC, con `ponki academic submit` (ADR-0012).
- Tampoco se puede aprobar ninguna otra acción externa.

### Cómo llega el aviso

- Cuando el worker termina un trabajo y la API responde `WAITING_APPROVAL`, el worker deja su identificador en `data/telegram/approvals/` (0600).
- El bot revisa esa carpeta en cada ciclo, consulta el trabajo y sus artefactos, y envía:
  - el resumen;
  - los archivos, indicando si la copia local coincide;
  - un código de 8 caracteres, que son el comienzo de `result_sha256`.
- No hay consultas periódicas a la API: Neon solo despierta cuando hay algo que anunciar o cuando el propietario pregunta.
- Si la API no responde, el aviso queda en la carpeta para el siguiente ciclo.

### Cómo se decide

- `/aprobar CÓDIGO`, `/rechazar CÓDIGO` y `/pendientes`. `/pendientes` pide a la API la lista y asigna un código a cada resultado.
- Los comandos se analizan en código, de forma determinista. La IA de ADR-0015 nunca decide, y su respuesta nunca se interpreta como un comando.
- Antes de decidir, el bot vuelve a leer el trabajo. Solo envía la decisión si:
  - el trabajo sigue en `WAITING_APPROVAL`;
  - su `result_sha256` es el mismo que se mostró con ese código.
- La API vuelve a comprobarlo (409 si no coincide).
- Cada código sirve una sola vez y caduca a los 7 días.
- La nota de la decisión es "Telegram".

### Autenticación

- El remitente y el chat tienen que ser el `chat_id` del propietario, en chat privado (ADR-0015). Telegram autentica al remitente.
- Un código ligado a la versión confirma que el propietario vio ese resultado concreto.
- Los mensajes de más de 1 h no se procesan.

### Token admin

- El bot lee el token admin de `~/.config/ponki/admin.token` (0600).
- Si ese archivo no existe, las aprobaciones por Telegram están desactivadas y el resto del bot funciona igual.
- No se usa `cloud.env`, para que el bot no reciba cadenas de conexión a la base de datos.

## Alternativas

- **Botones de Telegram** (`callback_query`): son más cómodos, pero un toque accidental aprobaría. Se reconsiderará más adelante.
- **Consultar la API cada pocos minutos:** despertaría a Neon todo el día. Lo descarta ADR-0008.
- **Un token solo para aprobar:** sería un privilegio menor que el admin, pero exige cambiar la API y desplegarla. Queda pendiente.

## Consecuencias

- La PC guarda el token admin en un segundo archivo. Si se compromete la cuenta del propietario en la PC, ya estaba expuesto todo de todos modos.
- Si alguien controla la cuenta de Telegram del propietario, puede aceptar o rechazar resultados de agentes, pero nada más: ni entregar ni ejecutar. Se corta borrando `admin.token`.

## Validación

1. Pruebas con un Telegram y una API simulados:
   - anuncio desde el worker;
   - aprobación de la versión exacta;
   - código usado y código desconocido;
   - resultado cambiado;
   - remitente ajeno;
   - la IA no participa;
   - API caída;
   - aprobaciones desactivadas;
   - el aviso del worker no afecta a su bucle.
2. Primera aprobación real cuando haya un trabajo de agente en `WAITING_APPROVAL`.

## Referencias

[ADR-0008](0008-vercel-hosting-and-eco-polling.md), [ADR-0010](0010-agent-jobs-approvals-artifacts.md), [ADR-0012](0012-assignment-submissions.md), [ADR-0015](0015-telegram-bot-with-ai.md).
