# ADR-0025: Hybrid Control-Plane and Local-First Dashboard

## Estado

**Proposed** (2026-12-05). Abre la Fase 6 (Dashboard, v0.6.0) autorizada por el propietario ([ROADMAP.md](../ROADMAP.md), [PROJECT_SPEC.md](../PROJECT_SPEC.md) §14).

## Contexto

PonkiOS mantiene una separación estricta de datos ([ADR-0011](0011-academic-access-and-data.md), [ADR-0013](0013-study-notes.md), [ADR-0018](0018-class-transcripts-from-drive.md)):

- **Plano de control en la nube (`apps/api`, Vercel + Neon):** estado del sistema, workers, cola de trabajos (`echo`, `agent_codex`, `agent_opencode`), metadatos de artefactos y aprobaciones humanas ligadas a `result_sha256`.
- **Datos académicos privados en la PC (`workers/local`):** instantánea de UEDi (`snapshot.json`), fechas anunciadas en clase (`notices.json`), transcripciones, base de conocimiento en Obsidian (`scan_course`), plan semanal y sesiones locales (UEDi, Telegram, Drive, OpenCode/Codex).

El dashboard web (`apps/dashboard`) debe ofrecer una interfaz única en dark mode (responsive; identidad visual «terminal fósforo», ver Nota de diseño) con React, TypeScript, Vite, Tailwind CSS y TanStack Query, sin mostrar nunca datos simulados como reales ([PROJECT_SPEC.md](../PROJECT_SPEC.md) §14) y sin romper la privacidad local de los datos académicos.

## Decisión

### 1. Stack de `apps/dashboard`

- **React 19 + TypeScript (estricto) + Vite + Tailwind CSS v4 + TanStack Query v5 + Lucide icons.**
- **Pruebas:** Vitest + Testing Library + jsdom.
- **CI:** trabajo `dashboard` en `.github/workflows/ci.yml` (`npm ci`, `typecheck`, `test`, `build`).

### 2. Arquitectura híbrida de datos (en dos entregas)

1. **Entrega 1 (este ADR + `apps/dashboard`):**
   - Cliente HTTP tipado contra los contratos exactos de `packages/contracts` (`GET /health`, `GET /api/v1/status`, `GET /api/v1/workers`, `POST /api/v1/workers/register`, `GET/POST /api/v1/jobs`, `/cancel`, `/artifacts`, `/approve`, `/reject`).
   - **Autenticación segura en navegador:** el propietario introduce la URL de la API (por defecto `/api-proxy` en desarrollo local con Vite o su URL de API) y su token de administrador (`pka_…`), que se valida contra `GET /api/v1/status` y se conserva solo en `sessionStorage` de la pestaña (se limpia al cerrar sesión o la pestaña; nunca se registra en consola ni se incrusta en el bundle).
   - **Vistas en vivo del plano de control:** Overview, Aprobaciones (con verificación de `result_sha256` y metadatos de artefactos), Agentes y Trabajos (creación, inspección y cancelación), Workers (estado online/offline y registro), Actividad y Ajustes.
   - **Vistas académicas locales:** muestran un estado honesto indicando que requieren el puente local (`ponki dashboard`) porque los datos académicos nunca se suben a Neon.
2. **Entrega 2 (siguiente PR):**
   - Puente HTTP local solo en loopback (`ponki dashboard` en `127.0.0.1`, con token privado 0600 y validación de `Host`/`Origin` como [ADR-0019](0019-live-class-captions.md)), exponiendo en solo lectura `snapshot.json`, `notices.json` deduplicados, `scan_course`, `build_weekly_plan` y estado de integraciones locales para encender en vivo las vistas de **Cursos, Tareas, Calendario, Conocimiento e Integraciones**.

### 3. Reglas de seguridad

