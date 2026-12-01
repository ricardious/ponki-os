# PonkiOS — Development Roadmap

- Versión: 0.0.0
- Fase activa: Foundation
- Estado: en curso — Foundation/coordinador completado salvo validación cloud; workstreams 01–04 desbloqueados ([WORKSTREAMS.md](WORKSTREAMS.md))

## Fase 1 — Foundation (v0.1.0)

Progreso detallado por módulo y criterios: [PROGRESS.md](PROGRESS.md). Aquí solo se marcan tareas integradas en `main`.

### 00 — Foundation / coordinador
- [x] Inspeccionar entorno y verificar documentación oficial. ([evidencia 0001](evidence/0001-runtime-feasibility.md))
- [ ] Probar FastAPI + Python Workers + Hyperdrive + asyncpg + PostgreSQL; registrar evidencia y bloqueos. No desplegar sin autorización.
  - [x] Local: workerd (`pywrangler dev`) + binding Hyperdrive local + asyncpg 0.31 Pyodide + PostgreSQL 18, transacción y `SKIP LOCKED`.
  - [x] Bloqueo de empaquetado editable identificado y resuelto con `UV_NO_EDITABLE=1` ([ADR-0003](decisions/0003-runtime-and-packaging.md)).
  - [ ] Cloudflare + Hyperdrive + Neon reales (requiere autorización y cuentas del propietario).
- [x] Inicializar monorepo y uv; verificar empaquetado de contratos compartidos.
- [x] Configurar Ruff y Pytest.
- [x] Definir contratos Pydantic, interfaces de repositorio y endpoints compartidos. ([CONTRACTS.md](CONTRACTS.md))
- [x] Definir estrategia de autenticación, reservas y estados ([ADR-0005](decisions/0005-authentication-and-authorization.md), [ADR-0006](decisions/0006-job-lifecycle-leases-idempotency.md)); pendiente de revisión del propietario.

### 01 — Backend (después de contratos)
- [ ] Implementar FastAPI, health, status y endpoints de workers/jobs.
- [ ] Implementar autenticación, enrollment y autorización por propietario/reserva.
- [ ] Añadir servicios, validación de errores y pruebas unitarias.

### 02 — PostgreSQL (después de contratos)
- [ ] Crear migraciones Alembic para users, workers, worker_tokens, jobs y job_events.
- [ ] Implementar repositorios asyncpg, SQL parametrizado y transacciones.
- [ ] Implementar idempotencia, adquisición atómica, heartbeat de reserva, reintentos y recuperación.
- [ ] Implementar auditoría y cancelación.
- [ ] Validar restricciones e índices con PostgreSQL real.

### 03 — Worker local (después de contratos)
- [ ] Implementar registro, HTTPX, polling, heartbeat y claim.
- [ ] Implementar handler echo y reporte de resultados.
- [ ] Implementar backoff, timeout, reconexión, concurrencia limitada y cancelación cooperativa.
- [ ] Implementar CLI Typer/Rich y pruebas con mocks.

### 04 — Infraestructura (después de Foundation)
- [ ] Preparar Pywrangler y binding Hyperdrive sin caché SQL.
- [ ] Separar dependencias runtime/migraciones/worker.
- [ ] Documentar Neon, variables y secretos, sin crear credenciales reales.
- [ ] Preparar PostgreSQL de pruebas y Docker Compose opcional para desarrollo.
- [ ] Configurar GitHub Actions con PostgreSQL de servicio, lint y pruebas.
- [ ] Revisar cuotas, polling adaptativo y alternativas de hosting si hay bloqueos.

### 05 — Integración (después de 01–04)
- [ ] Integrar cambios revisados con autorización del propietario.
- [ ] Validar end-to-end echo y persistencia en PostgreSQL real.
- [ ] Validar dos conexiones concurrentes, expiración y recuperación de reserva.
- [ ] Validar idempotencia, cancelación y rechazo de resultados obsoletos.
- [ ] Validar permisos, ausencia de secretos, aislamiento y logs.
- [ ] Actualizar documentación de instalación y ejecución con comandos probados.
- [ ] Registrar resultado de viabilidad cloud. Si no se puede probar por falta de permisos, mantener pendiente.

### Criterios de aceptación

Un administrador autenticado crea un trabajo echo, PostgreSQL lo conserva, un worker autorizado lo adquiere y ejecuta, la API devuelve el resultado persistido. La desconexión no pierde trabajos, dos workers no poseen simultáneamente la misma reserva vigente y los resultados obsoletos o ajenos son rechazados. Migraciones reproducibles, CI y pruebas reales de PostgreSQL; evidencia de compatibilidad cloud antes de declararla validada.

## Fase 2 — Agent Engine (v0.2.0)
- [ ] Interfaz común de agentes.
- [ ] Adaptadores Codex y OpenCode.
- [ ] Ejecución aislada, límites de tiempo y cancelación.
- [ ] Logs, resultados y artefactos.
- [ ] Flujo de aprobación humana.

## Fase 3 — Academic Integrations (v0.3.0)
- [ ] Investigar acceso autorizado a UEDi/Moodle.
- [ ] Implementar Playwright local si procede.
- [ ] Gestionar sesiones locales.
- [ ] Sincronizar cursos, tareas, fechas, calificaciones y materiales permitidos.
- [ ] Preparar y verificar entregas autorizadas.

## Fase 4 — Communications (v0.4.0)
- [ ] Telegram: bot, notificaciones y comandos.
- [ ] Aprobaciones autenticadas.
- [ ] Evaluar e integrar WhatsApp autorizado.

## Fase 5 — Academic Intelligence (v0.5.0)
- [ ] Integrar Google Calendar, Meet y Drive.
- [ ] Recuperar transcripciones autorizadas.
- [ ] Generar resúmenes y extraer tareas y fechas.
- [ ] Base de conocimiento y planificación por curso.
- [ ] Evaluar pgvector si la búsqueda semántica lo justifica.

## Fase 6 — Dashboard (v0.6.0)
- [ ] Inicializar React, Vite, TypeScript y Tailwind.
- [ ] Autenticación, overview, cursos, tareas y calendario.
- [ ] Gestión de agentes, workers, integraciones y aprobaciones.
- [ ] Conocimiento, actividad y ajustes.

## Fase 7 — Production (v1.0.0)
- [ ] Validación integral, revisión de seguridad y cuotas.
- [ ] Monitoreo, copias de seguridad y recuperación.
- [ ] Despliegue autorizado, documentación y release estable.

## Reglas

Completar fase actual antes de avanzar. Paralelizar solo tareas independientes; un coordinador actualiza archivos compartidos y roadmap. Marcar únicamente tareas verificadas. Documentar bloqueos y decisiones. No desplegar, fusionar main ni contratar servicios sin autorización.
