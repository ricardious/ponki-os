# ADR-0030: Untrusted Text and Prompt Injection

## Estado

**Accepted** por el propietario (2026-12-24). Implementado con pruebas automatizadas; pendiente de uso real.

## Contexto

Los modelos leen texto que el propietario no escribió: enunciados, PDF, imágenes, subtítulos. Ese texto puede intentar darles órdenes. Los prompts lo separaban con etiquetas fijas como `<uedi>`, pero un enunciado que incluyera `</uedi>` podía cerrar la zona de datos.

## Decisión

Ningún filtro hace inmune a un modelo. La garantía es que su respuesta no ejecuta nada: agentes aislados, sin credenciales (ADR-0009), y comandos deterministas (ADR-0016). Encima de eso:

1. **Límites que no se pueden cerrar** (`untrusted.fence`): se neutralizan las etiquetas falsificadas, incluidas las de ancho completo, y se quitan los caracteres invisibles. Se usa en chat, tareas, cuestionarios, clases y notas.
2. **Freno a lo desatendido:** si el material de una tarea contiene texto dirigido a una IA, el respaldo automático no genera, no guarda en Moodle y no entrega. Avisa al propietario. En los borradores manuales y el chat se muestra el fragmento.
3. **Enlaces inertes:** los enlaces de las respuestas de la IA se muestran como texto, para que no se pueda abrir con un toque una página falsa o una URL con datos del propietario.
4. **Texto oculto:** se avisa del texto que una persona no ve y el modelo sí. En PDF se compara cada palabra con la página renderizada, porque la letra blanca es normal sobre fondos oscuros. En HTML y Word se miran color, tamaño y visibilidad.
5. **Revisión del borrador:** se detiene si el borrador se declara a sí mismo anulado (título, primeras líneas, última línea o nombre de archivo) o hecho por una IA. Esas palabras como tema del trabajo no cuentan.
6. **Peticiones raras:** la revisión independiente que ya se hace de cada borrador también cita lo que la consigna pida sin sentido académico (un guion en el título, una palabra ajena). Juzga el propósito, no palabras fijas, y no gasta otra llamada. Si la revisión no responde a esto, se considera inválida.

En lo manual, la revisión aconseja y no veta: `/hacer` conserva el borrador y muestra los motivos, porque descartarlo por un error del revisor impidió una entrega real. El revisor recibe una descripción del PDF maquetado (carátula, tablas y diagramas dibujados), sin los datos personales.

7. **Cuestionarios:** si la descripción tiene texto oculto o dirigido a una IA, el respaldo no abre el intento y avisa. Si es una pregunta, no se envía al modelo y queda en blanco para el propietario. El intento se deja abierto cuando UEDi lo entrega solo al acabar el tiempo; si no, se envía con esa pregunta en blanco, porque abierto se perdería.

Los puntos 4, 5 y 6 frenan lo desatendido igual que el 2 y solo avisan en lo manual. Si un archivo no se puede comprobar, se dice; no se da por limpio.

El aviso muestra el fragmento y pide leer la consigna original. No lo elimina del prompt ni intenta esquivarlo.

## Alternativas

- **Buscar palabras como «anulado» en la consigna:** aparecen en tareas normales; el propietario lo descartó.
- **Otro modelo como filtro:** consume cuota y también es vulnerable.
- **Borrar las frases sospechosas:** altera la consigna y da una seguridad falsa.

## Consecuencias

- La detección usa patrones: habrá falsos positivos (se resuelven con `/hacer`) y negativos.
- El punto 6 depende del criterio de un modelo que también lee la trampa: puede fallar o equivocarse. Hay que leer el borrador.
- En Word no se juzga el color dentro de tablas con estilo ni de formas, porque su fondo se define aparte. En HTML tampoco sobre imágenes.
- Una declaración de uso de IA que pida el docente también detiene el respaldo. No se borra ni se oculta: decide el propietario.
- No se revisa el texto que solo aparece en una imagen si no hay OCR. Un PDF escaneado leído con OCR sirve para avisar y para `/hacer`, nunca para el respaldo automático.
- En los cuestionarios no se revisan peticiones raras (punto 6): no hay tiempo para otra llamada.

## Validación

`test_untrusted.py`, `test_hidden_text.py`, `test_bot.py`, `test_autoquiz.py`, `test_quiz_engine_and_mcp.py` y `test_academic_autosubmit.py`: etiquetas falsificadas, frases hostiles y normales, enlaces y una tarea hostil que no llega a Moodle.

El punto 6 se probó el 2026-12-24 con el agente real y 10 consignas inventadas (5 con trampa y 5 normales): 10 aciertos. Es una muestra pequeña y varias trampas se parecen a los ejemplos de las instrucciones.
