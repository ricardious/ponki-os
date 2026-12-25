# ADR-0033: Automatic Class Recordings

## Estado

**Accepted** por el propietario (2026-12-24). La lectura se probó con grabaciones reales; faltan los botones en Telegram y el temporizador en la PC de uso. Amplía [ADR-0018](0018-class-transcripts-from-drive.md).

## Contexto

Para usar una clase había que listarla y descargarla a mano, y el video entero (cientos de MiB) solo para leer su texto. Además, muchas grabaciones no traen transcripción y eso se sabía después de descargarlas.

## Decisión

1. **Leer solo el texto.** `rclone serve http` atiende en un socket Unix privado mientras dura la lectura. PonkiOS pide el índice del MP4 y los trozos de la pista de subtítulos, los coloca en un archivo disperso y ffmpeg lo lee igual que el video completo. Sigue siendo de solo lectura y sin acceso al token.
2. Si el archivo no se puede leer por partes, `ponki classes fetch` descarga el video como antes y lo borra. La revisión automática nunca lo descarga.
3. **`ponki classes watch`**, cada hora, busca grabaciones nuevas de los cursos activos y de su sección. Guarda la transcripción anonimizada sin IA y avisa por Telegram una sola vez. La primera vez mira 3 días atrás. Si una lectura falla, la repite hasta 3 veces y después lo dice.
4. **La IA solo con un botón** (los apuntes pasaron a ser automáticos en [ADR-0034](0034-automatic-notes-and-class-attendance.md))**:** Resumen, Apuntes o Buscar fechas. El mensaje avisa que usan cuota, así que tocar el botón es la confirmación que pide ADR-0018. Repetir un botón ya resuelto no gasta más.
5. **`/fechas ID`** muestra las fechas con su cita, y solo se agregan a los avisos con otro botón.
6. Una grabación sin transcripción se anuncia como tal.

## Alternativas

- **Transcripción del reproductor de Drive:** no se encontró una API documentada para descargarla.
- **Transcribir el audio en la PC:** exige descargar el video y es lento; queda como opción para las clases sin transcripción.

## Consecuencias

- Solo sirve cuando quien organiza la clase activa la transcripción de Meet.
- Depende del acceso de rclone a Drive. Su credencial compartida se retira durante 2026 (ADR-0018).

## Validación

- `test_class_watch.py`, `test_classes.py` y `test_bot.py`.
- [Evidencia 0011](../evidence/0011-class-transcripts.md#lectura-por-partes-2026-12-24).
