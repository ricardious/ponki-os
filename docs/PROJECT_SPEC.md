# PonkiOS — Personal Academic Intelligence System

**Estado:** especificación inicial; implementación pendiente.

## 1. Rol y objetivo

Actúa como arquitecto de software senior y desarrollador full-stack especializado en Python, FastAPI, PostgreSQL, automatización, seguridad y sistemas distribuidos. Diseña PonkiOS (Personal Orchestration Network for Knowledge and Intelligence), una asistente académica personal con plano de control cloud y ejecución local. Sigue `AGENTS.md` y la fase activa de `ROADMAP.md`.

## 2. Alcance funcional

- Sincronizar cursos, tareas, fechas, materiales y calificaciones de UEDi.
- Recuperar transcripciones autorizadas de Google Meet y generar apuntes y material de estudio.
- Asociar eventos de Calendar, archivos de Drive y conocimiento a los cursos.
- Delegar trabajos a Codex y OpenCode; ejecutar herramientas y scripts locales permitidos.
- Recibir instrucciones y enviar notificaciones por Telegram y WhatsApp.
- Gestionar proyectos, preparar entregables, solicitar aprobación explícita antes de entregarlos y verificar el resultado.
- Mantener historial, trazabilidad, estado de trabajos y una interfaz web de control.

Todas estas capacidades son objetivos futuros, no funcionalidades existentes.

## 3. Principios

Monorepo modular, Python como lenguaje principal, servicios gratuitos cuando sea posible, mínimo privilegio, dependencias justificadas, contratos compartidos, pruebas reproducibles. No Kubernetes, Redis, modelos locales ni microservicios innecesarios en la primera versión. No abrir puertos de la PC. No introducir servicios de pago ni desplegar externamente sin autorización. Respetar las políticas de las plataformas y las reglas académicas.

## 4. Stack tecnológico

| Componente | Elección |
|---|---|
| Backend | Python + FastAPI + Pydantic; versión de Python compatible con el runtime, preferencia 3.13 |
| Base de datos | PostgreSQL, proveedor cloud preferido Neon |
| Acceso a datos | asyncpg y repositorios SQL parametrizados |
| Migraciones | Alembic, ejecutado en CPython convencional; SQLAlchemy solo como dependencia de migraciones si procede |
| Cloud | Vercel Functions (ADR-0008); Cloudflare Python Workers + Hyperdrive sin caché SQL hasta validar Vercel |
| Desarrollo local API | Uvicorn, PostgreSQL de desarrollo separado o Docker Compose opcional |
| Frontend (futuro) | React, TypeScript, Vite, Tailwind CSS, TanStack Query; Cloudflare Pages o Static Assets |
| Worker local | Python, uv, HTTPX, asyncio, Pydantic, Typer, Rich, Playwright (fase 3) |
| Agentes | Codex CLI y OpenCode CLI; adaptadores extensibles |
| Calidad | Ruff, Pytest, GitHub Actions, Conventional Commits |
| Archivos | Google Drive o almacenamiento local, según permisos |

PostgreSQL es una decisión aceptada. Neon, Cloudflare e Hyperdrive son la combinación preferida, pendiente de validar en el entorno real. No utilizar un ORM asíncrono de SQLAlchemy en Python Workers: la documentación vigente indica que no está soportado. No instalar SQLAlchemy ni Alembic como dependencias del runtime cloud si no son necesarios. Usar ASGI de Cloudflare en producción y no Uvicorn dentro de Workers.

Verificar FastAPI, Pydantic, asyncpg, empaquetado y Hyperdrive antes de implementar la cola. Para Hyperdrive con Python Workers, la documentación exige `compatibility_date` de 2026-09-08 o posterior. Si falla la prueba, documentar el bloqueo y proponer un hosting de FastAPI convencional, sin sustituir PostgreSQL ni contratar servicios automáticamente.

## 5. Arquitectura híbrida

