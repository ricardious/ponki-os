# ADR-0009: Agent Isolation on the Local Worker

## Estado

**Accepted** por el propietario (2026-12-01). Cadena, proxy y adaptadores implementados; Codex ejecutado con un modelo real; falta OpenCode. Evidencia: [0004](../evidence/0004-agent-runtime-feasibility.md) , [0005](../evidence/0005-agent-isolation.md) y [0006](../evidence/0006-agent-adapters.md).

## Contexto

Un agente ejecuta comandos elegidos por un modelo en la PC del propietario. Un directorio por trabajo no es aislamiento (PROJECT_SPEC §10).

## Decisión

1. **Cadena por trabajo:** unidad transitoria de `systemd --user` (memoria, procesos y tiempo) → `pasta` estricto (red) → `bwrap` (archivos, entorno, PID) → agente. Si falta una pieza, el worker no anuncia la capacidad: no existe modo sin aislamiento.
2. **Archivos:** `/usr` de solo lectura, `HOME` temporal y un `/workspace` nuevo por trabajo. Sin acceso al `HOME` real, repositorios, sockets ni credenciales de PonkiOS.
3. **Red:** solo los destinos del proveedor del modelo, mediante un proxy local con lista permitida y sin ruta directa. La LAN y los servicios locales deben quedar inaccesibles. Es criterio de aceptación: con `pasta` solo, el router sigue alcanzable. Resuelto con `pasta --splice-only` y un único puerto, el del proxy.
4. **Credenciales del agente:** una sesión propia para PonkiOS en un directorio separado, nunca `~/.codex` ni la configuración personal de OpenCode.
5. **Codex:** `--sandbox read-only` o `workspace-write`, con red desactivada para los comandos del modelo, `--ephemeral` e `--ignore-user-config`.
6. **OpenCode:** herramientas de shell y acceso externo denegados al principio; solo lectura y edición en `/workspace`. Nunca `--auto`.
7. **Prohibido:** `--dangerously-bypass-approvals-and-sandbox`, `--dangerously-bypass-hook-trust` y `danger-full-access`.
8. **Cancelación:** detener la unidad de systemd elimina todo el árbol de procesos.

## Alternativas

- Podman sin root: viable, pero añade imágenes que mantener. Queda como plan B.
- Solo el sandbox de Codex: no cubre OpenCode ni las credenciales.
- Máquina virtual: mayor aislamiento y coste; reconsiderar al procesar contenido no confiable (Fase 3).

## Consecuencias

- Linux únicamente. `pasta` y `bwrap` comparten kernel con el sistema: no equivale a una máquina virtual.
- El proceso del agente puede leer su propia credencial; por eso se separa y se limita la red.

## Validación pendiente

Sesión separada y una ejecución real mínima por agente, **previo aviso al propietario por el consumo**.
