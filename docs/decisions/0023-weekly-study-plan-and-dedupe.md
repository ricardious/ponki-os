# ADR-0023: Weekly Study Plan and Class/UEDi Date Deduplication

## Estado

**Proposed** (2026-12-05). Cubre los dos puntos siguientes de la Fase 5 en [PROGRESS.md](../PROGRESS.md): el **plan de estudio semanal por Telegram** y la **unión de fechas anunciadas en clase con su tarea equivalente en UEDi** ([ADR-0020](0020-class-announced-dates.md)).

## Contexto

Con [ADR-0014](0014-telegram-academic-alerts.md), [ADR-0020](0020-class-announced-dates.md) y [ADR-0022](0022-course-knowledge-base.md) PonkiOS ya conoce las tareas y eventos de UEDi, las fechas anunciadas en clase y el estado de repaso de cada curso en Obsidian. Quedaban dos huecos operativos:

1. Cuando un catedrático anuncia en clase una tarea o examen y días después aparece en UEDi, ambos figuraban por separado en recordatorios, resumen diario, contexto del bot y mapas de curso.
2. Faltaba una vista semanal accionable en Telegram que cruce próximos exámenes/entregas con los temas y huecos de repaso reales de cada curso, sin gastar suscripción de IA.

## Decisión

### 1. Deduplicación conservadora en lectura (clase vs. UEDi)

Las fechas guardadas en `data/classes/notices.json` nunca se borran automáticamente; la deduplicación se aplica al consultar recordatorios, resúmenes, contexto del bot, mapas de curso y el plan semanal.

Un aviso de clase se considera cubierto por un elemento de UEDi (tarea o evento del tablero, incluidas tareas ya entregadas) solo si se cumplen simultáneamente:

- **Mismo curso:** coincide el nombre normalizado del curso (sin «CLASE MAGISTRAL» ni «Sección X») o su prefijo exacto (p. ej. `SO2` coincide con «Sistemas Operativos 2», pero nunca con «Laboratorio Sistemas Operativos 2» cuyo prefijo es `LSO2`).
- **Misma categoría:** un aviso `examen` no coincide con una tarea común sin palabras de evaluación; un `parcial` no coincide con un `corto`/`quiz`, ni un `final` con un `parcial`.
- **Números compatibles:** si ambos tienen número (dígitos u ordinales como «primer» → 1, «segundo» → 2), deben compartir al menos uno. Dos números distintos («Hoja 2» vs. «Hoja 3») nunca se unen.
- **Fecha y título coherentes:**
  - en el **mismo día local**: basta coincidencia de palabra clave/abreviatura (`ht` ↔ «hoja de trabajo», `pr` ↔ «práctica»), mismo subtipo de examen, o mismo número entre entregables;
  - con **±1 día de diferencia** (p. ej. aviso sin hora el lunes y cierre el martes a las 00:00): exige número coincidente y palabra clave compartida.

En caso de duda se conservan ambos: es preferible un aviso repetido a ocultar un examen real.

### 2. Plan de estudio semanal (local, sin IA)

`ponki_worker.notes.plan.format_weekly_plan()` construye el plan en texto plano para Telegram a partir de:

- exámenes y entregas de los próximos 14 días (UEDi + avisos de clase ya deduplicados);
- índice local de la bóveda por curso (`scan_course`, [ADR-0022](0022-course-knowledge-base.md)): citas sin verificar, borradores en orden topológico de estudio, conceptos sin práctica y propuestas pendientes.

El mensaje prioriza cursos con examen cercano, luego cursos con entregas próximas y después cursos con huecos de repaso, e incluye:

1. **Fechas clave** de los próximos 14 días (destacando exámenes).
2. **Foco por curso** con las acciones concretas (verificar citas, próximos conceptos a repasar en orden, ejercicios/preguntas faltantes o aviso si aún no hay notas).
3. **Agenda sugerida para los próximos 7 días**, distribuyendo sesiones de repaso antes de cada fecha límite.

### 3. Canales y cadencia

- **Automático semanal:** `ponki academic alerts` envía el plan los domingos a partir de las 08:00 (hora local), una sola vez por semana ISO (`AlertState.plan_week`), reutilizando `ponki-academic-alerts.timer` sin añadir servicios systemd. También acepta `--plan` (y `--dry-run`).
- **Bajo demanda en Telegram:** comando rápido `/plan` en el bot ([ADR-0015](0015-telegram-bot-with-ai.md)), sin llamadas a IA.
- **CLI local:** `ponki notes plan [--days 7] [--horizon 14] [--send]`.
- `ponki classes announced` indica `(ya en UEDi)` cuando un aviso ya está cubierto por la instantánea local.

## Alternativas

- **Borrar el aviso de `notices.json` al detectar coincidencia:** descartado porque un falso positivo sería irreversible y perdería la cita de la clase.
- **Usar un modelo de IA para unir fechas o redactar el plan semanal:** añadiría costo de suscripción, latencia y riesgo de alucinar fechas; el cálculo determinista es instantáneo y auditable.
- **Crear un nuevo timer systemd para el plan semanal:** innecesario; `ponki-academic-alerts.timer` ya corre cada 30 min y gestiona el resumen diario con el mismo patrón.

## Consecuencias

- Cero gasto de suscripción y respuesta instantánea para `/plan` y `ponki notes plan`.
- Una tarea anunciada en clase que luego se publica (o se entrega) en UEDi deja de duplicarse en alertas, resumen, bot, mapas y plan semanal.
- Si una tarea en UEDi tiene un título totalmente distinto al dicho en clase y en otra fecha, seguirá apareciendo por separado (puede quitarse con `ponki classes forget N`).

## Validación

1. Pruebas unitarias y de CLI:
   - deduplicación positiva (mismo día, abreviaturas `HT`/`Pr`, ordinales «Primer parcial» ↔ «Parcial 1», ±1 día, tarea ya entregada en UEDi);
   - no deduplicación (números distintos, `parcial` vs. `quiz`, examen vs. tarea, `SO2` vs. `LSO2`, fechas lejanas);
   - propagación de deduplicación a `reminders`, `format_summary`, `academic_context` y `course_upcoming`;
   - generación del plan semanal con cursos con/sin notas, priorización por cercanía de examen, distribución en 7 días y estado vacío;
   - envío semanal único en `AlertState` (`plan_due`, `--plan`, `--dry-run`), comando `/plan` en el bot y `ponki notes plan [--send]`.
2. **Pendiente:** validar el tono y utilidad del plan semanal en Telegram durante una semana real de clases.

## Referencias

[ADR-0014](0014-telegram-academic-alerts.md), [ADR-0015](0015-telegram-bot-with-ai.md), [ADR-0020](0020-class-announced-dates.md), [ADR-0022](0022-course-knowledge-base.md).
