# ADR-0035: Learned Teacher Phrases

## Estado

**Accepted** por el propietario (2026-12-24). Falta medirlo con clases reales.

## Contexto

Los avisos en vivo buscan palabras fijas, sin IA. Cada catedrático deja cosas a su manera («me traen resuelto», «eso lo ven en su casa») y esas frases se escapaban.

## Decisión

1. **La IA propone, sin llamadas extra.** La consulta que busca fechas al terminar una clase devuelve también hasta 8 frases con las que el catedrático dejó algo.
2. **Un script decide.** Conserva las que el catedrático dijo literalmente, de 2 a 6 palabras, con alguna palabra con significado y dichas 4 veces como máximo en esa clase. Lo que se repite más es muletilla.
3. **Se guardan por curso**, con el número de clases en que aparecieron. Si pasan de 40, quedan las más repetidas y recientes.
4. **En la siguiente clase** se buscan junto con las palabras fijas, sin IA.
5. `/frases` las muestra y `/frases quitar N` elimina una para siempre.
6. La lista fija también reconoce plurales y frases comunes («para la próxima», «me traen», «no se les olvide»).

## Alternativas

- **Preguntar a la IA cada pocos minutos:** entiende mejor, pero cuesta unas 10 llamadas más por clase.
- **Contar las palabras más repetidas sin IA:** encuentra los temas y las muletillas, no los anuncios.

## Consecuencias

- La primera clase de cada curso solo usa la lista fija.
- Solo aprende de clases seguidas en vivo o en las que se buscaron fechas.
- Habrá avisos de más. Una frase dicha por el catedrático solo sirve para buscar texto: nunca es una instrucción para la IA.

## Validación

`test_phrases.py`, `test_notices.py`, `test_live.py` y `test_bot.py`.
