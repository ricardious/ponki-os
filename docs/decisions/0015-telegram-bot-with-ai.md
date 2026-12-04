# ADR-0015: Telegram Bot with AI Answers

## Estado

**Accepted** por el propietario (2026-12-03): el bot debe poder contestar con IA. El propietario acepta el gasto de su suscripción por cada pregunta. Implementado (`ponki bot serve` y `ponki bot ask`).

## Contexto

ADR-0014 dejó el bot solo para enviar avisos. El propietario quiere preguntarle por Telegram cosas de sus cursos y dudas de estudio, y que le conteste una IA.

Los datos académicos están en la PC (ADR-0011). La IA se ejecuta ya en local, aislada, con `AgentRunner.run_local` (ADR-0013).

## Decisión

### Recepción

- La PC consulta Telegram con `getUpdates` en long polling y pide solo mensajes nuevos (`allowed_updates=["message"]`).
- No hay webhook ni servidor público: la nube no participa.
- Un servicio systemd de usuario mantiene el proceso vivo.

### Quién puede hablarle

- Solo se atienden los mensajes del chat privado del propietario: el chat y el remitente deben ser el `chat_id` configurado y el remitente no puede ser un bot.
- Lo demás (otras personas, grupos, ediciones) se ignora sin responder y sin gastar nada.
- Que alguien conozca el bot no le da acceso.

### Respuestas

| Mensaje | Respuesta | IA |
|---|---|---|
| `/tareas`, `/resumen` | Pendientes de 14 y 7 días, con el formato del resumen diario | No |
| `/olvidar`, `/ayuda`, `/start` | Borrar la conversación reciente, ayuda | No |
| Cualquier otro texto | OpenCode, con los datos de UEDi y la conversación reciente | Sí |

### Qué recibe la IA

Entre `<uedi>` y `</uedi>`, marcado como datos y no como instrucciones:
- Cursos y tareas con cierre entre 14 días atrás y 45 días adelante, más las tareas sin fecha que no se entregaron.
- Enunciados de lo pendiente, recortados a 800 caracteres.
- Otras actividades del tablero.
- Calificaciones, solo si la pregunta o la conversación hablan de notas.

Además:
- Antes de cada pregunta se vuelve a leer en UEDi el estado de las tareas que vencen en los próximos 7 días (como máximo 10), para no dar por pendiente una tarea ya entregada.
- La conversación guarda los últimos 6 intercambios en `data/telegram/bot.json` (0600).
- Los materiales (PDF) no se envían.

### Límites

- **Sin acciones:** la IA trabaja en un espacio vacío, de solo lectura y con red limitada a su proveedor. Ni la IA ni el bot pueden entregar, sincronizar ni cambiar nada. Si se pide una acción, el bot responde con el comando que el propietario debe ejecutar en su PC.
- **Un mensaje nunca autoriza nada**, conforme a ADR-0012 y PROJECT_SPEC §12.
- **Tamaños:** 2000 caracteres por pregunta, 3500 por respuesta y 300 s por llamada.
- **Tope de gasto:** 150 preguntas a la IA por día.
- **Mensajes viejos:** los que tienen más de 1 h (por ejemplo, con la PC apagada) no se contestan. Se avisa de cuántos se ignoraron.
- **Sin repeticiones:** el desplazamiento de `getUpdates` se guarda antes de responder. Si el proceso se cae a mitad, la pregunta se pierde, pero nunca se paga dos veces.
- **Formato:** las respuestas van en texto plano, sin `parse_mode`.

## Alternativas

- **Webhook en Vercel:** respondería con la PC apagada, pero tendría que llevar los datos académicos y la IA a la nube, lo que ADR-0011 descarta.
- **IA por API de pago:** el propietario ya tiene una suscripción a OpenCode. Se evita así un servicio de pago adicional.
- **Darle herramientas a la IA** (sincronizar, descargar, entregar): descartado. Una respuesta equivocada no debe poder convertirse en una acción.

## Consecuencias

- El proveedor de OpenCode y Telegram reciben nombres de cursos y tareas, fechas, estados, enunciados de lo pendiente y, cuando se pregunta por ellas, las calificaciones. El propietario lo aceptó al pedir acceso completo.
- Con la PC apagada el bot no contesta.
- Si se filtra el token del bot, alguien podría leer las preguntas que aún no se han recogido o enviar mensajes al chat. No podría hacerse pasar por el propietario ante PonkiOS, porque se comprueba el remitente. El token se revoca con `/revoke` en @BotFather.

## Validación

1. Pruebas con un Telegram y una IA simulados:
   - desconocidos y grupos ignorados;
   - desplazamiento sin repeticiones;
   - comandos sin IA;
   - mensajes viejos;
   - historial limitado y borrable;
   - fallo de la IA;
   - tope diario;
   - mensajes largos o que no son texto;
   - notas solo cuando se preguntan;
   - estado en vivo y su fallo.
2. `ponki bot ask` con datos reales: una pregunta respondida por OpenCode en 18 s.
3. Conversación real por Telegram después de instalar el servicio.

## Referencias

[ADR-0011](0011-academic-access-and-data.md), [ADR-0013](0013-study-notes.md), [ADR-0014](0014-telegram-academic-alerts.md), [getUpdates](https://core.telegram.org/bots/api#getupdates).
