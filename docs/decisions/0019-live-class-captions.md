# ADR-0019: Live Class from Meet Captions

## Estado

**Proposed** (2026-12-04). El propietario pidió seguir una clase en vivo y recibir lo más importante mientras ocurre. Implementado; falta probarlo en una clase real.

## Contexto

ADR-0018 resume las clases cuando la grabación ya está en Drive, horas después. El propietario quiere enterarse durante la clase de anuncios, tareas, fechas y lo que el catedrático explica.

Decisiones del propietario:

- Puede tomar notas de todas sus clases, sin pedir confirmación en cada una. Las clases son para aprender.
- No se guarda audio.
- Unas veces sigue la clase en la PC y otras en el teléfono. El modo en vivo solo funciona cuando la sigue en la PC.

Meet ya muestra subtítulos en vivo en el navegador del propietario. En la página, los subtítulos están en un `div` con `role=region` y `aria-label="Subtítulos"`, y Meet reescribe el texto de cada bloque mientras lo corrige. Esto se comprobó en una reunión de prueba del propietario, con un script de solo lectura en la consola.

## Decisión

### Captura: extensión en el navegador del propietario

- [Ponki Meet](https://github.com/ricardious/ponki-meet), antes en `apps/meet-captions`, es una extensión MV3 para Brave/Chromium que el propietario carga sin empaquetar.
- Lee los subtítulos que Meet ya muestra; el propietario tiene que activar CC.
- Cada 3 s envía los bloques que cambiaron al receptor local. Solo tiene permiso de host para `http://127.0.0.1/*`.
- No toca audio ni video y no pide permisos de micrófono. Desde [ADR-0034](0034-automatic-notes-and-class-attendance.md) también entra a las clases del horario del propietario.
- Si Meet cambia su página, la extensión deja de encontrar los subtítulos y hay que actualizar el selector. Se buscan por `role` y `aria-label`, no por clases ofuscadas.

### Receptor: `ponki classes live`

- Escucha solo en `127.0.0.1` (puerto 8765 por defecto).
- Para aceptar un envío exige:
  - `Host` local, contra DNS rebinding;
  - `Authorization: Bearer <token>`;
  - `Content-Type: application/json`;
  - un `Origin` de extensión, si viene.
- No responde a CORS, así que una página web no puede enviar subtítulos.
- El token se crea en `~/.config/ponki/live.token` (0600). El propietario lo copia una vez en las opciones de la extensión (`ponki classes token`).
- Cada bloque se identifica por la carga de página y su número, y se reemplaza con la versión más nueva. Si Meet recorta el inicio de un bloque largo, el texto se une por solapamiento.

### Qué llega a Telegram

1. **Alertas sin IA:** cuando un bloque deja de cambiar (8 s) y menciona examen, tarea, entrega, fecha, punteo u otras palabras así, se envía la frase. Como mucho, un mensaje cada 2 min; lo que llega entre medias se acumula.
2. **Resumen periódico** (cada 10 min, `--every`): el texto nuevo, anonimizado, va a OpenCode con la suscripción del propietario. Primero van los anuncios marcados con ⚠ y luego los conceptos. Si no hubo nada importante, el modelo responde `NADA` y no se envía nada. `--no-ai` desactiva los resúmenes.
3. **Resumen final** al terminar (Ctrl+C o 15 min sin subtítulos): pendientes, temas por minuto y preguntas para repasar.

### Datos

- Los nombres de los hablantes solo existen en memoria.
- El prompt, Telegram y lo que se guarda usan la anonimización de ADR-0018 («Catedrático», «Estudiante N», nombres dichos en voz alta).
- Al terminar se guarda la transcripción en `data/classes/transcripts/live-AAAAMMDD-HHMM.json` (0600), con el mismo formato que las clases de Drive.
- No se guarda audio ni video. Del chat, solo los mensajes con enlaces o avisos ([ADR-0034](0034-automatic-notes-and-class-attendance.md)).

## Alternativas

- **Grabar el audio y transcribir con whisper.cpp:** la PC (6 GB de RAM, sin GPU dedicada) va lenta y transcribe peor que Meet.
- **Playwright o un bot que entra a la reunión:** necesita iniciar sesión con la cuenta USAC, aparece como participante y el catedrático tiene que admitirlo.
- **Controlar el Brave del propietario por el puerto de depuración:** daría control total del navegador a cualquier proceso local.
- **Meet REST API o la transcripción de Google:** solo entrega los artefactos al organizador cuando termina la reunión.

## Consecuencias

- Solo funciona con la clase abierta en la PC, la extensión cargada, CC activado y `ponki classes live` corriendo.
- Cada resumen periódico es una llamada al modelo: unas 11 en una clase de 110 min, más la final.
- Los subtítulos en vivo tienen más errores que la transcripción de la grabación. Si después aparece la grabación, `ponki classes fetch` da una versión mejor.
- Los nombres dichos de forma parcial pueden quedar en el texto, como en ADR-0018.

## Validación

1. Pruebas:
   - unión de bloques corregidos y recortados;
   - anonimización;
   - recargas de página;
   - alertas una sola vez y con límite de frecuencia;
   - resumen solo del texto nuevo y `NADA`;
   - sin IA;
   - resumen final;
   - receptor: host, origen, token, tipo y cuerpo;
   - servidor real en loopback;
   - fin por inactividad;
   - token privado;
   - transcripción guardada sin nombres.
2. Prueba de extremo a extremo del comando con envíos locales: 204 con token, 401 sin token, 403 con otro `Host`, alerta emitida y transcripción anonimizada guardada.
3. **Pendiente:** primera clase real con la extensión en Brave.

## Referencias

[ADR-0011](0011-academic-access-and-data.md), [ADR-0014](0014-telegram-academic-alerts.md), [ADR-0015](0015-telegram-bot-with-ai.md), [ADR-0018](0018-class-transcripts-from-drive.md), [Chrome extensions: cross-origin requests](https://developer.chrome.com/docs/extensions/develop/concepts/network-requests).
