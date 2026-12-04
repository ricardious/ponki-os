# Evidencia 0009 — Entregas de tareas

- Fecha: 2026-12-03. Flujo, funciones y campos tomados del código de Moodle 4.5 (`webservice/upload.php`, `mod/assign/externallib.php`, `mod/assign/locallib.php` y el complemento de archivos).
- **Ninguna entrega real.**

| Comprobación | Resultado |
|---|---|
| Pruebas con un Moodle simulado | Entrega con y sin borradores, verificada byte a byte; aviso de Moodle → `NOT_SENT`; guardado sin enviar → `DRAFT`; corte en guardar o enviar → `UNCERTAIN` y bloqueo hasta `--resolve`; cambio de la entrega a mitad; bytes distintos en Moodle; y cada caso rechazado |
| El cliente de lectura no puede escribir | Verificado |
| `--check` contra una tarea real de UEDi | Solo lecturas. **Rechazada correctamente**: además de archivos pide texto en línea y aceptar una declaración |

Consecuencia: las tareas configuradas así se entregan en Moodle. Falta una primera entrega real, que hará el propietario con una tarea solo de archivos.
