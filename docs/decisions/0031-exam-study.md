# ADR-0031: Exam Study with Spaced Repetition

## Estado

**Accepted** por el propietario (2026-12-24). Implementado con pruebas automatizadas; pendiente de uso real.

## Contexto

Los exámenes son la prioridad del propietario. PonkiOS ya guarda preguntas en tres sitios (notas de Obsidian, cuestionarios calificados y borradores), pero nada decía cuáles repasar ni cuándo.

## Decisión

1. **Sin IA ni preguntas nuevas.** Las tarjetas salen de `Universidad/<curso>/Preguntas/*.md`, de las respuestas de cuestionario que UEDi marcó correctas y del autoexamen de los borradores. Una respuesta sin confirmar no se estudia.
2. **Solo se guarda el progreso** (`study/progress.json`, `0600`). El texto se lee cada vez, así que corregir una nota corrige su tarjeta.
3. **Repetición espaciada:** SM-2 con tres respuestas (no la sabía, costó, bien). Si hay evaluación anunciada en UEDi o en clase, el siguiente repaso cae siempre antes. Máximo 10 preguntas nuevas al día, primero las del examen más cercano.
4. **`/repaso`** muestra la pregunta, luego la respuesta, y te calificas con botones. **`/simulacro [curso] [N]`** da todas las preguntas seguidas, reparte entre temas y prioriza lo que menos dominas; las respuestas salen al final. **`/dominio`** muestra el porcentaje por tema.
5. El resumen diario dice cuántas tocan hoy y el dominio de los cursos con evaluación en 7 días.

## Alternativas

- **Anki:** otra aplicación que sincronizar, y las preguntas ya están aquí.
- **Que la IA califique las respuestas abiertas:** gasta cuota y puede equivocarse; calificarse uno mismo también ayuda a recordar.

## Consecuencias

- El dominio mide la memoria sobre estas preguntas, no predice la nota.
- Las preguntas de las notas y borradores las escribió una IA: se muestra la fuente para poder comprobarlas.
- Si cambias el enunciado de una pregunta, cuenta como nueva. Las que tienen imagen no se incluyen.

## Validación

`test_study.py` y `test_bot.py`: las hojas reales de `notes/vault.py`, intervalos, topes por examen, botones viejos o ajenos y sesiones completas.
