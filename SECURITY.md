# Política de seguridad de PonkiOS

PonkiOS es un repositorio público que orquesta una asistente académica personal. Esta política resume los límites de confianza, las reglas obligatorias y el manejo de incidentes.

## Fronteras de confianza

1. **Plano de control (`apps/api`, Vercel + Neon):**
   - Solo almacena identidad de usuario único, workers, hashes HMAC-SHA256 de tokens (`PONKI_TOKEN_PEPPER`), cola de trabajos, eventos y metadatos de artefactos/aprobaciones.
   - El rol de aplicación `ponki_app` tiene privilegios mínimos DML (sin DDL, sin `DELETE` en tablas de auditoría/aprobaciones).
   - Sin `/docs` ni `/openapi.json` en producción; CORS desactivado por defecto y limitado a orígenes exactos en `PONKI_CORS_ORIGINS` (nunca `*`).
2. **Worker local (`workers/local`):**
   - Nunca recibe credenciales de PostgreSQL; solo habla con FastAPI por HTTPS con TLS verificado.
   - Todos los secretos y sesiones (`~/.config/ponki/`) deben tener permisos `0600` (`ponki doctor` falla si detecta permisos más amplios).
   - Los agentes (Codex y OpenCode) corren en sandbox (`bwrap` + proxy `pasta` con lista permitida de hosts, [ADR-0009](docs/decisions/0009-agent-isolation.md)) sin acceso a sesiones académicas ni al sistema del propietario.
3. **Datos académicos privados ([ADR-0011](docs/decisions/0011-academic-access-and-data.md), [ADR-0013](docs/decisions/0013-study-notes.md)):**
   - Instantáneas de UEDi, calificaciones, transcripciones de clases y notas de Obsidian permanecen en la PC (`~/.local/share/ponki/` y bóveda local).
   - El puente local (`ponki dashboard serve`) escucha solo en `127.0.0.1`, es estrictamente de solo lectura (`GET`), exige token `0600` y valida `Host` y `Origin`.
4. **Acciones sensibles:**
   - Ninguna entrega académica se ejecuta automáticamente ni desde Telegram ni desde el dashboard; requiere confirmación explícita en la PC ([ADR-0012](docs/decisions/0012-assignment-submissions.md)).
   - Las aprobaciones de resultados de agentes van ligadas al `result_sha256` exacto revisado ([ADR-0010](docs/decisions/0010-agent-jobs-approvals-artifacts.md), [ADR-0016](docs/decisions/0016-telegram-approvals.md)).

## Qué nunca debe entrar en Git

- Secretos, tokens (`pka_…`, `pkw_…`, Telegram, Moodle, OAuth), cadenas de conexión o `.env` reales.
- Datos académicos personales, nombres reales de terceros, calificaciones o transcripciones.

## Respuesta ante exposición de credenciales

Consulta [docs/OPERATIONS.md](docs/OPERATIONS.md#rotación-de-credenciales-y-respuesta-a-incidentes) para rotar `neondb_owner`, `PONKI_TOKEN_PEPPER`, tokens de Telegram, tokens de worker y sesiones de Moodle.
