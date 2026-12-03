# Evidencia 0007 — Acceso académico a UEDi/Moodle

- Fecha: 2026-12-02. La investigación usó solo páginas públicas y, ya con autorización, la consulta pública de configuración móvil. La prueba con cuenta real está al final.
- El propietario confirmó que UEDi es la de Ingeniería, USAC, y que su calendario permite exportar.

## Observado en el sitio

| Hecho | Fuente |
|---|---|
| El campus es Moodle. El enlace a la app lleva `version=2024100714.03`, numeración de la rama 4.5 (inferido del número) | [Campus](https://uedi.ingenieria.usac.edu.gt/campus/) |
| Acceso con usuario y contraseña o con «SSO FIUSAC» (OAuth 2) | Campus |
| Enlaza «Obtener la App Mobile» con la app oficial de Moodle. | Campus |
| **Servicio móvil activo:** `tool_mobile_get_public_config`, sin sesión, devuelve `enablewebservices=1`, `enablemobilewebservice=1`, `typeoflogin=3` | API pública |
| El resumen público de conservación de datos no define ningún plazo | [Resumen](https://uedi.ingenieria.usac.edu.gt/campus/admin/tool/dataprivacy/summary.php) |
| `robots.txt` responde 404: ni permite ni prohíbe | Sitio |
| Políticas v1.0 de 2014: Moodle es la plataforma oficial (art. 7). En los artículos leídos y por palabras clave no aparecen reglas sobre automatización, API ni clientes de terceros. Puede estar desactualizado | [PDF](https://uedi.ingenieria.usac.edu.gt/web/politicas.pdf) |

No se encontró una norma oficial de USAC o Ingeniería sobre uso de IA por estudiantes. **No encontrarla no equivale a permiso.**

## Opciones según la documentación de Moodle

| Opción | Qué ofrece | Límites |
|---|---|---|
| Calendario iCal | Eventos con fecha, mediante una URL propia del usuario, sin sesión | Sin notas ni materiales; la URL es un secreto. Sin URL por curso. No se documenta cómo restablecerla |
| Servicio web móvil | Cursos y contenidos; según un resumen menos fiable, también tareas, notas y entregas | Lo habilita el administrador, que fija la duración del token. Que funcione para la app no significa que autorice otros clientes |
| Playwright local | Lo que el usuario ve en su navegador | Frágil ante cambios; guarda una sesión completa; sin norma que lo autorice |

Fuentes: [app para administradores](https://docs.moodle.org/en/Moodle_app_guide_for_admins), [claves de seguridad](https://docs.moodle.org/en/Security_keys), [exportar calendario](https://docs.moodle.org/en/Calendar_export), [funciones de servicios web](https://docs.moodle.org/dev/Web_service_API_functions) (página antigua, 3.11), [app](https://moodledev.io/general/app).

## No verificado

- Cuánto dura el token.
- Si UEDi permite clientes propios o automatización.
- Las reglas de IA y de entrega de cada curso.
- Los términos que solo se muestran tras iniciar sesión.

## Implementación

Cliente de solo lectura en `workers/local/src/ponki_worker/academic/`. Flujo del token, funciones y campos tomados del código de [Moodle 4.5](https://github.com/moodle/moodle/tree/MOODLE_405_STABLE) (`admin/tool/mobile/launch.php`, `lib/db/services.php` y las clases externas). Pruebas automáticas contra un Moodle simulado.

## Prueba con la cuenta real (2026-12-02)

El propietario inició sesión en su navegador. No se registran datos de la cuenta.

| Comprobación | Resultado |
|---|---|
| `login` | Correcto; sesión 0600 |
| Primer `sync` | Correcto en unos 5 minutos: cursos, tareas, notas y materiales, sin avisos |
| Segundo `sync`, sin repetir tareas cerradas hace más de 60 días | 148 s, 0 cambios, 0 avisos |
| `download` de un curso, dos veces | Archivos completos, 0600; la segunda vez no repitió ninguno |
| `upcoming`: línea de tiempo del tablero (`core_calendar_get_action_events_by_timesort`) | Correcto: incluye cuestionarios, foros y recursos, además de tareas |
