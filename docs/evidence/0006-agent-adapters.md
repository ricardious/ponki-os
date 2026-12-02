# Evidencia 0006 — Adaptadores de Codex y OpenCode

- Fecha: 2026-12-02. codex-cli 0.172.0 y OpenCode 1.19.6, binarios reales dentro del aislamiento ([0005](0005-agent-isolation.md)).
- **Salvo la ejecución real indicada abajo, ningún modelo ni credencial real.** Un servidor falso dentro del propio aislamiento respondía como modelo; los destinos externos estaban cerrados.

| Comprobación | Resultado |
|---|---|
| Sin destinos permitidos, ambos CLI | El proxy rechaza sus conexiones; ninguno sale por otra vía |
| Codex `read-only`: comando que escribe en `/workspace` y en `CODEX_HOME` | Ambos rechazados |
| Codex `workspace-write`: los mismos | Solo `/workspace` |
| Codex: red desde un comando del modelo, incluso a `127.0.0.1` | Rechazada |
| Codex: lectura de `CODEX_HOME` desde un comando del modelo | **Permitida** (ver límites) |
| Codex: herramientas ofrecidas tras desactivar funciones | `exec_command`, `write_stdin`, `request_user_input`, `view_image`; sin subagentes |
| OpenCode solo lectura / escritura | `glob`, `grep`, `read` / además `edit`, `write`; nunca shell ni web |
| OpenCode con `--title` fijo | Sin la llamada extra que genera el título |
| Ejecución completa por adaptador y modo | Resumen, tokens y artefactos correctos |

El formato de eventos y los permisos se tomaron de estas salidas. La documentación publicada de OpenCode describe la versión 2, con otro esquema de permisos: el adaptador exige 1.x.

## Recorrido completo en local

API (uvicorn, rol `ponki_app`), PostgreSQL 18 desechable con la migración 0002 y worker reales; aislamiento real y **Codex simulado** por un script.

| Caso | Resultado |
|---|---|
| Escritura → `approve` | `WAITING_APPROVAL` → `COMPLETED`; artefacto en la PC con hash verificado |
| Lectura → `reject` | `REJECTED` |
| `--no-approval` | `COMPLETED` directo |
| Cancelar en marcha | `CANCELLED`; el agente se detuvo 38 s después, en el siguiente heartbeat de la reserva |
| Log del worker | Sin tokens ni prompts |

## Ejecución real de Codex

Una sola, autorizada por el propietario: API y PostgreSQL locales, sesión propia de PonkiOS, `read_only`, prompt «Responde únicamente: hola».

| Dato | Valor |
|---|---|
| Resultado | `hola`; `WAITING_APPROVAL` al primer intento |
| Duración | 4,1 s |
| Tokens de entrada / salida | 11 496 / 5; casi toda la entrada son instrucciones propias de Codex |
| Red | Suficiente con los destinos permitidos; `ab.chatgpt.com` rechazado sin afectar |
| Sesión | Sin cambios; no hubo renovación de tokens |

## Ejecución real de OpenCode

Una sola, autorizada por el propietario, con el mismo entorno local y prompt. Modelo `opencode-go/deepseek-v4.1-flash`, único destino `opencode.ai`.

| Dato | Valor |
|---|---|
| Resultado | `hola`; `WAITING_APPROVAL` al primer intento |
| Duración | 4,6 s |
| Tokens | 3 167 de entrada (1 792 en caché) y 4 de salida; coste informado 0,0002 USD |
| Red | `registry.npmjs.org` rechazado sin afectar |

OpenCode guarda Zen (`opencode`) y Go (`opencode-go`) como proveedores distintos. `agent status` comprueba ahora que exista sesión para el proveedor del modelo. En esta PC ambas entradas usan la misma clave. El resumen de esa ejecución informó 1 375 tokens de entrada: el adaptador no sumaba la caché; corregido después.

## Protección de la sesión

Cada ejecución recibe una copia temporal de `auth.json`. Al terminar solo se recupera ese archivo, si sigue siendo un JSON válido: nada más que escriba el agente persiste. Los valores de la sesión se eliminan del resumen antes de enviarlo a la API.

## Límites

- Un comando del modelo en Codex puede leer la copia de la sesión. No tiene red, pero la salida del comando llega al proveedor del modelo. La redacción del resumen solo detecta copias literales; los artefactos no se redactan y permanecen en la PC.
- El log completo queda en `~/.local/share/ponki/logs/` (0600) y se borra a los 30 días cuando se ejecuta otro trabajo de agente. Puede contener el prompt.
- Reiniciar el worker durante una ejecución la da por fallida tras 30 s; no se reintenta.
- Si el proceso muere mientras renueva la sesión, puede hacer falta iniciar sesión otra vez.

## No verificado

- Codex real en `workspace_write`, con una tarea larga o con renovación de tokens.
- OpenCode real en `workspace_write` o con otro proveedor.