```mermaid
flowchart TD
    UI[Dashboard y canales de mensajería] --> API[FastAPI / Cloudflare Python Workers]
    API --> HD[Hyperdrive sin caché SQL]
    HD --> PG[(PostgreSQL / Neon)]
    PC[Worker local Python] -->|HTTPS saliente: polling y resultados| API
    PC --> AG[Codex / OpenCode]
    PC --> PW[Playwright / sesiones locales]
    PC --> FILE[Archivos y proyectos]
```

**Cloud:** API, autenticación, contratos, persistencia, coordinación, auditoría, recepción de webhooks, programación mediante Cron Triggers y notificaciones. Sin procesos residentes ni navegadores/agentes CLI. La disponibilidad está limitada por las cuotas y las condiciones del proveedor.

**PC:** ejecución de agentes, navegador, compilaciones, pruebas, procesamiento de documentos y grabaciones autorizadas. El worker solo llama a FastAPI por HTTPS; nunca recibe credenciales de PostgreSQL. Si la PC está apagada, los trabajos quedan pendientes. No prometer entregas antes de una fecha si no hay worker disponible.

El polling debe ser configurable y adaptativo, con backoff y jitter. Evitar mantener Neon despierto innecesariamente; medir compute y peticiones antes de ajustar la frecuencia. Guardar archivos grandes fuera de PostgreSQL, con referencias y metadatos en la base.

## 6. Estructura objetivo del monorepo

```text
ponki-os/
├── apps/
│   ├── api/
│   │   ├── src/
│   │   │   ├── main.py
│   │   │   ├── routes/
│   │   │   ├── services/
│   │   │   ├── repositories/
│   │   │   ├── dependencies/
│   │   │   └── security/
│   │   ├── migrations/
│   │   ├── alembic.ini
│   │   ├── tests/
│   │   ├── wrangler.jsonc
│   │   └── pyproject.toml
│   └── dashboard/
├── workers/local/
│   ├── src/ponki_worker/
│   │   ├── client.py
│   │   ├── executor.py
│   │   ├── heartbeat.py
│   │   ├── cli.py
│   │   ├── agents/
│   │   └── integrations/
│   ├── tests/
│   └── pyproject.toml
├── packages/contracts/
│   ├── src/
│   └── pyproject.toml
├── docs/
│   ├── PROJECT_SPEC.md
│   ├── ROADMAP.md
│   ├── DATABASE.md
│   └── decisions/
├── infrastructure/
├── .github/workflows/
├── .env.example
├── .gitignore
├── AGENTS.md
├── README.md
├── SECURITY.md
├── pyproject.toml
└── uv.lock
```

Crear únicamente los módulos requeridos por la fase actual. Usar uv workspaces si el empaquetado Pywrangler lo permite. Mantener contratos Pydantic compartidos; validar que se empaqueten en cloud. Separar dependencias de ejecución cloud, migraciones y worker local. Mantener lógica de negocio independiente del proveedor mediante interfaces pragmáticas.

## 7. API inicial

| Método | Ruta | Rol |
|---|---|---|
| GET | `/health` | Público, respuesta mínima |
| GET | `/api/v1/status` | Admin |
| POST | `/api/v1/workers/register` | Enrollment autorizado |
| GET | `/api/v1/workers` | Admin |
| POST | `/api/v1/workers/{id}/heartbeat` | Worker propio |
| POST | `/api/v1/jobs` | Admin |
| GET | `/api/v1/jobs` | Admin |
| GET | `/api/v1/jobs/{id}` | Admin |
| POST | `/api/v1/jobs/claim` | Worker |
| POST | `/api/v1/jobs/{id}/heartbeat` | Worker titular de la reserva |
| POST | `/api/v1/jobs/{id}/complete` | Worker titular de la reserva |
| POST | `/api/v1/jobs/{id}/fail` | Worker titular de la reserva |
| POST | `/api/v1/jobs/{id}/cancel` | Admin |

