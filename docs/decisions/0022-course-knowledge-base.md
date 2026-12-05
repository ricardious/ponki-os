# ADR-0022: Course Knowledge Base and Study Maps

## Estado

**Proposed** (2026-12-05). Corresponde al punto «Base de conocimiento y planificación por curso» de la Fase 5 ([ROADMAP.md](../ROADMAP.md), [PROGRESS.md](../PROGRESS.md)). Implementado y probado en local; pendiente de validación con la bóveda definitiva del propietario.

## Contexto

[ADR-0013](0013-study-notes.md) y [ADR-0021](0021-long-classes-and-reasoning-effort.md) generan notas enlazadas por fuente (PDFs y transcripciones de clases) dentro de `<bóveda>/Universidad/<Curso>/`, pero hasta ahora el mapa generado (`<Prefijo> - Mapa - <Parcial>.md`) solo listaba los enlaces por orden de inserción en el registro local (`ledger`).

Con varias fuentes por curso —PDFs, grabaciones de Drive y clases en vivo—, preparar un parcial requiere responder tres preguntas sin releer cada archivo:

1. **En qué orden estudiar los temas**, respetando las dependencias (`Requiere`, `Es parte de`) que ya existen entre conceptos.
2. **Qué fuente respalda cada tema** (apuntes PDF o transcripciones de clase) y cuáles están ya revisados o tienen citas sin verificar.
3. **Qué falta repasar antes del próximo parcial**: borradores sin revisar, citas no encontradas, propuestas pendientes en `Propuestas/`, conceptos sin ejercicios ni preguntas y prerrequisitos mencionados sin nota propia.

## Decisión

### Todo local y determinista (sin llamadas a IA)

La base de conocimiento por curso se construye leyendo directamente los archivos Markdown del curso en la bóveda, el registro local (`ledger`) y las fechas locales ya sincronizadas (instantánea de UEDi y `data/classes/notices.json` de [ADR-0020](0020-class-announced-dates.md)). No consume suscripción de modelos ni envía material fuera de la PC.

### Índice del curso (`ponki_worker.notes.knowledge`)

Al inspeccionar `<bóveda>/Universidad/<Curso>/`:

- Se leen tanto las notas generadas por PonkiOS como las notas escritas por el propietario en `Conceptos/`, `Ejercicios/`, `Preguntas/`, `Fuentes/` y `Propuestas/`.
- El contenido de las notas se trata como dato no confiable: el frontmatter se analiza sin ejecutar YAML arbitrario, se rechazan enlaces simbólicos fuera de la bóveda y se limita el tamaño leído por archivo.
- Para cada concepto se extraen: estado (`revisada`, `borrador` o nota propia), verificación de citas (`citas-encontradas` / `sin-verificar`), fuentes citadas (`[[… - Fuente - …]]`), relaciones (`Requiere`, `Es parte de`, `Provoca`, `Contrasta con`) y prerrequisitos mencionados sin enlace a una nota existente.
- Se cruzan ejercicios y preguntas con los conceptos que cubren para detectar conceptos sin práctica.
- Cuando existen datos de UEDi o fechas anunciadas en clase ([ADR-0020](0020-class-announced-dates.md)), se asocian al curso (por identificador en UEDi y por nombre o prefijo normalizado para avisos de clase) y se destacan exámenes/parciales próximos.

### Orden de estudio

Los conceptos se ordenan de forma determinista con ordenamiento topológico (algoritmo de Kahn):

1. Las aristas `B Requiere A` obligan a estudiar `A` antes que `B`.
2. Las aristas `B Es parte de A` colocan `A` antes que `B`, salvo que introduzcan un ciclo con `Requiere` (en ese caso prevalece `Requiere`).
3. Si existe un ciclo entre relaciones `Requiere`, se desempata de forma determinista por menor grado de entrada, orden de aparición en el registro y título, de modo que cada concepto aparece exactamente una vez.

### Mapa de curso y mapa por parcial