- Ningún secreto ni token de producción se versiona ni se embebe en `apps/dashboard`.
- Todo texto proveniente de trabajos o agentes se renderiza como texto plano en React (sin `dangerouslySetInnerHTML`), tratándolo como dato no confiable.
- Aprobar o rechazar siempre envía el `subject_sha256` exacto revisado en pantalla y exige confirmación explícita antes de crear ejecuciones de agentes (que consumen suscripción).

## Alternativas

- **Subir cursos, notas y calificaciones a Neon para servirlos desde `apps/api`:** descartado porque contradice [ADR-0011](0011-academic-access-and-data.md) y [ADR-0013](0013-study-notes.md).
- **Rellenar las secciones académicas con datos de ejemplo mientras se construye el puente local:** descartado explícitamente por [PROJECT_SPEC.md](../PROJECT_SPEC.md) §14 («No mostrar datos simulados como reales»).
- **Guardar el token admin en `localStorage` permanente:** mayor exposición ante extensiones o sesiones compartidas; `sessionStorage` limita el alcance a la pestaña activa.

## Consecuencias

- El plano de control completo (estado, workers, agentes, trabajos y aprobaciones) queda utilizable desde el navegador en la primera entrega.
- Para consultar datos académicos en el navegador hará falta ejecutar `ponki dashboard` en la PC (Entrega 2); sin él, el resto del dashboard sigue funcionando con honestidad.
- En desarrollo local (`vite dev`), el proxy `/api-proxy` evita necesitar cambios de CORS en `apps/api` hasta decidir el dominio final del dashboard en producción.

## Validación

1. Pruebas automatizadas en `apps/dashboard`:
   - cliente HTTP (manejo de `ApiError`, cabeceras `Authorization` y `X-Request-ID`);
   - pantalla de autenticación (validación contra `/api/v1/status`, rechazo de 401, cierre de sesión);
   - vistas de Overview, Aprobaciones (envío de `subject_sha256` al aprobar/rechazar), Agentes/Trabajos (creación y cancelación), Workers y estado honesto de secciones locales.
2. Compilación de producción (`npm run build`), verificación estricta de tipos (`npm run typecheck`) y CI en GitHub Actions.
3. **Pendiente:** prueba con la API real desplegada y Entrega 2 (`ponki dashboard` loopback bridge).

## Referencias

[PROJECT_SPEC.md](../PROJECT_SPEC.md), [ROADMAP.md](../ROADMAP.md), [CONTRACTS.md](../CONTRACTS.md), [ADR-0005](0005-authentication-and-authorization.md), [ADR-0010](0010-agent-jobs-approvals-artifacts.md), [ADR-0011](0011-academic-access-and-data.md), [ADR-0019](0019-live-class-captions.md).

## Nota de diseño (2026-12-06)

El propietario descartó la paleta inicial violeta y azul eléctrico por genérica. La identidad visual pasa a «terminal fósforo» en rojo, su color favorito: fondos grafito cálido, rojo fósforo (`#FF3B3B`) para la marca, las acciones principales y lo que requiere tu decisión; verde CRT (`#7CFF9B`) reservado para señales en vivo (en línea, en curso), y magenta (`#FF4FA3`) para errores, para que no se confundan con el rojo de marca. El logotipo son dos nodos enlazados (la nube y tu PC). Usa IBM Plex Mono en títulos y estados e IBM Plex Sans en el cuerpo. Los tokens viven en `apps/dashboard/src/index.css`; las vistas no usan colores hex fijos.

La presentación también cambió a una **consola estilo tmux**: no hay barra lateral; las secciones son ventanas numeradas en la barra superior (teclas `0`-`9`, `,` para ajustes), cada bloque es un panel con el título insertado en el marco, una línea de estado fija abajo muestra nube, PC, aprobaciones pendientes y hora, y `:` o `Ctrl K` abre una paleta de comandos. Aprobar o rechazar sigue requiriendo los botones explícitos de la ventana de aprobaciones; ningún atajo de teclado aprueba resultados.