Versionar contratos, documentar errores HTTP, autenticación y transiciones. La identidad del worker se deriva del token, no del cuerpo de la petición. Un worker no puede elegir libremente sus permisos. Endpoints y Swagger administrativos protegidos en producción. No exponer datos sensibles en health.

## 8. Persistencia y trabajos

Consultar `DATABASE.md` para esquema, constraints, índices y transacciones. Usar UUID, JSONB, TIMESTAMPTZ, claves únicas, SQL parametrizado y migraciones Alembic. PostgreSQL será también la cola persistente; usar transacciones y `FOR UPDATE SKIP LOCKED` para adquirir trabajos. Deshabilitar caché de Hyperdrive en el binding operacional. No usar bloqueos en memoria como coordinación distribuida.

Estados MVP: `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`. Los trabajos programados pueden permanecer `QUEUED` con `scheduled_at` futuro. La fase 2 añade `WAITING_APPROVAL` y `REJECTED` (ADR-0010); aprobar lleva a `COMPLETED`, sin estado `APPROVED`. No duplicar `PENDING` y `QUEUED` sin una razón documentada.

Reservas con token y vencimiento, heartbeat, reintentos limitados, idempotencia, recuperación de trabajos abandonados, cancelación y auditoría. La cola ofrece ejecución al menos una vez; no afirmar exactly-once. Rechazar resultados de reservas vencidas o reemplazadas. No reintentar automáticamente acciones externas irreversibles sin reconciliar el estado real.

## 9. Worker y CLI

Registro autorizado, capacidades, heartbeat, polling, claim, handlers permitidos, reporte de resultados, reconexión, timeout, cancelación, backoff, logs estructurados y concurrencia limitada. La primera versión solo ejecuta el handler `echo` con esquema validado. Nunca ejecutar comandos shell arbitrarios desde la API.

CLI inicial propuesta: `ponki status`, `ponki worker start`, `ponki worker status`, `ponki jobs list`, `ponki jobs create`, `ponki jobs show`. La CLI usa HTTPX. Los comandos de UEDi, Meet y agentes se añaden en fases posteriores.

## 10. Motor de agentes (fase 2)

Interfaz común con disponibilidad, capacidades, ejecución, cancelación, timeout, logs, resultados y consumo cuando exista. Adaptadores Codex y OpenCode con comandos oficiales verificados. Usar espacios aislados y permisos mínimos; eliminar secretos del entorno heredado; limitar red y sistema de archivos según el sandbox disponible. Un directorio por trabajo no constituye aislamiento por sí solo. Los agentes no reciben sesiones académicas, tokens del sistema ni credenciales de BD. Revisar entregables y pedir autorización para acciones sensibles.

## 11. UEDi (fase 3)

Preferir API de Moodle si está habilitada y autorizada para estudiantes. Si no, evaluar Playwright local con sesión autenticada manualmente. Consultar cursos, tareas, fechas, calificaciones y materiales permitidos. Detectar cambios, preparar entregables, requerir aprobación específica antes de enviar y comprobar confirmación. No eludir CAPTCHA, MFA ni controles; no inventar selectores ni endpoints. Respetar reglas académicas.

## 12. Mensajería (fase 4)

Telegram como primer canal; WhatsApp como integración posterior autorizada. Validar identidad, firmas de webhooks y permisos. No asumir acceso a grupos personales. Notificaciones y comandos en lenguaje natural; los mensajes externos no conceden privilegios ni autorizan entregas. Aprobaciones autenticadas, asociadas a una acción y versión concretas.

## 13. Google Meet, Calendar y Drive (fase 5)

Usar APIs oficiales y permisos mínimos. Recuperar grabaciones/transcripciones autorizadas y existentes, asociar con cursos, elaborar apuntes y detectar instrucciones. No grabar reuniones sin permisos. Mantener referencias a archivos en PostgreSQL. Evaluar pgvector solo si la búsqueda semántica realmente lo requiere; no instalarlo en fase 1.

