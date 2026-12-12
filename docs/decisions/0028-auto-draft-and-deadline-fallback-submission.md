# ADR-0028: Auto-Draft and Deadline Fallback Submission

## Estado

**Accepted** por el propietario (2026-12-12); implementada en `workers/local`, pendiente de prueba controlada en UEDi real. Amplía [ADR-0012](0012-assignment-submissions.md) y [ADR-0016](0016-telegram-approvals.md).

## Contexto

El propietario trabaja durante el día y en ocasiones se asignan tareas con ventanas cortas (1 a 2 horas) o tareas cuya fecha límite llega sin posibilidad de sentarse a la PC.

[ADR-0012](0012-assignment-submissions.md) exigía confirmación manual interactiva en la PC para toda entrega, y [ADR-0016](0016-telegram-approvals.md) excluía las entregas de UEDi de Telegram. El propietario autoriza cambiar esta decisión para que PonkiOS pueda:

1. detectar tareas próximas a vencer o de ventana corta;
2. generar un borrador localmente junto con una guía de aprendizaje para el propietario y enviarlo por Telegram para revisión; y
3. si el propietario no responde y faltan **10 minutos** para el cierre, entregar el borrador automáticamente como respaldo (sin subir la guía de estudio a Moodle).

## Decisión

### 1. Preautorización explícita y configuración local

La funcionalidad se habilita únicamente mediante configuración local explícita en `~/.config/ponki/auto_submit.json` (modo `0600`, desactivada por defecto hasta que el propietario la configure). Permite definir:

- activación global o por lista de cursos permitidos/excluidos;
- agente local (`codex` u `opencode`) y presupuesto máximo de tiempo por borrador;
- umbral de ventana corta (por defecto: plazo `≤ 120 min` tras `10 min` sin actividad) y margen general (por defecto: `≤ 60 min` antes del cierre);
- umbral de entrega automática de respaldo (por defecto: `T - 10 min` antes de `duedate`);
- aceptación automática de la declaración de autoría de Moodle (`requiresubmissionstatement`) incluida al habilitar la entrega de respaldo (`accept_submission_statement: true` por defecto cuando el propietario activa la preautorización, desactivable si desea bloquearlas);
- horario opcional de sondeo frecuente.

### 2. Reglas de disparo del borrador automático

Antes de generar un borrador se consulta la tarea **en vivo** en Moodle (`mod_assign_get_submission_status`), nunca únicamente la caché local. El borrador se dispara solo si la tarea no tiene entrega ni borrador del propietario y cumple alguna de estas condiciones:

- **Margen de 1 hora:** faltan `≤ 60 min` para `duedate` y sigue sin entrega.
- **Tarea recién asignada de ventana corta:** el plazo restante al detectarla es `≤ 120 min` y han transcurrido `≥ 10 min` sin que el propietario haya subido archivos ni guardado borrador en Moodle.

### 3. Preparación aislada y envío de borrador por Telegram

1. PonkiOS descarga el enunciado y materiales permitidos de la tarea en un directorio aislado por tarea.
2. Ejecuta el agente local (Codex u OpenCode) bajo el sandbox de [ADR-0009](0009-agent-isolation.md), sin acceso a tokens de Moodle, credenciales ni red libre.
3. Congela el entregable (archivo(s) y/o texto en línea) con su `sha256` local. Además genera aparte un paquete de aprendizaje local (`study_guide.md`, **nunca incluido** en los archivos que se suben a Moodle) con:
   - **Explicación paso a paso:** qué se hizo y por qué en cada parte de la resolución;
   - **Conceptos clave:** ideas, fórmulas o decisiones técnicas que el propietario debe dominar para el curso y los parciales;
   - **Autoevaluación rápida:** 2–3 preguntas cortas de comprobación con sus respuestas para repasar en 2 minutos.
   Si la tarea admite borradores no definitivos (`submissiondrafts=1`), el entregable puede guardarse como borrador en Moodle **sin** llamar a `mod_assign_submit_for_grading`.
4. Si la bóveda de Obsidian está configurada ([ADR-0013](0013-study-notes.md)), guarda la guía de aprendizaje como propuesta dentro de `Propuestas/` del curso sin tocar notas manuales del propietario.
5. Envía al chat privado autenticado del propietario por Telegram:
   - curso, nombre de la tarea, hora exacta de cierre y hora programada de entrega de respaldo (`T - 10 min`);
   - resumen breve, **qué aprender de esta tarea** (puntos clave) y archivo(s) del borrador adjuntos para revisión en el móvil;
   - un código determinista de 8 caracteres ligado al `sha256` del borrador con tres acciones:
     - `/entregar <CÓDIGO>`: entrega inmediata sin esperar a `T - 10 min`;
     - `/cancelar <CÓDIGO>`: cancela la entrega automática para esa tarea;
     - `/repasar <CÓDIGO>`: envía la explicación paso a paso y las preguntas de autoevaluación para estudiar luego del trabajo.

### 4. Entrega automática de respaldo (`T - 10 min`)

Si llega `duedate - 10 min` y el propietario no ha enviado `/entregar` ni `/cancelar`:

