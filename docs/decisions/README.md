# Architecture Decision Records (ADR)

Este directorio registra decisiones arquitectónicas, alternativas, riesgos y validaciones de PonkiOS.

## Índice

| ADR | Decisión | Estado |
|---|---|---|
| [0001](0001-hybrid-architecture.md) | Arquitectura híbrida y FastAPI | Aceptada; validada en Vercel + Neon |
| [0002](0002-database-selection.md) | PostgreSQL y estrategia de persistencia | Aceptada; validada en Neon (PG 18) |
| [0003](0003-runtime-and-packaging.md) | Runtime Python 3.14, empaquetado y viabilidad Cloudflare | Aceptada; API migrada a Vercel (0008) |
| [0004](0004-monorepo-and-ownership.md) | Monorepo uv, límites de dependencias y propiedad | Aceptada |
| [0005](0005-authentication-and-authorization.md) | Autenticación y autorización de Fase 1 | Aceptada |
| [0006](0006-job-lifecycle-leases-idempotency.md) | Ciclo de vida, reservas, reintentos, idempotencia y errores | Aceptada |
| [0007](0007-workers-free-cpu-limit.md) | Límite de CPU de Workers Free para el API Python | Reemplazada por 0008 |
| [0008](0008-vercel-hosting-and-eco-polling.md) | Hosting en Vercel y modo ahorro del worker | Aceptada |
| [0009](0009-agent-isolation.md) | Aislamiento de agentes en el worker local | Aceptada |
| [0010](0010-agent-jobs-approvals-artifacts.md) | Trabajos de agente, artefactos y aprobación humana | Aceptada |
| [0011](0011-academic-access-and-data.md) | Acceso académico y tratamiento de datos | Aceptada; ampliada por 0030 |
| [0012](0012-assignment-submissions.md) | Entregas de tareas | Aceptada; ampliada por 0028 |
| [0013](0013-study-notes.md) | Notas de estudio locales | Aceptada |
| [0014](0014-telegram-academic-alerts.md) | Alertas académicas por Telegram | Aceptada; ampliada el 2026-12-24 |
| [0015](0015-telegram-bot-with-ai.md) | Bot de Telegram con respuestas de IA | Aceptada |
| [0016](0016-telegram-approvals.md) | Aprobaciones desde Telegram | Aceptada; ampliada por 0028 |
| [0017](0017-whatsapp-not-now.md) | WhatsApp no se integra por ahora | Aceptada |
| [0018](0018-class-transcripts-from-drive.md) | Transcripciones de clases desde Drive | Aceptada; ampliada por 0033 |
| [0019](0019-live-class-captions.md) | Clase en vivo con los subtítulos de Meet | Propuesta; ampliada por 0034 y 0035 |
| [0020](0020-class-announced-dates.md) | Fechas anunciadas en clase en los recordatorios | Propuesta; ampliada por 0035 |
| [0021](0021-long-classes-and-reasoning-effort.md) | Clases largas por partes y esfuerzo de razonamiento | Propuesta |
| [0022](0022-course-knowledge-base.md) | Base de conocimiento por curso y mapas de estudio | Propuesta |
| [0023](0023-weekly-study-plan-and-dedupe.md) | Plan de estudio semanal por Telegram y deduplicación de fechas | Propuesta |
| [0024](0024-pgvector-not-now.md) | `pgvector` no se integra por ahora | Aceptada |
| [0025](0025-hybrid-dashboard.md) | Dashboard híbrido (plano de control + puente académico local) | Propuesta |
| [0026](0026-telegram-html-formatting.md) | Formato HTML seguro y mensajes legibles para Telegram | Aceptada |
| [0027](0027-local-multimodal-ai-quiz-engine-with-mcp.md) | Motor local multimodal de cuestionarios IA en Moodle con MCP y evaluación diferida | Aceptada; desplegada (API/Neon 0005/Web), prueba real en Moodle pendiente |
| [0028](0028-auto-draft-and-deadline-fallback-submission.md) | Borrador automático de tareas, respaldo de cuestionarios a T-10 min y práctica nocturna | Aceptada; implementada, prueba real en UEDi pendiente |
| [0029](0029-dashboard-login-codes.md) | Acceso al dashboard con códigos de un uso y sesiones revocables | Aceptada y desplegada; falta uso real con Telegram |
| [0030](0030-untrusted-text-and-prompt-injection.md) | Texto no confiable e inyección de prompts | Aceptada; falta uso real |
| [0031](0031-exam-study.md) | Estudio para exámenes con repetición espaciada | Aceptada; falta uso real |
| [0032](0032-safe-updates-and-failure-notices.md) | Actualización segura y avisos de fallos | Aceptada; falta uso real en la PC |
| [0033](0033-automatic-class-recordings.md) | Clases nuevas de Drive automáticas | Aceptada; lectura probada con Drive real, faltan los botones |
| [0034](0034-automatic-notes-and-class-attendance.md) | Apuntes automáticos y entrada a clases del horario | Aceptada; falta probar en una reunión real |
| [0035](0035-learned-teacher-phrases.md) | Frases aprendidas de cada catedrático | Aceptada; falta medir con clases reales |

Evidencia de validación: [`docs/evidence/`](../evidence/).

## Estados

Proposed, Accepted, Rejected, Deprecated, Superseded. Una decisión aceptada no implica que la implementación haya sido probada. Registrar evidencia por separado.

## Plantilla

```markdown
# ADR-NNNN: Título

## Estado
Proposed

## Contexto
Problema y restricciones.

## Decisión
Elección y alcance.

## Alternativas
Opciones consideradas.

## Consecuencias
Beneficios, riesgos y limitaciones.

## Validación
Pruebas, evidencia y pendientes.

## Referencias
Documentos relacionados.
```

Usar `NNNN-short-decision-name.md`. No modificar decisiones aceptadas silenciosamente: documentar una nueva decisión y marcar la anterior como reemplazada cuando corresponda.
