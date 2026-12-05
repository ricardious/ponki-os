# ADR-0020: Dates Announced in Class

## Estado

**Proposed** (2026-12-04). Corresponde al punto "Generar resúmenes y extraer tareas y fechas" de la Fase 5, que el propietario pidió priorizar. Implementado y probado con una clase real.

## Contexto

Los catedráticos anuncian en clase exámenes, tareas y entregas que muchas veces no están todavía en UEDi. Las alertas de ADR-0014 solo conocen UEDi. Las transcripciones ya están en la PC: de Drive (ADR-0018) y en vivo (ADR-0019).

## Decisión

### Extracción

- Un modelo (OpenCode, con la suscripción del propietario) lee la transcripción anonimizada y responde con una lista JSON. Cada elemento tiene tipo, descripción, fecha, hora opcional, minuto y una **cita literal**.
- El prompt incluye la fecha de la clase y un calendario de 28 días, para convertir bien "el lunes" o "la otra semana".
- Se descarta, con su motivo, todo elemento que:
  - no tenga el formato esperado;
  - tenga una cita que no aparece en la transcripción (ignorando mayúsculas y espacios);
  - tenga una fecha anterior a la clase o más de 150 días posterior.
- Si no se dijo la hora, se marca "sin hora" y se recuerda como si fuera a las 08:00.

### Uso

- `ponki classes dates N|live-…` muestra lo encontrado con su cita, y pide confirmación antes de enviar el texto y antes de agregar.
- `ponki classes live`, al terminar, extrae las fechas automáticamente, las agrega y las envía por Telegram con su número. Si alguna está mal: `ponki classes forget N`.
- `ponki classes announced` lista las fechas guardadas.
- Las fechas se guardan en `data/classes/notices.json` (0600), con números que no se reutilizan.
- Una misma fecha detectada dos veces (por ejemplo, en vivo y luego en la grabación) se actualiza y no se duplica. Se considera la misma si coinciden el curso, el tipo y el día.

### Integración

- Los recordatorios de 24 h y 3 h, el resumen diario, `/tareas`, `/resumen` y el contexto del bot con IA incluyen estas fechas como "Anunciado en clase", junto a las de UEDi.
- En el contexto del bot se indica que vienen de una transcripción y que pueden no estar en UEDi.

## Alternativas

- **Solo palabras clave, sin IA:** no convierte "el próximo jueves" en una fecha. Se mantiene para las alertas en vivo (ADR-0019).
- **Agregar sin cita comprobada:** un modelo puede inventar fechas. La cita literal se comprueba en código, como en las notas (ADR-0013).

## Consecuencias

- Una fecha bien citada todavía puede estar mal interpretada (el día exacto o la hora). Por eso se muestra la cita y existe `forget`.
- Si después la tarea aparece en UEDi, se verá dos veces: una de UEDi y otra "anunciada en clase". Unirlas automáticamente queda pendiente.
- Una llamada al modelo por clase.

## Validación

1. Pruebas:
   - nombre del curso desde el título;
   - calendario en el prompt;
   - citas inventadas y fechas fuera de rango descartadas;
   - fechas sin hora;
   - respuesta sin JSON;
   - clase sin fecha;
   - numeración, duplicados y `forget`;
   - recordatorios y resumen con fechas de clase;
   - contexto del bot y `/tareas`.
2. Real: la clase de SO2 del 2026-12-03 dio una actividad "para mañana" con su cita comprobada en el minuto 71.

## Referencias

[ADR-0013](0013-study-notes.md), [ADR-0014](0014-telegram-academic-alerts.md), [ADR-0015](0015-telegram-bot-with-ai.md), [ADR-0018](0018-class-transcripts-from-drive.md), [ADR-0019](0019-live-class-captions.md).
