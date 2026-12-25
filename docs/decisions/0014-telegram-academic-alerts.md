# ADR-0014: Telegram Academic Alerts

## Estado

**Accepted** por el propietario (2026-12-03): alertas con detalle (opción A). Implementado (`ponki academic sync --notify` y `ponki academic alerts`).

## Contexto

PROJECT_SPEC §1 y §12 piden notificaciones por Telegram, y que la nube las envíe. Pero, según ADR-0011, los datos académicos se quedan en la PC y no llegan a Neon. Para que la nube avisara habría que llevarlos allí.

El propietario eligió mensajes con detalle (curso, tarea y fecha), aunque eso hace que Telegram reciba esos datos. Los comandos interactivos del bot y las aprobaciones por Telegram quedan para más adelante.

## Decisión

### Quién envía

La PC envía los mensajes con la API de bots de Telegram (`sendMessage`), y la nube no participa. Con la PC apagada no hay avisos. Es la misma limitación que tiene la sincronización.

### Configuración

Vive fuera del repositorio, en `~/.config/ponki/`, con permiso 0600:
- `telegram.token`: el token del bot.
- `telegram.json`: `{"chat_id": N}`, un único chat.

Si alguno de los dos archivos es legible por otros usuarios, PonkiOS se niega a enviar.

El token va dentro de la URL de la API de Telegram. Por eso nunca aparece en los errores, y el registro de `httpx` se mantiene en `WARNING`.

### Qué se envía

| Mensaje | Cuándo | Origen |
|---|---|---|
| Cambios | Tras cada `sync --notify` con cambios o avisos | `describe_changes`. Si el envío falla, la sincronización se conserva |
| Recordatorio | Una vez en las 24 h previas y otra en las 3 h previas al cierre | Tareas sin entregar y otras actividades del tablero (cuestionarios, foros, materiales) |
| Resumen | Una vez al día, a partir de las 7:00 | Lo pendiente de los próximos 7 días; avisa si los datos tienen más de 13 h |

- Antes de recordar una tarea, PonkiOS vuelve a leer en UEDi su estado de entrega. Si ya está entregada, no se avisa. Si UEDi no responde, se avisa igual e indicándolo.
- Si la fecha de cierre cambia, se vuelve a avisar.
- El registro de avisos enviados está en `data/academic/alerts.json` (0600). Solo se actualiza cuando Telegram confirma el envío.
- Entre las 0:00 y las 7:00, los mensajes llegan sin sonido.
- Los mensajes son texto plano: sin `parse_mode` y sin vista previa de enlaces. Así, un nombre que venga de Moodle no puede añadir formato ni enlaces.
- Cada mensaje lleva como máximo 30 líneas de detalle.

### Programación

En la PC, con temporizadores systemd de usuario:
- `ponki-academic-sync`: cada 6 h, con `--notify`. Si falla, reintenta a los 10 min, hasta 4 veces cada 2 h.
- `ponki-academic-alerts`: cada 30 min, con `Persistent=true`.

### Fuera del alcance

- Recibir mensajes y comandos.
- Aprobar entregas desde Telegram.
- Grupos.
- WhatsApp.

Un mensaje de Telegram nunca autoriza nada.

## Alternativas

- **Enviar desde la nube:** los avisos funcionarían con la PC apagada, pero habría que llevar a Neon los datos académicos, lo que ADR-0011 descarta. Se reconsiderará si el propietario lo decide.
- **Avisos sin detalle** («tienes 2 tareas que vencen hoy»): Telegram no recibiría datos académicos, pero los avisos serían poco útiles. El propietario lo descartó.
- **Recordar solo con la copia local:** con la sincronización cada 6 h, podría avisar de tareas ya entregadas.

## Consecuencias

- Telegram recibe nombres de cursos y tareas, y fechas. No recibe notas, materiales ni enunciados. En los cambios sí aparece el nombre de una calificación actualizada, pero no su valor.
- Si el token del bot se filtra, alguien podría enviar mensajes a ese chat, pero no leer UEDi ni actuar sobre PonkiOS. Se revoca con `/revoke` en @BotFather.

## Validación

1. Pruebas con un Telegram y un Moodle simulados:
   - ventanas de 24 h y 3 h;
   - cambio de fecha;
   - tarea entregada después de la última sincronización;
   - UEDi caído;
   - resumen una vez al día;
   - error de Telegram sin registrar los avisos ni mostrar el token;
   - permisos de la configuración;
   - fallo del envío sin perder la sincronización.
2. `alerts --dry-run --summary` con los datos reales, sin enviar nada.
3. Primer envío real al chat del propietario.

## Referencias

[ADR-0011](0011-academic-access-and-data.md), [ADR-0012](0012-assignment-submissions.md), [API de bots de Telegram](https://core.telegram.org/bots/api#sendmessage).

## Ampliación (2026-12-24): tareas que solo puede hacer el propietario

PonkiOS prepara documentos. Si la consigna pide un repositorio, capturas, un video, un proyecto que funcione, presentarla en persona o hacerla a mano, `ponki academic alerts` lo avisa al verla y recuerda 3 días, 2 días, 24, 12, 6, 3 y 1 h antes, hasta que UEDi la muestre entregada.

- Cada consigna se lee una vez, sin IA, y otra vez si cambian el nombre o la descripción. Si falla la lectura, se reintenta en la siguiente ejecución.
- Una consigna sin texto suficiente, como una imagen, también se avisa: no se da por normal.
- Se usan patrones de texto. Un falso positivo solo añade avisos (`/silenciar ID`); un falso negativo se corrige con `/alertar ID`. `/alertas` muestra la lista.
- `/partes ID` muestra lo que lleva la entrega (el documento, lo que pide la consigna y lo que añada el propietario) para marcarlo. Los avisos nombran solo lo que falta. Marcar todo no entrega nada ni detiene los avisos: eso lo decide UEDi.
- El borrador desatendido no se genera para estas tareas. `/hacer` lo prepara e indica qué falta.
