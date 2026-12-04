# Evidencia 0009 — Entregas de tareas

- Fecha: 2026-12-03. Flujo, funciones y campos tomados del código de Moodle 4.5 (`webservice/upload.php`, `mod/assign/externallib.php`, `mod/assign/locallib.php` y el complemento de archivos).
- **Ninguna entrega real.**

| Comprobación | Resultado |
|---|---|
| Pruebas con un Moodle simulado | Entrega con y sin borradores, verificada byte a byte; aviso de Moodle → `NOT_SENT`; guardado sin enviar → `DRAFT`; corte en guardar o enviar → `UNCERTAIN` y bloqueo hasta `--resolve`; cambio de la entrega a mitad; bytes distintos en Moodle; y cada caso rechazado |
| El cliente de lectura no puede escribir | Verificado |
| `--check` contra una tarea real de UEDi (primera versión) | Solo lecturas. **Rechazada correctamente**: además de archivos pide texto en línea y aceptar una declaración |
| Declaración y texto en línea, con Moodle simulado | Sin `accept` no se escribe nada; con borradores se envía `acceptsubmissionstatement=1`; declaración vacía no se pide; texto nuevo escapado y comprobado; texto distinto tras guardar → `UNCERTAIN`; texto con archivos incrustados → rechazado |
| Funciones disponibles en UEDi | `core_webservice_get_site_info` confirma `core_files_get_unused_draft_itemid`, `mod_assign_save_submission` y `mod_assign_submit_for_grading` |
| `--check` contra la misma tarea real, después del cambio | Solo lecturas. **Aceptable**: muestra la declaración completa, conserva el texto en línea y avisa de que guardar es la entrega definitiva |

Falta una primera entrega real, que hará el propietario.
