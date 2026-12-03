# ADR-0013: Local Study Notes

## Estado

**Accepted** por el propietario (2026-12-03), incluida la prueba con OpenCode y un PDF. Adelanta una parte de la Fase 5. La bóveda es provisional hasta que el propietario indique la suya.

## Contexto

El objetivo es preparar exámenes con un sistema de notas enlazadas, no con resúmenes sueltos. Restricciones previas:

- Materiales y notas se quedan en la PC; `prompt` y `summary` de los trabajos de agente van a Neon (ADR-0010, ADR-0011).
- Dar un archivo a un agente lo envía a su proveedor: exige elegirlo y aprobarlo cada vez.

Comprobado en la PC: `pdftotext` separa el texto por página y los apuntes de muestra tienen texto en todas. Algún PDF es solo imagen. Las figuras no se extraen como texto.

## Decisión

### Flujo

`ponki notes build CURSO archivo.pdf`:

1. **Extraer** el texto por página, en local. Si una página apenas tiene texto, avisar; si no hay ninguno, parar.
2. **Mostrar** archivo, páginas, tamaño, agente y proveedor que lo recibirá. **Confirmar.**
3. **Ejecutar el agente en local**, con el aislamiento de ADR-0009 y sin crear un trabajo en la API. Recibe en el prompt las páginas y los nombres de conceptos existentes; su espacio de trabajo está vacío y es de solo lectura.
4. **Recibir JSON** con un esquema estricto, validado elemento a elemento. La respuesta se guarda en la PC: `--reuse` la aprovecha sin volver a llamar al modelo. El agente nunca escribe en la bóveda.
5. **Validar y generar** el Markdown con plantillas de PonkiOS.
6. **Dejar todo en borrador** y mostrar qué se creó, qué se rechazó y por qué.

`--practice` pide solo preguntas y ejercicios nuevos de un PDF ya procesado. Cada ronda tiene sus propias notas y recibe las anteriores para no repetirlas.

### Tipos de nota

| Tipo | Contenido |
|---|---|
| Concepto | Una idea, explicación, enlaces con su motivo (requiere, parte de, provoca, contrasta con) y fuentes |
| Ejercicio | Enunciado, solución por pasos y errores típicos |
| Preguntas | Una nota por PDF; cada respuesta está plegada, con su cita y su concepto |
| Fuente | Archivo, SHA-256, páginas y notas que salen de él |
| Mapa | Por curso y por parcial: conceptos en orden de estudio. Qué entra en cada parcial lo indica el propietario |

### Fiabilidad

- Cada afirmación de un concepto lleva página y una **cita literal breve**. PonkiOS comprueba que la cita aparece en esa página, normalizando espacios y guiones. Si no aparece, la nota se marca `sin-verificar`; si no aparece ninguna, el concepto se descarta.
- La comprobación demuestra que la cita existe, **no que la explicación sea correcta**. Por eso la revisión es del propietario.
- Lo que el agente añada por su cuenta va en una sección aparte, «Fuera de los apuntes».
- Los ejercicios generados se marcan como tales y no se dan por resueltos correctamente hasta revisarlos.

### Archivos

```text
<bóveda>/Universidad/<Curso>/
  <Prefijo> - Mapa - <Parcial>.md
  Conceptos/  Ejercicios/  Preguntas/  Fuentes/
```

- Markdown con propiedades YAML: `ponki_id`, `tipo`, `curso`, `estado` (`borrador`, `revisada`) y `fuentes`. Sin depender de complementos de Obsidian.
- Nombres únicos con prefijo del curso y enlaces por nombre, para poder mover la carpeta a otra bóveda.
- El texto del agente es dato no confiable: se eliminan HTML, incrustaciones, código y enlaces externos; las rutas las decide PonkiOS.

### Las notas del propietario no se tocan

- PonkiOS guarda fuera de la bóveda la huella de lo que generó. Si la nota cambió, está revisada o no es suya, **no la modifica**: escribe la propuesta en `Propuestas/`.
- Nunca borra notas. Antes de crear un concepto busca nombre y alias existentes; los dudosos van a `Propuestas/`.
- Repetir el mismo PDF, por SHA-256, avisa antes de volver a gastar suscripción.

### Bóveda provisional

`~/ponki-vault`, configurable con `ponki notes configure --vault RUTA`. Cuando el propietario pase la suya: primero se lee su estructura con su permiso, se adaptan carpetas, plantillas y propiedades, y solo después se escribe en ella, dentro de una carpeta acordada.

La bóveda puede estar en un servicio de sincronización elegido por el propietario; eso saca las notas de la PC.

### Repaso

La primera versión genera preguntas en Markdown legible. El formato de repaso espaciado se decidirá con la bóveda definitiva, según los complementos que use.

## Cambios en el worker

- Ejecución local de un agente con archivos de entrada, sin pasar por la API.
- Bloqueo entre procesos de la sesión del agente: antes solo protegía dentro del worker.
- Los registros locales del agente contienen texto de los apuntes; en estas ejecuciones solo se guardan si fallan, hasta 30 días.

## Alternativas

- **Que el agente escriba la bóveda:** más simple, pero podría sobrescribir notas o introducir contenido activo.
- **Trabajo de agente normal:** enviaría material y resultado a Neon.
- **Modelo local:** evita enviar apuntes a terceros. Sin evaluar en esta PC; compatible con este diseño.
- **pgvector:** innecesario para buscar conceptos por nombre y alias en un curso.

## Consecuencias

- La calidad depende del PDF: figuras y fórmulas pueden perderse. Enviar imágenes de página queda para después.
- Revisar cuesta tiempo. Se piden 8 conceptos, 4 ejercicios y 10 preguntas por archivo, y se aceptan como máximo 12, 5 y 15.
- Consume suscripción; siempre con aviso previo.

## Validación

1. Pruebas con un agente simulado: citas falsas, JSON inválido, rutas y HTML maliciosos, notas editadas, duplicados y repetición.
2. Piloto real con **un** PDF, hecho el 2026-12-03 ([evidencia 0008](../evidence/0008-study-notes-pilot.md)).
3. Criterio para continuar: el propietario revisa las notas y decide si le sirven. Antes no se procesa el resto del curso.

## Referencias

[ADR-0009](0009-agent-isolation.md), [ADR-0010](0010-agent-jobs-approvals-artifacts.md), [ADR-0011](0011-academic-access-and-data.md).
