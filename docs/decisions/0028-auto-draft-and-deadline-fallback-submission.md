# ADR-0028: Auto-Draft, Auto-Quiz Fallback, and Nightly Practice

## Estado

**Accepted** por el propietario (2026-12-12); ampliado para incluir respaldo automático de cuestionarios + práctica nocturna obligatoria (`p:practica` / `/practicar`). Amplía [ADR-0012](0012-assignment-submissions.md), [ADR-0016](0016-telegram-approvals.md) y [ADR-0027](0027-local-multimodal-ai-quiz-engine-with-mcp.md).

## Contexto

El propietario trabaja durante el día y en ocasiones se asignan tareas o cuestionarios (quizzes) con ventanas cortas (1 a 2 horas) o cuya fecha límite llega sin posibilidad de sentarse a la PC.

[ADR-0012](0012-assignment-submissions.md) exigía confirmación manual interactiva en la PC para toda entrega, [ADR-0016](0016-telegram-approvals.md) excluía las entregas de UEDi de Telegram y [ADR-0027](0027-local-multimodal-ai-quiz-engine-with-mcp.md) solo disparaba cuestionarios manualmente. El propietario autoriza cambiar esta decisión para que PonkiOS pueda:

1. detectar tareas y cuestionarios próximos a vencer o de ventana corta;
2. en **tareas (`mod_assign`)**: generar un borrador localmente junto con una guía de aprendizaje y enviarlo por Telegram; si el propietario no responde y faltan **10 minutos** para el cierre, entregar el borrador automáticamente como respaldo (sin subir la guía de estudio a Moodle); y
3. en **cuestionarios (`mod_quiz`)**: avisar primero por Telegram sin abrir el intento todavía (permitiendo `/cancelarquiz` o `/correrquiz`); si llega la hora de respaldo calculada por duración sin intento del propietario ni cancelación, ejecutar el cuestionario una sola vez con el motor local de [ADR-0027](0027-local-multimodal-ai-quiz-engine-with-mcp.md) y generar automáticamente una **plantilla de práctica nocturna con respuestas ocultas** (`p:practica` en web + `/practicar` en Telegram + recordatorio nocturno a las 20:00) para que el propietario conteste las mismas preguntas por sí mismo al volver del trabajo.

## Decisión

### 1. Preautorización explícita y configuración local

La funcionalidad se habilita únicamente mediante configuración local explícita en `~/.config/ponki/auto_submit.json` (modo `0600`, desactivada por defecto hasta que el propietario la configure). Permite definir:

- activación global o por lista de cursos permitidos/excluidos;
- agente local (`codex` u `opencode`) y presupuesto máximo de tiempo por borrador;
- umbral de ventana corta (por defecto: plazo `≤ 120 min` tras `10 min` sin actividad) y margen general (por defecto: `≤ 60 min` antes del cierre);
- umbral de entrega automática de respaldo (por defecto: `T - 10 min` antes de `duedate`);
- aceptación automática de la declaración de autoría de Moodle (`requiresubmissionstatement`) incluida al habilitar la entrega de respaldo (`accept_submission_statement: true` por defecto cuando el propietario activa la preautorización, desactivable si desea bloquearlas);
- respaldo automático de cuestionarios (`auto_quiz_enabled: false` por defecto hasta habilitarlo explícitamente), objetivo Moodle configurado en `ponki quiz connections` (`quiz_target`), modo/proveedor/modelo y margen de disparo (`quiz_fallback_minutes`, mínimo de `10 min` por defecto);
- horario opcional de sondeo frecuente.

### 2. Reglas de disparo del borrador automático

Antes de generar un borrador se consulta la tarea **en vivo** en Moodle (`mod_assign_get_submission_status`), nunca únicamente la caché local. El borrador se dispara solo si la tarea no tiene entrega ni borrador del propietario y cumple alguna de estas condiciones:

