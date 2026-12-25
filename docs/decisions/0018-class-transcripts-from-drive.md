# ADR-0018: Class Transcripts from Drive

## Estado

**Accepted** por el propietario (2026-12-04): resúmenes de las clases grabadas en Meet a partir de su transcripción, usando su cuenta institucional. Implementado (`ponki classes` y `ponki notes class`).

## Contexto

Las clases se dan por Meet y los catedráticos comparten las grabaciones en Drive. Las grabaciones y transcripciones se guardan en el Drive de quien organiza la reunión, así que al propietario solo le llegan como "compartido conmigo". La [evidencia 0011](../evidence/0011-class-transcripts.md) muestra que cada MP4 trae dentro la transcripción de Meet.

ADR-0013 ya convierte apuntes en notas de estudio enlazadas y con citas comprobadas.

## Decisión

### Acceso a Drive

- **rclone**, con un remoto `usac` en `~/.config/ponki/rclone.conf` (0600) y `scope=drive.readonly`.
- El propietario lo autoriza en su navegador. PonkiOS no lee el token: comprueba los permisos del archivo y que el alcance sea de solo lectura, y solo ejecuta `lsjson --drive-shared-with-me` y `backend copyid`.
- Si quien compartió un archivo deshabilitó la descarga, PonkiOS lo dice y no intenta eludirlo (AGENTS.md).
- **Pendiente:** el `client_id` compartido de rclone se retira durante 2026. Hay que crear un cliente OAuth propio (Desktop, publicado para evitar que caduque a los 7 días) y cambiarlo con `rclone config update`. Si la USAC bloquea apps no verificadas, se documentará y se pasará a descarga manual.

> **Ampliada por [ADR-0033](0033-automatic-class-recordings.md) (2026-12-24):** se lee solo el texto con `rclone serve http` en un socket privado, y las clases nuevas se detectan solas. La descarga completa queda como respaldo de `ponki classes fetch`. Los apuntes automáticos son una autorización general del propietario ([ADR-0034](0034-automatic-notes-and-class-attendance.md)).

### Transcripción

1. Descargar la grabación a `data/classes/downloads` (0700).
2. Extraer la pista de subtítulos con ffmpeg.
3. **Borrar el video.** Se borran también las descargas interrumpidas.
4. Antes de guardar nada, anonimizar a los hablantes:
   - quien más habla pasa a ser «Catedrático»;
   - los demás, «Estudiante N»;
   - sus nombres completos dichos en voz alta también se reemplazan.
5. Guardar la transcripción en `data/classes/transcripts/<id>.json` (0600). Los nombres originales no se guardan (ADR-0011).

Si una grabación no tiene transcripción, el comando lo indica. La transcripción local con whisper.cpp queda como alternativa futura, porque la PC es lenta para eso.

### Notas

- `ponki notes class CURSO N` reutiliza ADR-0013.
- Cada "página" es un tramo de 10 minutos, y las citas apuntan a `min 10–20`.
- El prompt avisa de que la transcripción es automática, con errores y muletillas: las citas tienen que ser literales, pero las explicaciones se redactan bien. También pide priorizar lo que el catedrático explica o dice que entra en el examen.
- El texto anonimizado se envía al proveedor del agente elegido. Se avisa antes y hay que confirmarlo, como con los PDFs.

## Alternativas

- **API de Meet o Drive con un cliente propio ahora:** el alcance amplio de Drive es "restringido", lo que exige verificación o el aviso de app no verificada. Además, Meet solo da los artefactos al organizador. rclone resolvió la prueba sin crear nada; el cliente propio queda como paso siguiente.
- **Transcribir siempre con whisper.cpp:** más lento en esta PC y de peor calidad que la transcripción de Meet, que ya existe.
- **Usar el chat de la clase:** la descarga está deshabilitada; se respeta.

## Consecuencias

- Solo se pueden usar las grabaciones compartidas directamente y con descarga permitida.
- Las transcripciones contienen la voz del catedrático. Se guardan en local y el proveedor del agente recibe el texto anonimizado.
- Los nombres que se pronuncian de forma parcial (por ejemplo, solo un nombre de pila) pueden quedar en el texto.

## Validación

1. Pruebas:
   - SRT con continuaciones y CRLF;
   - anonimización, también de nombres dichos en voz alta;
   - tramos y citas;
   - nombres y fechas;
   - configuración privada y de solo lectura;
   - descarga deshabilitada;
   - MP4 real con y sin subtítulos (si hay ffmpeg);
   - el video se borra.
2. Real: `classes list` y `classes fetch` con una clase de SO2. 111 min y 9667 palabras guardadas, video borrado, sin nombres.
3. Primeras notas reales de una clase: 41 citas encontradas y 0 no encontradas (evidencia 0011).

## Referencias

[ADR-0011](0011-academic-access-and-data.md), [ADR-0013](0013-study-notes.md), [evidencia 0011](../evidence/0011-class-transcripts.md), [Meet REST API](https://developers.google.com/workspace/meet/api/guides/overview), [rclone Drive](https://rclone.org/drive/).
