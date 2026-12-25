# Evidencia 0005 — Cadena de aislamiento y proxy

- Fecha: 2026-12-02. Fedora 45, SELinux *enforcing*, pasta 20261002, bubblewrap 0.13.1.
- Código: `workers/local/src/ponki_worker/isolation/`. **No se llamó a ningún modelo** ni se usaron credenciales de agentes.

## Diseño comprobado

`systemd-run --user` → `pasta --splice-only -T <puerto del proxy>` → `bwrap` → proceso. La red del proceso solo tiene `lo`; el único puerto del PC accesible es el proxy CONNECT creado para esa ejecución. Sustituye las opciones de `pasta` de la [evidencia 0004](0004-agent-runtime-feasibility.md), que dejaban alcanzable el router.

| Prueba | Resultado |
|---|---|
| Router (80, 53), IP propia en la LAN, servicios locales, `169.254.169.254`, internet directo | Cerrados |
| Proxy: nombre exacto permitido en 443 | Túnel (`api.openai.com` sin credenciales → 401) |
| Proxy: otro nombre, subdominio, IP, otro puerto, otro método | 403 o 405, sin conexión saliente |
| Nombre permitido que resuelve a una dirección privada | 502, sin conexión saliente |
| `HOME` real, `/run/user`, socket de Docker, `/etc/passwd`, variables del worker | No visibles |
| `/workspace` | Solo lectura salvo petición expresa |
| Tiempo agotado con proceso que ignora SIGTERM e hijo con `setsid` | Unidad eliminada |
| Cancelación en marcha y durante el arranque | Sin unidades residuales |
| Memoria, salida excesiva | Proceso terminado; salida recortada a 8 MiB |
| Falta una herramienta o la cadena no arranca | Error propio; no se ejecuta nada fuera del aislamiento |
| `codex --version`, `codex sandbox -- echo`, `opencode --version` dentro | Correctos |

Defecto encontrado y corregido: el proxy podía bloquearse al cerrar si se cancelaba un túnel a medias.

## Límites

- El proxy no inspecciona TLS: no detecta *domain fronting* y no limita el volumen hacia un destino permitido.
- Sin cuota de disco total en `/workspace`: solo 100 MiB por archivo. El límite total se aplicará al recoger artefactos.
- Comparte kernel con el sistema; no equivale a una máquina virtual.
- El proxy escucha en `127.0.0.1` durante la ejecución: otros procesos del PC podrían usarlo, solo hacia los destinos permitidos.
- Si el worker muere de golpe, la unidad puede seguir hasta `RuntimeMaxSec`, pero sin proxy ni red.
- Las pruebas reales se omiten donde falta la cadena. Desde ADR-0032 el CI tiene un job propio que las exige (pendiente de su primera ejecución). En la PC: `PONKI_REQUIRE_ISOLATION=1 uv run pytest workers/local/tests` falla en lugar de omitirlas.
- Sin verificar: que Codex y OpenCode usen el proxy para todo su tráfico. Si no lo usan, fallarán, no escaparán.