- **Margen de 1 hora:** faltan `≤ 60 min` para `duedate` y sigue sin entrega.
- **Tarea recién asignada de ventana corta:** el plazo restante al detectarla es `≤ 120 min` y han transcurrido `≥ 10 min` sin que el propietario haya subido archivos ni guardado borrador en Moodle.

### 3. Preparación aislada y envío de borrador por Telegram

**Actualización v1.6.0 autorizada por el propietario.** Antes de guardar en Moodle o habilitar la entrega se exige una consigna suficiente y una revisión independiente en una segunda consulta al agente. La falta de insumos, una respuesta de revisión inválida o los requisitos incumplidos bloquean el envío. El perfil de redacción se aplica también a los respaldos. Las entradas privadas adjuntadas a una tarea se usan bajo petición en el chat. Recuperar un borrador cancelado o anterior sin revisión requiere un nuevo código y conserva únicamente la entrega manual. Véase [la guía de Telegram](../SETUP.md#tareas-con-instrucciones-de-clase-o-archivos-propios).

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

### 5. Respaldo automático de cuestionarios (`mod_quiz`) y práctica nocturna

A diferencia de las tareas, Moodle no permite consultar las preguntas de un cuestionario sin iniciar el intento y arrancar el temporizador. Por ello el flujo para cuestionarios es **aviso previo + respaldo en `T - 10 min` + práctica obligatoria en la noche**:

**Actualización v1.7.0 autorizada por el propietario.** El inicio se calcula restando al cierre el mayor valor entre el margen mínimo configurado y la duración más cinco minutos. Se respeta la apertura. Se amplía la detección para avisar hasta cinco minutos antes del inicio calculado en exámenes largos. El temporizador de cuestionarios es independiente del proceso que genera borradores y depende del temporizador de respaldo. El bot ofrece `/examenes` e inicio manual con confirmación temporal incluso antes de programar el respaldo. Un bloqueo local evita ejecuciones concurrentes desde estos controles.

1. **Detección en vivo (cada minuto):** consulta `mod_quiz_get_quizzes_by_courses` para los cursos permitidos y comprueba `mod_quiz_get_user_attempts` en vivo antes de programar nada.
2. **Disparo (mismas reglas A y B):**
   - **Margen:** `0 < (timeclose - ahora) ≤ margin_minutes` (60 min por defecto) sin intentos previos del propietario.
   - **Ventana corta:** cuestionario recién detectado con `(timeclose - first_seen) ≤ short_window_minutes` (120 min) tras `short_window_grace_minutes` (10 min) sin actividad del propietario.
3. **Aviso previo sin abrir el intento:** registra un código de 8 caracteres y avisa por Telegram con curso, título, cierre, límite de tiempo y hora de respaldo calculada, ofreciendo:
   - `/cancelarquiz <CÓDIGO>`: cancela el respaldo automático;
   - `/correrquiz <CÓDIGO>`: ejecuta el cuestionario de inmediato;
   - `/quizzespendientes`: lista cuestionarios programados y recientes.
4. **Respaldo según duración:** vuelve a consultar `mod_quiz_get_user_attempts` en vivo; si el propietario ya inició o completó un intento, **aborta** (`aborted_owner_activity`). Si sigue sin intento y no fue cancelado, registra el inicio antes de ejecutar el motor local `QuizRunner` (usando el objetivo configurado en `ponki quiz connections`, modo/proveedor/modelo del perfil de cuestionarios y presupuesto acotado por `min(remaining, timelimit)`), notifica el resultado por Telegram y deja las preguntas e imágenes guardadas en `quizzes.db`.
5. **Rechazos duros para cuestionarios:** cuestionarios cerrados o no abiertos aún, cuestionarios con contraseña no guardada localmente, Safe Exam Browser (`browsersecurity` restringido), CAPTCHA o 2FA (nunca se eluden controles de acceso ni anti-bot), o ausencia de objetivo configurado en `ponki quiz connections`.
6. **Práctica nocturna automática:** todo cuestionario ejecutado aparece automáticamente con respuestas ocultas en la ventana web `p:practica` (puente local `127.0.0.1`), en Telegram (`/practicar`) y en el recordatorio nocturno de `ponki academic alerts` (20:00 hora local, insistiendo cada noche hasta completarlo y guardar el repaso en Obsidian, sin bloquear otras funciones).

### 6. Restricciones que permanecen vigentes

- **Nunca sobrescribe** entregas, borradores ni intentos de cuestionario creados por el propietario.
- **Rechazos duros preservados:** entregas de grupo, tareas cerradas/bloqueadas/calificadas, tipos o tamaños de archivo no admitidos, texto en línea con archivos incrustados, y cuestionarios con contraseña faltante, Safe Exam Browser, CAPTCHA o 2FA. (La declaración de autoría de Moodle se acepta automáticamente cuando el respaldo está habilitado, salvo que el propietario desactive `accept_submission_statement`.)
- **Cero secretos en la nube o en agentes:** todo corre en la PC local del propietario; Neon y Vercel no reciben archivos académicos ni credenciales de UEDi.
- **Determinismo en Telegram:** `/entregar`, `/cancelar`, `/repasar`, `/cancelarquiz`, `/correrquiz`, `/quizzespendientes` y `/practicar` se procesan por parser determinista solo desde el `chat_id` privado del propietario; la IA del bot nunca dispara entregas ni intentos.
- **Separación estricta entregable vs. aprendizaje:** `study_guide.md` permanece solo en local/Telegram/Obsidian y nunca se adjunta a la subida de Moodle.

### 7. Frecuencia de sincronización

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

Implementado en `workers/local/src/ponki_worker/academic/autosubmit.py`, `submit.py`, `quizzes/autoquiz.py`, `quizzes/practice.py`, `dashboard.py`, `bot.py`, `cli.py`, `apps/dashboard/src/views/PracticeView.tsx` y `infrastructure/systemd/ponki-academic-autosubmit.{service,timer}`.

1. **Pruebas unitarias y con Moodle simulado (`test_academic_autosubmit.py`, `test_quiz_practice.py`, `test_autoquiz.py` y `practice.test.tsx`):**
   - disparo por margen `≤ 60 min` y por ventana corta (`≤ 120 min` tras `10 min` sin entrega) tanto para tareas como para cuestionarios;
   - aborto garantizado si el propietario ya entregó, subió borrador o inició/terminó un intento en Moodle antes de `T - 10 min`;
   - `/cancelar <CÓDIGO>` y `/cancelarquiz <CÓDIGO>` impiden el respaldo en `T - 10 min`;
   - `/entregar <CÓDIGO>` y `/correrquiz <CÓDIGO>` ejecutan inmediatamente solo desde el `chat_id` privado del propietario;
   - respaldo automático en `T - 10 min` ejecuta exactamente una vez y verifica `CONFIRMED` por SHA-256 (tareas) o registra el intento y crea la práctica nocturna (cuestionarios);
   - generación de `study_guide.md` (tareas) y plantilla `p:practica` / `/practicar` con respuestas ocultas + recordatorio nocturno a las 20:00 (cuestionarios), guardado en Obsidian y garantía de que ninguna guía se sube a Moodle;
   - rechazo en casos duros (grupo, cerrada, tipo de archivo inválido, `UNCERTAIN`, contraseña de quiz faltante, `browsersecurity` restringido) y aceptación automática de la declaración de autoría (`requiresubmissionstatement`).
2. **Pendiente:** prueba controlada en UEDi real (modo `--dry-run` primero) y activación explícita del propietario (`ponki academic autosubmit enable` + `--auto-quiz` si lo desea + `ponki-academic-autosubmit.timer`).

## Referencias

[ADR-0009](0009-agent-isolation.md), [ADR-0011](0011-academic-access-and-data.md), [ADR-0012](0012-assignment-submissions.md), [ADR-0014](0014-telegram-academic-alerts.md), [ADR-0016](0016-telegram-approvals.md).