1. Se vuelve a consultar `mod_assign_get_submission_status` **en vivo**.
2. Si el propietario ya entregó o modificó su borrador en Moodle desde que se creó el borrador de PonkiOS, **se aborta** la entrega automática y se avisa por Telegram.
3. Si existe un bloqueo `UNCERTAIN` previo para esa tarea, **se aborta** (nunca se reintenta un estado incierto).
4. Si la tarea sigue elegible, se ejecuta el flujo verificado de [ADR-0012](0012-assignment-submissions.md) (un solo intento, subida + guardado + envío si corresponde + descarga y comprobación SHA-256).
5. Se envía el comprobante final (`CONFIRMED`, `DRAFT`, `NOT_SENT` o `UNCERTAIN`) por Telegram junto con el acceso rápido `/repasar <CÓDIGO>` para revisar lo entregado al salir del trabajo.

### 5. Restricciones que permanecen vigentes

- **Nunca sobrescribe** entregas ni borradores creados por el propietario.
- **Rechazos duros de ADR-0012 preservados:** entregas de grupo, tareas con límite de tiempo (`timelimit`), tareas cerradas/bloqueadas/calificadas, tipos o tamaños de archivo no admitidos y texto en línea con archivos incrustados. (La declaración de autoría de Moodle se acepta automáticamente cuando el respaldo está habilitado, salvo que el propietario desactive `accept_submission_statement`.)
- **Cero secretos en la nube o en agentes:** todo corre en la PC local del propietario; Neon y Vercel no reciben archivos académicos ni credenciales de UEDi.
- **Determinismo en Telegram:** `/entregar`, `/cancelar` y `/repasar` se procesan por parser determinista solo desde el `chat_id` privado del propietario; la IA del bot nunca dispara entregas.
- **Separación estricta entregable vs. aprendizaje:** `study_guide.md` permanece solo en local/Telegram/Obsidian y nunca se adjunta a la subida de Moodle.

### 6. Frecuencia de sincronización

Para detectar a tiempo tareas asignadas con 1–2 horas de plazo, el sincronizador local admite un modo de sondeo rápido configurable (p. ej. cada 5–10 minutos en horario configurado o de forma adaptativa cuando hay una entrega a menos de 3 horas), sin despertar innecesariamente Neon ni la API cloud.

## Alternativas

- **Mantener entrega solo manual en PC (ADR-0012 original):** más conservadora, pero no resuelve el problema real del propietario cuando trabaja y las tareas de ventana corta vencen.
- **Solo borrador + `/entregar` manual por Telegram (sin respaldo a `T - 10 min`):** evita cualquier envío sin confirmación, pero sigue perdiendo la entrega si el propietario no puede mirar el teléfono durante una reunión o turno laboral.
- **Entregar inmediatamente apenas se genera el borrador:** descartada; quita al propietario la oportunidad de revisar o cancelar con `/cancelar`.

## Consecuencias

- **Beneficios:** protege contra vencimientos en horario laboral dando primero una ventana de revisión por Telegram y actuando a `T - 10 min` solo si no hubo respuesta ni entrega manual.
- **Riesgos y limitaciones:**
  - Si la PC está apagada o sin red, ni el borrador ni la entrega de respaldo pueden ejecutarse.
  - Si el propietario no revisa antes de `T - 10 min`, el borrador generado por IA se enviará tal cual (con riesgo inherente de errores de contenido o formato).
  - Genera consumo de la suscripción de Codex/OpenCode cada vez que se dispara un borrador automático (mitigado por lista de cursos y presupuesto máximo).
  - El cumplimiento de las normas académicas de cada curso sigue siendo responsabilidad del propietario mediante la lista permitida de cursos.

## Validación

Implementado en `workers/local/src/ponki_worker/academic/autosubmit.py`, `submit.py`, `bot.py`, `cli.py` y `infrastructure/systemd/ponki-academic-autosubmit.{service,timer}`.

1. **Pruebas unitarias y con Moodle simulado (`workers/local/tests/test_academic_autosubmit.py`):**
   - disparo por margen `≤ 60 min` y por ventana corta (`≤ 120 min` tras `10 min` sin entrega);
   - aborto garantizado si el propietario ya entregó o subió borrador en Moodle antes de generar o antes de `T - 10 min`;
   - `/cancelar <CÓDIGO>` impide la entrega en `T - 10 min`;
   - `/entregar <CÓDIGO>` entrega inmediatamente solo si coincide el `sha256` y el `chat_id` del propietario;
   - respaldo automático en `T - 10 min` ejecuta exactamente una vez y verifica `CONFIRMED` por SHA-256;
   - generación de `study_guide.md` (explicación, conceptos clave, autoevaluación), guardado en `Propuestas/` si hay bóveda, comando `/repasar <CÓDIGO>` y garantía de que la guía nunca entra en la lista de archivos subidos a Moodle;
   - rechazo en los casos duros de ADR-0012 (grupo, cerrada, tipo de archivo inválido, `UNCERTAIN`) y aceptación automática de la declaración de autoría (`requiresubmissionstatement`) en el respaldo.
2. **Pendiente:** prueba controlada en UEDi real (modo `--dry-run` primero) y activación explícita del propietario (`ponki academic autosubmit enable` + `ponki-academic-autosubmit.timer`).

## Referencias

[ADR-0009](0009-agent-isolation.md), [ADR-0011](0011-academic-access-and-data.md), [ADR-0012](0012-assignment-submissions.md), [ADR-0014](0014-telegram-academic-alerts.md), [ADR-0016](0016-telegram-approvals.md).
