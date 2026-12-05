# ADR-0024: pgvector Not Needed For Now

## Estado

**Accepted** por el propietario (2026-12-05). Evalúa y cierra el punto «Evaluar pgvector si la búsqueda semántica lo justifica» de la Fase 5 ([ROADMAP.md](../ROADMAP.md)).

## Contexto

[PROJECT_SPEC.md](../PROJECT_SPEC.md) §13 y [DATABASE.md](../DATABASE.md) indican evaluar `pgvector` en la Fase 5 únicamente si la búsqueda semántica realmente lo justifica, sin instalar extensiones prematuras.

Al cierre del desarrollo de la Fase 5, la base de conocimiento ya funciona en local con:

- notas atómicas enlazadas por curso en Obsidian ([ADR-0013](0013-study-notes.md));
- transcripciones de clases y resúmenes por minuto ([ADR-0018](0018-class-transcripts-from-drive.md), [ADR-0019](0019-live-class-captions.md), [ADR-0021](0021-long-classes-and-reasoning-effort.md));
- mapas de estudio por curso y por parcial con orden topológico y brechas de repaso ([ADR-0022](0022-course-knowledge-base.md));
- plan semanal por Telegram y deduplicación de fechas ([ADR-0023](0023-weekly-study-plan-and-dedupe.md)).

## Decisión

**No instalar ni integrar `pgvector` por ahora.**

Motivos técnicos y de arquitectura:

1. **Localidad y privacidad de los datos ([ADR-0011](0011-academic-access-and-data.md), [ADR-0013](0013-study-notes.md)):** las notas, PDFs y transcripciones permanecen exclusivamente en la PC. Almacenar fragmentos y embeddings en Neon sacaría contenido académico de la PC; mantener otro PostgreSQL local permanente en una PC de 6 GB de RAM añadiría complejidad innecesaria ([PROJECT_SPEC.md](../PROJECT_SPEC.md) §3).
2. **Escala real y suficiencia del grafo explícito:** cada curso maneja decenas o pocos cientos de conceptos. La resolución por nombre normalizado y alias (`key()`), los enlaces explícitos (`Requiere`, `Es parte de`) y la búsqueda nativa de Obsidian cubren el estudio y la detección de huecos en milisegundos, de forma determinista y sin falsos positivos semánticos.
3. **Costo y hardware:** generar embeddings exige una API externa adicional (costo, nueva credencial y envío de apuntes fuera de la PC) o ejecutar modelos locales en una PC sin GPU dedicada ([ADR-0019](0019-live-class-captions.md)).
4. **Sin complejidad operativa en Neon:** evita añadir una extensión, índices vectoriales (HNSW/IVFFlat), migraciones y sincronización bóveda ↔ nube mientras no exista una consulta real bloqueada por falta de búsqueda semántica.

### Cuándo reconsiderar

Solo si se cumplen simultáneamente:

- la bóveda acumula varios semestres (cientos o miles de notas y transcripciones) y la búsqueda por texto o enlaces deja de ser suficiente para localizar temas de cursos anteriores;
- se define explícitamente un caso de uso concreto (por ejemplo, preguntas al bot sobre material histórico de semestres previos);
- el propietario decide dónde residen los embeddings (índice local ligero como SQLite FTS5/vector en la PC, o almacenamiento aprobado en Neon).

## Alternativas

- **Activar `pgvector` en Neon ahora:** obliga a sincronizar texto académico a la nube (en contra de ADR-0011 y ADR-0013), añade un proveedor de embeddings y consume almacenamiento y cómputo en Neon sin necesidad probada.
- **Índice vectorial local (p. ej. `sqlite-vec` o embeddings locales):** respeta la privacidad local, pero añade modelos/dependencias y consumo de RAM en la PC sin un problema real de búsqueda todavía. Si en el futuro hiciera falta búsqueda local rápida desde la CLI o el bot, el primer paso antes de vectores sería búsqueda de texto completo local (p. ej. SQLite FTS5).

## Consecuencias

- Sin nuevas extensiones en PostgreSQL, sin migraciones ni dependencias adicionales.
- Sin cambios en la arquitectura de privacidad local de las notas y transcripciones.
- Si el propietario acepta este ADR, el punto de evaluación de `pgvector` en la Fase 5 queda cerrado y se puede avanzar a validaciones reales y planificación de la Fase 6 (Dashboard).

## Validación

Revisión documental contra los ADRs aceptados y propuestos de las Fases 1–5; no requiere cambios de código ni migraciones.

## Referencias

[PROJECT_SPEC.md](../PROJECT_SPEC.md), [DATABASE.md](../DATABASE.md), [ROADMAP.md](../ROADMAP.md), [ADR-0011](0011-academic-access-and-data.md), [ADR-0013](0013-study-notes.md), [ADR-0019](0019-live-class-captions.md), [ADR-0022](0022-course-knowledge-base.md).
