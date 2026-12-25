# ADR-0034: Automatic Notes and Entering Scheduled Classes

## Estado

**Accepted** por el propietario (2026-12-24). Probado con páginas y servicios simulados; **falta probarlo en una reunión real de Meet**. Cambia dos puntos de decisiones anteriores: la extensión de [ADR-0019](0019-live-class-captions.md) no entraba a reuniones, y los apuntes de [ADR-0033](0033-automatic-class-recordings.md) requerían un botón.

## Contexto

Muchas grabaciones llegan sin transcripción (evidencia 0011). Los subtítulos en vivo sí están disponibles, pero exigían que el propietario entrara y activara todo a mano. UEDi no trae los enlaces de Meet, pero el calendario institucional del propietario sí tiene sus clases.

## Decisión

### Apuntes automáticos

1. Cada clase nueva, en vivo o de Drive, queda en cola y el bot genera sus apuntes para Obsidian sin preguntar. Es la autorización general del propietario para enviar la transcripción anonimizada a su proveedor de IA.
2. De una en una, solo si el bot está libre y dentro del límite diario. Si se alcanza, esperan al día siguiente.
3. Una clase escuchada en vivo no repite apuntes cuando aparece su grabación.
4. `/apuntes auto no` vuelve al modo con botón. El resumen y las fechas de Drive siguen siendo con botón.

### Entrar a clase

1. **Horario desde Google Calendar**, con su dirección secreta iCal, de solo lectura. Se pega una vez en la PC (`ponki classes calendar`), se guarda con permisos `0600` y no aparece en mensajes, errores ni respaldos. Se lee cada media hora.
   - Solo cuentan los eventos con Meet que coinciden con un curso activo y su sección. Antes de comparar se reparan las tildes y eñes dañadas que llegan de algunos calendarios (`SecciÃ³n`, `DISE\O`). Se guarda curso, hora y código de la reunión; ni descripciones ni invitados.
   - Se respetan las clases movidas, canceladas o rechazadas. Si Google no responde, sirve la última lectura (8 días) y se avisa tras un día.
   - `/horario` agrega a mano las que no estén allí. Solo se aceptan enlaces de `meet.google.com`.
2. `ponki-classes-attend.timer` revisa el horario cada 5 min. Avisa por Telegram con el botón **No entrar hoy**, abre el enlace en el navegador del propietario y entra un minuto antes.
3. La extensión solo entra a la reunión que le indica el receptor local, que exige su token. Una página web no puede hacerla entrar a otra.
4. **Micrófono y cámara siempre apagados,** con dos barreras:
   - Antes de entrar, la extensión hace que el navegador niegue a Meet el micrófono y la cámara (`contentSettings`) y comprueba que quedó bloqueado. Si no, no entra y avisa. Ningún botón de la página puede saltárselo.
   - Durante la clase apaga cada 3 s los botones de Meet que aparezcan encendidos, aunque PonkiOS se haya detenido.
   - El bloqueo se quita al salir, al cerrar la pestaña o al reiniciar el navegador. Mientras dura afecta a todo Meet en ese navegador: para hablar hay que salir de la clase con el botón de Telegram y volver a entrar.
5. **Chat de la clase:** abre el panel una vez y reenvía a Telegram, sin IA, los mensajes con enlaces nuevos y los que mencionan exámenes, tareas o fechas. El resto se descarta. No muestra quién escribió, no abre los enlaces y no escribe en el chat. Lo reenviado se guarda en la transcripción. Solo se ve lo escrito después de entrar, y no se descarga el archivo de chat bloqueado de Drive (ADR-0018).
6. Activa los subtítulos y sigue la clase como ADR-0019, sin los resúmenes cada 10 min: avisos por palabras clave, resumen final, fechas y apuntes.
7. Sale al terminar el horario más 10 min, tras 20 min sin subtítulos o con el botón **Salir de la clase**. Si el propietario entró por su cuenta, no lo saca.
8. **No actúa por el propietario:** no habla, no escribe en el chat y no responde asistencia ni preguntas.

### Repositorio propio

La extensión vive en [ponki-meet](https://github.com/ricardious/ponki-meet), como Ponki Atlas, porque Meet cambia a otro ritmo que PonkiOS. `./install.sh --meet` la clona en `~/ponki-meet` y `--update` la mantiene al día.

### Conexión guiada

`ponki classes setup` abre en el navegador una página de `127.0.0.1` que existe solo mientras corre el comando. Indica cómo cargar la extensión, la detecta y la conecta con un clic, y permite probarla con una reunión propia.

- La dirección lleva en el fragmento un secreto que cambia en cada ejecución. La extensión lo presenta y recibe el token del receptor; la página no puede leerlo, porque el servidor solo se lo da a un origen `chrome-extension://`.
- La extensión solo se conecta con un clic real del propietario en `http://127.0.0.1/ponki-meet`.
- El navegador no permite instalar la extensión por programa: ese paso sigue siendo manual.
- La dirección secreta del calendario se sigue pegando solo en la terminal.

## Alternativas

- **Un bot con Playwright y la cuenta de la universidad:** habría que guardar otra sesión, y Google suele bloquear los navegadores automatizados.
- **API de Google Calendar:** exige un cliente OAuth propio y la universidad puede bloquearlo.
- **Una biblioteca de iCal:** las clases solo usan reglas semanales o diarias. Los eventos mensuales o anuales se ignoran.

## Consecuencias

- El propietario aparece como conectado aunque no esté frente a la PC. Debe usarlo conforme a las reglas de cada curso; no sustituye su asistencia.
- Necesita la PC encendida, la sesión gráfica abierta, el navegador con la cuenta correcta y la extensión 0.3.0 o posterior.
- Si Meet cambia sus botones, la entrada falla y se avisa por Telegram.
- Cada clase usa al menos una llamada de IA para los apuntes. Las que se siguen en vivo usan dos más, para el resumen y las fechas.

## Validación

- `test_class_calendar.py`, `test_class_attend.py`, `test_live.py`, `test_bot.py` y las pruebas de [ponki-meet](https://github.com/ricardious/ponki-meet) (reglas de la extensión y del bloqueo).
- Brave real con perfil temporal y una página que imita a Meet (2026-12-24): con el permiso ya concedido, la entrada corta el micrófono y la cámara abiertos, y pedirlos de nuevo da `NotAllowedError`. Un botón encendido vuelve a apagarse en menos de 4 s. Al salir, el permiso vuelve. Los subtítulos llegaron al receptor.
- Las pruebas de la extensión cubren la lectura del chat, con una estructura supuesta: falta comprobarla en Meet.
- `test_class_setup.py` y Brave real con perfil temporal: detección, conexión, rechazo de un clic simulado por la página y de enlaces que no son de Meet.
- **Pendiente:** el calendario real del propietario, una reunión de prueba propia y después una clase real.