- `ponki notes map CURSO` (por defecto `--map Curso`) genera el mapa completo del curso, incluyendo todas sus notas en la bóveda (también las creadas por el propietario).
- `ponki notes map CURSO --map "Primer parcial"` acota el mapa a las notas asociadas a ese parcial (por `ledger` y enlaces desde sus fuentes).
- `ponki notes build` y `ponki notes class` usan el mismo generador de mapas, manteniendo coherencia e idempotencia al ejecutar `--reuse`.
- Cada mapa incluye:
  - **Próximas fechas** del curso (si hay exámenes o entregas pendientes).
  - **Qué falta repasar**: resumen numérico y listas concretas de citas sin verificar, borradores, propuestas pendientes, conceptos sin práctica y prerrequisitos sin nota.
  - **Conceptos, en orden de estudio**: lista numerada con estado, verificación, prerrequisitos y fuentes.
  - **Ejercicios**, **Preguntas** (con conteo de preguntas por hoja) y **Fuentes** (distinguiendo PDFs y clases).
- Se mantiene la regla de [ADR-0013](0013-study-notes.md): si el propietario editó el mapa, nunca se sobrescribe; se guarda una alternativa en `Propuestas/`.

### Comandos CLI

- `ponki notes map CURSO [--map NOMBRE] [--check]`: actualiza el mapa en la bóveda (o solo muestra el informe con `--check`) y presenta el orden de estudio, fechas y huecos de repaso.
- `ponki notes status [CURSO] [--map NOMBRE]`: vista rápida de solo lectura del estado de repaso de todos los cursos con notas en la bóveda o del detalle de un curso.

## Alternativas

- **Generar el mapa con un modelo de IA:** añadiría costo de suscripción, latencia y resultados no deterministas que romperían `--reuse` y dificultarían detectar cambios reales.
- **Almacenar la base de conocimiento en PostgreSQL (Neon):** contradiría [ADR-0011](0011-academic-access-and-data.md) y [ADR-0013](0013-study-notes.md), que mantienen los materiales y apuntes académicos solo en la PC.
- **Añadir `PyYAML` o `pgvector`:** innecesario para leer propiedades YAML simples y construir el grafo explícito de relaciones del curso.

## Consecuencias

- Cero gasto de suscripción y ejecución instantánea en local.
- Los conceptos escritos a mano por el propietario aparecen en el mapa del curso sin riesgo de ser modificados.
- La calidad del orden de estudio depende de las relaciones `Requiere` y `Es parte de` presentes en las notas; si el propietario añade o corrige relaciones en Obsidian, el siguiente `ponki notes map` reordena automáticamente.
- El mapeo de avisos de clase por nombre/prefijo no evita aún que una misma entrega aparezca en UEDi y como anunciada en clase; la deduplicación sigue siendo tarea separada ([ADR-0020](0020-class-announced-dates.md)).

## Validación

1. Pruebas unitarias y de CLI:
   - análisis de frontmatter JSON-YAML y YAML escrito a mano (incluyendo listas multilínea y contenido hostil);
   - ordenamiento topológico con `Requiere`, `Es parte de`, ciclos y empates deterministas;
   - detección de citas sin verificar, borradores, propuestas pendientes, conceptos sin práctica y prerrequisitos faltantes;
   - inclusión de notas propias del propietario y protección contra sobrescritura de mapas editados;
   - rechazo de enlaces simbólicos fuera de la bóveda;
   - asociación de fechas de UEDi y avisos de clase (incluyendo prefijos sin falsos positivos como `SO2` frente a `LSO2`);
   - comandos `ponki notes map` (`--check`, `--map`) y `ponki notes status`.
2. **Pendiente:** validación con la bóveda real y varios parciales del propietario.

## Referencias

[ADR-0013](0013-study-notes.md), [ADR-0018](0018-class-transcripts-from-drive.md), [ADR-0020](0020-class-announced-dates.md), [ADR-0021](0021-long-classes-and-reasoning-effort.md), [ROADMAP.md](../ROADMAP.md).
