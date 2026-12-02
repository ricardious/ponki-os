# ADR-0010: Agent Jobs, Artifacts and Human Approval

## Estado

**Accepted** por el propietario (2026-12-01), incluido guardar `prompt` y `summary` en Neon. Contratos 0.2.0, migración 0002, API y adaptadores implementados; Codex ejecutado con un modelo real; falta OpenCode.

## Decisión

### Trabajos

| Elemento | Definición |
|---|---|
| Tipos | `agent_codex`, `agent_opencode`, con capacidad del mismo nombre |
| Payload | `prompt` (1–32 000 caracteres, sujeto al límite de 64 KiB por petición), `mode` (`read_only` por defecto o `workspace_write`), `timeout_seconds` (60–3600, defecto 900), `requires_approval` (defecto `true`) |
| No admitido | Comandos, rutas, variables, flags ni modelo libres desde la API |
| Resultado | `summary` (≤ 16 000), `duration_ms`, `usage` opcional (tokens de entrada y salida), `artifacts` |
| Reintentos | `retryable=False`: repetir gasta suscripción. Un corte deja el trabajo en FAILED y el propietario decide si lo repite |

`echo` no cambia.

### Estados

```text
RUNNING --complete, requires_approval=false--> COMPLETED
RUNNING --complete, requires_approval=true---> WAITING_APPROVAL
WAITING_APPROVAL --approve--> COMPLETED
WAITING_APPROVAL --reject---> REJECTED   (terminal)
WAITING_APPROVAL --cancel---> CANCELLED
```

No se añade el estado de trabajo `APPROVED` reservado en PROJECT_SPEC §8: sería redundante, porque la decisión queda en `approvals`. `WAITING_APPROVAL` no tiene reserva activa y conserva el resultado.

### Aprobación

- Solo con token admin. Un worker o un agente nunca aprueba.
- Va ligada a una versión: el cliente envía `subject_sha256`, hash canónico del resultado y de sus artefactos. Si no coincide, responde 409.
- En esta fase solo acepta o rechaza un entregable. No ejecuta acciones externas ni autoriza entregas académicas (Fase 3).

### Artefactos

- Los archivos se quedan en la PC: `~/.local/share/ponki/artifacts/<job_id>/`. PostgreSQL guarda nombre relativo, tamaño, tipo y SHA-256.
- Límites: 50 archivos y 100 MiB por trabajo. Se rechazan enlaces simbólicos y rutas fuera del espacio de trabajo.
- Los logs completos quedan en local con retención de 30 días; a la nube solo va el resumen.

### Rutas nuevas (admin)

`GET /api/v1/jobs/{id}/artifacts`, `POST /api/v1/jobs/{id}/approve`, `POST /api/v1/jobs/{id}/reject`.

### Migración 0002

- Ampliar los CHECK de capacidades, tipos, estados y eventos. `WAITING_APPROVAL` exige `result` y `completed_at IS NULL`.
- `artifacts (id, job_id, name, media_type, size_bytes, sha256, created_at)`, único `(job_id, name)`.
- `approvals (id, job_id, subject_sha256, decision, decided_by, note, created_at)`, una decisión por trabajo, solo inserción.
- Eventos nuevos: `approval_requested`, `approved`, `rejected`.
- Rol `ponki_app`: solo SELECT e INSERT en ambas tablas.

La tabla `agents` prevista en DATABASE.md se pospone: las capacidades del worker ya cubren la disponibilidad.

## Consecuencias

- El resumen y el prompt se guardan en Neon; no deben contener material académico privado sin decisión previa.
- Con la PC apagada los artefactos no son accesibles desde fuera.
- La cancelación puede tardar hasta un heartbeat de reserva (40 s).

## Reparto tras la aprobación

1. Coordinador: contratos 0.2.0 y migración 0002.
2. En paralelo: API y repositorios; aislamiento y proxy; adaptadores Codex y OpenCode con CLI simulados.
3. Integración: una ejecución real mínima por agente, con aviso previo.
