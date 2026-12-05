# ADR-0021: Long Classes in Parts and Reasoning Effort

## Estado

**Proposed** (2026-12-04). El propietario pidió que las notas de clases largas no se corten, una nota de resumen por minuto y notas también de las clases en vivo.

## Contexto

La primera vez que se generaron notas de una clase de 111 min (evidencia 0011), la respuesta se cortó y solo se conservaron 3 preguntas. Al repetirlo en partes, una parte usó **32 000 tokens de razonamiento y 0 de respuesta**. Ese es el límite de salida que OpenCode aplica por defecto, y el modelo configurado razona sin límite si no se le indica un esfuerzo.

## Decisión

### Clases largas por partes

- Una clase de más de 60 min (6 tramos de 10 min) se divide en partes iguales y se hace una llamada por parte. Se confirma una sola vez antes de enviar.
- Cada parte pide menos que una clase completa: 6 conceptos, 3 ejercicios y 7 preguntas.
- Las respuestas se guardan por parte (`--reuse` sirve igual). Los números de página se trasladan a la clase completa y los conceptos repetidos entre partes se unen en una sola nota.
- Cada parte recibe los conceptos de las anteriores para usar los mismos nombres.
- Las notas ya generadas de una clase completa siguen funcionando con `--reuse` y `--practice`.

### Resumen por minuto

- En las transcripciones se pide primero `timeline`: una o dos frases por tramo.
- La nota "Fuente" de la clase muestra un "Resumen por minuto", que se conserva en las rondas de práctica.

### Clases en vivo

- `ponki notes class CURSO live-AAAAMMDD-HHMM` usa la transcripción guardada por `ponki classes live` (ADR-0019).

### Esfuerzo de razonamiento

- `ponki agent configure-opencode` acepta `--variant`, por ejemplo `low`. Se pasa como `opencode run --variant`.
- Es opcional: sin `--variant` todo se comporta como antes.
- Se valida como una palabra en minúsculas y nunca viene de la API.

## Alternativas

- **Subir el límite de salida de OpenCode:** el modelo seguiría razonando hasta agotarlo y cada llamada costaría más.
- **Pedir menos en una sola llamada:** no resuelve el razonamiento sin límite en clases largas.

## Consecuencias

- Una clase de 2 h cuesta 2 llamadas en vez de 1.
- Con `low`, el modelo razona menos. Las citas se siguen comprobando en código, pero las explicaciones hay que revisarlas como siempre.

## Validación

1. Pruebas:
   - división solo de clases largas;
   - clase de 125 min en 3 partes con una sola confirmación;
   - páginas trasladadas y conceptos unidos;
   - resumen por minuto conservado en la práctica;
   - `--reuse`;
   - clase en vivo desconocida;
   - `--variant` en `argv` y su validación.
2. Real: la clase de SO2 del 2026-12-03, en 2 partes con `low`. Cada parte terminó completa (unos 25 000 tokens de salida), con 68 citas encontradas y 2 no encontradas, 14 preguntas y un resumen de los 12 tramos.

## Referencias

[ADR-0013](0013-study-notes.md), [ADR-0018](0018-class-transcripts-from-drive.md), [ADR-0019](0019-live-class-captions.md), [evidencia 0011](../evidence/0011-class-transcripts.md).
