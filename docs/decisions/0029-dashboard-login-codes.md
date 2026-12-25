# ADR-0029: Dashboard Sign-in with One-use Codes

## Estado

**Accepted** por el propietario (2026-12-24). El propietario pidió entrar al dashboard sin copiar el token en cada equipo. Implementado y probado en local; pendiente aplicar la migración `0007` en Neon, desplegar y usarlo desde Telegram. Amplía [ADR-0005](0005-authentication-and-authorization.md) y [ADR-0025](0025-hybrid-dashboard.md).

## Contexto

El dashboard pedía el token de administrador en cada equipo y pestaña. Ese token no vence, no se puede revocar por equipo y permite emitir otras credenciales: copiarlo a varios sitios es incómodo y arriesgado.

## Decisión

1. **Código de un solo uso.** El bot (`/entrar`) o la PC (`ponki dashboard open`) piden a la API un código de 10 caracteres (50 bits), válido 5 minutos. Pedir otro anula el anterior.
2. **Sesión.** El dashboard cambia el código por un token `pks_` de 30 días, distinto por equipo. Se guarda en `localStorage`; el token `pka_` sigue solo en `sessionStorage`.
3. **Menos privilegios.** Una sesión administra trabajos, aprobaciones y cuestionarios, pero no puede crear códigos, cerrar las demás sesiones ni registrar workers (`Access.ADMIN_ROOT`): así, robarla no permite crear credenciales que sobrevivan a su revocación.
4. **Revocación.** «Cerrar sesión» revoca la del equipo. `/cerrarsesiones` revoca todas.
5. **Enlace.** El código va en el fragmento (`#login=`), que el navegador no envía al servidor, y se borra de la barra al leerlo. El enlace nunca elige a qué API se envía el código.
6. **Puente local.** `ponki dashboard open` crea además un secreto de un uso (`dashboard.pair`, 0600, guardado como hash). El navegador lo cambia en `POST /local/pair` por el token del puente, que no aparece en la URL, el historial ni la lista de procesos. Solo se acepta desde un origen permitido.
7. **CSP** en Cloudflare Pages: solo scripts propios y conexiones a la API y a loopback.

Todo se guarda en `dashboard_sessions` como HMAC. El canje es un único `UPDATE` condicional: de varios intentos simultáneos solo gana uno.

## Alternativas

- **Token admin en `localStorage`:** un robo sería permanente.
- **Cookies `HttpOnly`:** el dashboard y la API están en dominios distintos y los navegadores bloquean las cookies de terceros.
- **Passkeys u OIDC:** mejores contra el phishing, pero añaden dependencias. Se pueden reconsiderar.

## Consecuencias

- Quien controle el Telegram del propietario puede entrar al dashboard. Antes ya podía aprobar resultados (ADR-0016).
- Un script malicioso en el dashboard podría leer la sesión; la CSP y la revocación lo limitan.
- La API usa la base de datos en cada petición con sesión.
- Un dashboard propio en otro dominio de API debe ajustar la CSP.
- Rotar el token admin no cierra las sesiones: usa `/cerrarsesiones`.

## Validación

Pruebas unitarias, PostgreSQL 18 real (canje concurrente, vencimiento, revocación, privilegios) y un recorrido en Chrome con API, base y puente desechables: código escrito, enlace con emparejamiento y cierre de sesión. Pendiente: producción y Telegram real.
