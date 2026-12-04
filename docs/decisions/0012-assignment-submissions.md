# ADR-0012: Assignment Submissions

## Estado

**Accepted** por el propietario (2026-12-03). Implementado (`ponki academic submit`); sin ninguna entrega real todavía ([evidencia 0009](../evidence/0009-submissions.md)).

## Contexto

PROJECT_SPEC §11 exige aprobación específica antes de enviar y comprobar la confirmación. ADR-0011 dejó las entregas fuera de la primera versión. Lo siguiente se leyó en el código de [Moodle 4.5](https://github.com/moodle/moodle/tree/MOODLE_405_STABLE); no se ha probado en UEDi:

| Paso | Función | Efecto |
|---|---|---|
| Subir a borrador privado | `webservice/upload.php` | No entrega. Moodle puede normalizar el nombre del archivo |
| Guardar | `mod_assign_save_submission` | El área de archivos pasa a ser la del borrador: **los archivos anteriores que no estén en él se eliminan**. Si la tarea no usa borradores (`submissiondrafts=0`), **guardar ya es entregar** |
| Enviar a calificar | `mod_assign_submit_for_grading` | Solo con `submissiondrafts=1`. Cambia el estado a `submitted`; después el estudiante podría no poder editar |
| Comprobar | `mod_assign_get_submission_status` | Estado, fecha y archivos entregados |

Moodle puede responder sin error y con avisos (`warnings`) que indican que **no** guardó. En entregas de grupo, guardar puede entregar por todos los miembros. Al guardar por el servicio web, Moodle **no comprueba los tipos de archivo admitidos**: los comprueba PonkiOS, y si la tarea usa grupos de tipos que no puede resolver, rechaza la entrega.

## Decisión

### Comando

`ponki academic submit TAREA [archivo...] [--text RESPUESTA.txt]`, solo en una terminal interactiva. Sin opción para omitir la confirmación. No hay tipo de trabajo en la API: ni la nube, ni el worker, ni el temporizador, ni un agente pueden entregar.

### Pasos

1. **Leer la tarea en vivo**, no la copia local.
2. **Leer los archivos** una vez a memoria y calcular su SHA-256. Se envían esos bytes, aunque el original cambie.
3. **Mostrar** curso, tarea, fecha límite, nombre, tamaño y huella de cada archivo, archivos que se sustituirían y si el envío es definitivo. Si va tarde, avisarlo.
4. **Confirmar** escribiendo el identificador de la tarea. Vale para esa tarea y esos archivos, una vez. Si la tarea exige una declaración, antes se muestra su texto y el propietario escribe `accept` (ver abajo).
5. **Anotar el intento** en la PC antes de la primera escritura en la entrega.
6. **Subir** al borrador y **volver a leer** el estado. Si la entrega cambió desde el paso 3, parar.
7. **Guardar** y, si procede, **enviar a calificar**. Un solo intento por llamada.
8. **Comprobar:** estado `submitted`, mismos archivos y, al descargarlos de nuevo, mismas huellas; y, si hay texto en línea, el mismo texto.

### Resultados

| Resultado | Significado | Siguiente paso |
|---|---|---|
| `CONFIRMED` | Comprobación completa | Se guarda un comprobante local |
| `NOT_SENT` | Falló antes de guardar, o Moodle indica que no hay cambios | Se puede repetir con otra confirmación |
| `DRAFT` | Guardado, pero sin enviar a calificar | Avisar claramente: **no está entregado** |
| `UNCERTAIN` | Se cortó la respuesta o la comprobación no coincide | Nunca reintentar solo. Bloquea otro envío de esa tarea hasta que el propietario la revise en UEDi |

### Declaración de entrega (2026-12-03)

Se trata igual que en la [app oficial de Moodle](https://github.com/moodlehq/moodleapp/blob/main/src/addons/mod/assign/pages/edit/edit.ts): si `requiresubmissionstatement` está activo y `submissionstatement` no está vacío, PonkiOS muestra el texto completo y no envía nada hasta que el propietario escriba `accept`, además del identificador. Con borradores se envía `acceptsubmissionstatement=1` a `mod_assign_submit_for_grading`, que es donde Moodle la comprueba. Sin borradores, `mod_assign_save_submission` no tiene ese parámetro y la app también la comprueba en el cliente; PonkiOS hace lo mismo y anota la aceptación en el registro local. La acepta el propietario, nunca un agente ni un proceso automático.

### Texto en línea (2026-12-03)

Si la tarea tiene texto en línea, `--text` lo sustituye por el contenido de un archivo UTF-8 (escapado y convertido en párrafos HTML). Sin `--text` se reenvía el texto que ya está en UEDi, sin cambios. Se envía con un borrador vacío (`core_files_get_unused_draft_itemid`), así que el texto no puede llevar archivos incrustados; si el de UEDi ya los tiene, se rechaza. Después se comprueba que el texto guardado coincide.

### Casos que se rechazan

Entregas de grupo, tipos de entrega que no sean archivos o texto en línea, texto en línea con archivos incrustados, tareas con límite de tiempo, tareas cerradas, bloqueadas o ya calificadas, y extensiones o tamaños no admitidos.

Los cuestionarios y exámenes quedan fuera de forma permanente: PonkiOS no los abre, responde ni envía.

### Separación del cliente

El cliente de lectura no cambia. Otro distinto admite solo `upload.php`, `mod_assign_save_submission`, `mod_assign_submit_for_grading` y `core_files_get_unused_draft_itemid`, y solo lo importa este comando.

### Uso de agentes

Un agente puede preparar un borrador si el propietario lo pide y las reglas del curso lo permiten. El propietario revisa los archivos y ejecuta `submit` por su cuenta. Dar materiales a un agente sigue sujeto a ADR-0011.

## Alternativas

- **Aprobar desde la nube o el móvil:** más cómodo, pero llevaría datos de la entrega a Neon y daría a la API capacidad de entregar. Reconsiderar en la Fase 4, con aprobaciones autenticadas.
- **Entrega programada:** descartada; la confirmación no sería del momento.
- **Solo preparar y entregar en UEDi a mano:** lo más seguro y sin código nuevo. Siempre disponible.

## Consecuencias

- Entregar exige estar en la PC.
- La comprobación no garantiza que el profesor acepte el contenido.
- No hay garantía de exactamente una vez: por eso existe `UNCERTAIN`.

## Validación

1. Pruebas con un Moodle simulado: avisos con respuesta correcta, cortes en cada paso, cambio de la entrega a mitad, nombre normalizado, huella distinta y cada caso rechazado.
2. `--check`, que hace los pasos 1 a 3 sin escribir nada, con una tarea real.
3. Primera entrega real: la ejecuta el propietario, con una tarea que quiera entregar y margen para corregir.

## Referencias

[ADR-0010](0010-agent-jobs-approvals-artifacts.md), [ADR-0011](0011-academic-access-and-data.md), [evidencia 0007](../evidence/0007-academic-access-research.md).
