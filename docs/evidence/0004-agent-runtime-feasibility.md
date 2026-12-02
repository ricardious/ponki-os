# Evidencia 0004 — Viabilidad de agentes y aislamiento

- Fecha: 2026-12-02 (UTC). Fedora 45, kernel 7.3.3, SELinux *enforcing*.
- Alcance: CLI y aislamiento. **No se llamó a ningún modelo**: no se consumió suscripción ni se usaron credenciales de agentes.

## Herramientas

| Herramienta | Versión | Uso no interactivo |
|---|---|---|
| Codex CLI | 0.172.0 | `codex exec --json --ephemeral --ignore-user-config --sandbox …`; `turn.completed` documenta `usage` en tokens |
| OpenCode | 1.19.6 | `opencode run --format json --pure`; permisos por configuración, sin sandbox propio verificado |
| bubblewrap / pasta | 0.13.1 / 20261002 | Instalados |
| systemd de usuario | activo | Controladores `cpu io memory pids` |

## Cadena probada

`systemd-run --user` → `pasta` → `bwrap` → agente.

| Prueba | Resultado |
|---|---|
| `~/.ssh`, `cloud.env`, repositorios, `/run/user`, socket de Docker, `~/.codex/auth.json` | No visibles |
| Variables de entorno heredadas | Ninguna (`--clearenv`) |
| Escritura | `/workspace` escribible; `/usr` de solo lectura |
| Límite de memoria (`MemoryMax=200M`) | Proceso terminado (137) |
| Límite de tiempo (`RuntimeMaxSec`) | Termina la unidad sin procesos huérfanos |
| Red compartida (`--share-net` sin pasta) | **Insegura:** alcanza los servicios locales 55432, 5433 y 1883 |
| `pasta` con opciones por defecto | **Insegura:** alcanza 5433 y 1883 |
| `pasta -t none -u none -T none -U none --no-map-gw` con DNS reenviado | Servicios locales cerrados; internet 200 |
| Router de la red local | **Alcanzable** en 80 y 53: la LAN no queda bloqueada |
| Binario nativo de Codex, `codex sandbox -- true` y `opencode --version` dentro | Correctos |

## No verificado

- Ejecución real de un agente con modelo, formato exacto de eventos y consumo.
- Qué variables o proxy respetan Codex y OpenCode para limitar los destinos de red.
- Renovación de credenciales dentro del sandbox.
- Esquema de permisos exacto de OpenCode 1.19.6: la documentación publicada muestra dos formatos.

## Referencias

- https://developers.openai.com/codex/noninteractive
- https://opencode.ai/docs/permissions/
- https://opencode.ai/en/docs/cli
