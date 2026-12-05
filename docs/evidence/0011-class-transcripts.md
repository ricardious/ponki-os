# Evidencia 0011 — Transcripciones de clases en Drive

- Fecha: 2026-12-04. Cuenta institucional de la USAC del propietario, en solo lectura con rclone 1.75.2 (`scope=drive.readonly`).
- No se guardan aquí datos personales: solo cifras.

| Comprobación | Resultado |
|---|---|
| Acceso con la cuenta institucional | Permitido. La organización no bloqueó la autorización |
| "Compartido conmigo" | 2093 archivos: 977 videos MP4, 782 textos, documentos y PDFs |
| Grabaciones de Meet | Nombre `NNNN - CLASE MAGISTRAL/LABORATORIO CURSO - Sección S - AAAA／MM／DD HH:MM CST - Recording`. En los cursos de este semestre se comparten el video y el chat |
| Transcripción de Meet | **Va dentro del MP4** como pista de subtítulos `mov_text` en español, con el hablante entre paréntesis. En una clase real de 1 h 51 min: 1586 frases y 9667 palabras, de los 0:12 a los 111:36. Extraerla con ffmpeg tarda menos de 1 s |
| Documentos "Transcript" aparte | Solo hay 59, de un curso de abril y mayo de 2026. En las clases actuales no se comparten |
| Chats | **Todos con la descarga deshabilitada** por quien los compartió (`cannotDownloadFile`). No se usan ni se intenta eludirlo |
| Descarga del video | 532 MiB en unos 100 s. Se borra en cuanto se extrae la transcripción |
| Anonimización | Hablantes reemplazados por «Catedrático» (quien más habla) y «Estudiante N». Ningún nombre completo queda en el archivo guardado |
| Aviso de rclone | Su `client_id` compartido de Google Drive "se retira durante 2026". Habrá que crear uno propio (ADR-0018) |
| Transcripción local con whisper.cpp | No hace falta mientras Meet incluya la transcripción. Se descargaron los modelos `small-q5_1` y `large-v3-turbo-q5_0`, verificados por SHA-256, pero no se han medido |
