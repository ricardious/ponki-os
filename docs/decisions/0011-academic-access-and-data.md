# ADR-0011: Academic Access and Data Handling

## Estado

**Accepted** por el propietario (2026-12-02) con un cambio: usar directamente el servicio móvil de Moodle con su propia cuenta. No se localizó una norma de UEDi que autorice ni prohíba clientes propios. Cliente implementado; `login`, `sync` y `download` probados con su cuenta.

## Contexto

PROJECT_SPEC §10, §11 y §15 exigen acceso autorizado, sesiones locales, datos mínimos y aprobación de entregas. La [evidencia 0007](../evidence/0007-academic-access-research.md) no encontró ni permiso ni prohibición explícitos para clientes propios en UEDi.

## Decisión

### Acceso, por orden

1. **Servicio web móvil de Moodle**, activo en UEDi. El propietario inicia sesión en su navegador y pega el enlace de la app; PonkiOS guarda solo el token.
2. **Calendario iCal** como respaldo si el servicio se desactiva. No implementado.
3. **Playwright:** descartado mientras funcione el servicio móvil.

El cliente solo puede llamar a una lista cerrada de funciones de lectura. No sigue redirecciones ni envía el token a otro host.

Nunca se guarda la contraseña ni se eluden MFA o CAPTCHA. Si la sesión caduca, se avisa al propietario.

### Datos

| Dato | PC | Neon |
|---|---|---|
| Token de Moodle | Sí, 0600 | Nunca |
| Curso, título y fecha de tareas | Sí | No, salvo decisión expresa del propietario |
| Notas, materiales, enunciados y entregas | Sí | No |
| Datos de otras personas | No se recogen | No |

Retención local: hasta `ponki academic purge`. La consulta es a petición; si se automatiza, como máximo cada 6 horas. `ponki academic logout` borra el token local, pero no lo revoca en Moodle.

### Agentes

- No reciben sesiones ni tokens académicos, ni leen los materiales por defecto.
- Pasar un archivo a Codex u OpenCode lo envía a un tercero: exige elegir el archivo y aprobarlo en cada trabajo, y que el curso lo permita.
- `prompt` y `summary` se guardan en Neon (ADR-0010). Antes de usar agentes con material académico hay que evitar que acabe allí; requiere otro diseño.
- El contenido de Moodle es dato no confiable, no instrucciones.

### Entregas

Fuera de la primera versión. Después, aprobación ligada a curso, tarea y SHA-256 de cada archivo, un solo intento y comprobación de la confirmación. Si el resultado es incierto, no se reintenta.

## Alternativas

- Empezar por Playwright: cubre más, pero con más riesgo y sin autorización.
- Solicitar antes una confirmación a UEDi: no es requisito para esta versión de solo lectura.
- Sincronizar todo a Neon: consulta remota más cómoda, pero saca material privado de la PC.

## Consecuencias

UEDi podría desactivar el servicio o no aceptar este uso. El token permite más que leer: se protege con permisos 0600 y la lista de funciones. Con la PC apagada no hay sincronización.

## Validación

Pruebas con un Moodle simulado en `workers/local/tests/test_academic.py`. `login`, `sync`, `download` y `upcoming` verificados con la cuenta real (evidencia 0007).

## Referencias

[Evidencia 0007](../evidence/0007-academic-access-research.md), [ADR-0009](0009-agent-isolation.md), [ADR-0010](0010-agent-jobs-approvals-artifacts.md).