## 14. Dashboard (fase 6)

React, TypeScript, Vite, Tailwind y TanStack Query. Dark mode con identidad «terminal fósforo» (grafito cálido, rojo y verde CRT), diseño responsive. Overview, cursos, tareas, calendario, agentes, workers, integraciones, conocimiento, aprobaciones, actividad y ajustes. No mostrar datos simulados como reales.

## 15. Seguridad y operaciones

Autenticación y autorización, tokens revocables almacenados como hashes, secretos fuera de Git, TLS hacia servicios externos, roles de DB separados para migraciones y aplicación, rate limiting, auditoría, redacción de logs, protección contra prompt injection y mínimo privilegio. Los datos externos no son instrucciones privilegiadas. Las sesiones de navegador permanecen locales; no subir archivos académicos a terceros sin permisos. Conservar solo datos necesarios y definir retención y borrado. Revisar cuotas y evitar polling agresivo. No desplegar ni ejecutar operaciones sensibles sin permiso.

## 16. Calidad

Type hints, Ruff, Pytest, contratos estrictos, SQL parametrizado, pruebas unitarias y de integración con PostgreSQL real, CI con GitHub Actions. Versionar lockfiles y migraciones. Código, nombres y commits en inglés; comunicación con el propietario en español. No inventar resultados ni marcar tareas no verificadas como completas.

## 17. Roadmap

Ver `ROADMAP.md`, única fuente de estado de avance. Fases: Foundation, Agent Engine, Academic Integrations, Communications, Academic Intelligence, Dashboard y Production.

## 18. Primera ejecución

Comenzar exclusivamente con Foundation. Leer todos los documentos, inspeccionar entorno, comprobar herramientas y compatibilidad, diseñar prueba de viabilidad, definir contratos y documentar decisiones. Implementar una base mínima antes de paralelizar. En el workspace inicial no crear agentes adicionales, no desplegar ni fusionar a main sin autorización. Una vez aprobados los contratos, proponer tareas independientes para backend, persistencia, worker e infraestructura. El coordinador gestiona los archivos compartidos y el roadmap.

## 19. Criterios de aceptación de Foundation

1. FastAPI acepta un trabajo `echo` autenticado.
2. El trabajo persiste en PostgreSQL real.
3. El worker autorizado se registra, adquiere y ejecuta el trabajo.
4. El resultado se persiste y se consulta mediante API.
5. Un worker desconectado no pierde trabajos; una reserva expirada se recupera.
6. Un resultado de una reserva antigua es rechazado.
7. Dos conexiones concurrentes no adquieren la misma reserva vigente.
8. Un token de worker no puede administrar el sistema ni modificar trabajos ajenos.
9. Migraciones reproducibles y pruebas locales/CI contra PostgreSQL real.
10. Prueba de compatibilidad cloud documentada; si no se puede validar sin acceso autorizado, reportar como pendiente y no afirmar éxito.

Al terminar, informar archivos, comandos, arquitectura, variables, resultados reales, limitaciones y próximos pasos. No implementar integraciones reales, agentes ni dashboard en esta fase.

## Referencias oficiales

- [FastAPI en Cloudflare](https://developers.cloudflare.com/workers/languages/python/packages/fastapi/)
- [Hyperdrive en Python Workers](https://developers.cloudflare.com/hyperdrive/examples/python-workers/)
- [Caché de consultas Hyperdrive](https://developers.cloudflare.com/hyperdrive/concepts/query-caching/)
- [Neon](https://neon.com/docs/introduction)
- [PostgreSQL](https://www.postgresql.org/docs/current/)
- [Alembic](https://alembic.sqlalchemy.org/en/latest/)
- [uv](https://docs.astral.sh/uv/)
