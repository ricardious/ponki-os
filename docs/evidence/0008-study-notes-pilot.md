# Evidencia 0008 — Piloto de notas de estudio

- Fecha: 2026-12-03. Un PDF de 15 páginas, OpenCode 1.x con `opencode-go/deepseek-v4.1-flash`, ejecución local aislada y **una sola llamada**, autorizada. No se incluye contenido del curso.

| Comprobación | Resultado |
|---|---|
| Llamada | 249 s; 10 571 tokens de entrada y 32 000 de salida, 25 401 de ellos de razonamiento |
| Final | **Cortada por el límite de salida.** La versión inicial la trató como fallo y no creó notas |
| Corrección | Se conservan los elementos completos de una respuesta cortada; se piden menos elementos |
| Recuperación | Desde el registro local, sin otra llamada: 12 conceptos, 5 ejercicios y 3 preguntas |
| Citas | 51 encontradas, 3 no. En dos, el texto extraído intercala el pie de una figura; la tercera no coincide literalmente |
| Enlaces entre notas | Ninguno roto |
| Cálculos de los 5 ejercicios | Revisados por el coordinador: correctos |
| Relaciones | Al menos una mal clasificada («es parte de» en lugar de «provoca»). Se añadió ese tipo |

También se corrigió el recuento de OpenCode: no sumaba los tokens de razonamiento, así que los totales de salida anteriores pueden estar por debajo de los reales.

## Segunda llamada, con los ajustes

Otro PDF del mismo curso, de 8 páginas, también autorizado. 237 s; 6332 tokens de entrada y 25 584 de salida. **Respuesta completa:** 8 conceptos, 4 ejercicios y 10 preguntas; 43 citas encontradas y ninguna fallida. El mapa se actualizó sin tocar las notas anteriores y no hay enlaces rotos.

El margen sigue siendo estrecho frente al límite de 32 000 tokens de salida: un PDF largo puede volver a cortarse.

## Modo `--practice`

Tercera llamada autorizada, con el PDF de la primera: 189 s; 11 298 tokens de entrada y 19 819 de salida. Respuesta completa: 12 preguntas y 5 ejercicios nuevos, 12 citas encontradas y ninguna fallida. El coordinador revisó los cálculos: correctos. No sustituyó notas anteriores; varios ejercicios repiten el tipo de problema con otros datos.

**No probado:** PDF de más de 15 páginas ni Codex. La revisión de todas las notas corresponde al propietario.
