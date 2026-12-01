# ADR-0002: PostgreSQL as Primary Persistence

## Estado

Accepted — PostgreSQL como motor principal, según decisión del propietario. Neon, Hyperdrive y el acceso cloud propuestos, pendientes de validación.

## Contexto

PonkiOS requiere persistencia relacional, transacciones, reservas de trabajos concurrentes, auditoría, metadatos académicos y crecimiento hacia una base de conocimiento. Debe minimizar servicios y coste de alojamiento.

## Decisión

- PostgreSQL como único motor de persistencia de la aplicación y cola inicial.
- Neon como proveedor cloud preferido; PostgreSQL aislado para pruebas y desarrollo.
- asyncpg y repositorios SQL parametrizados en FastAPI; Alembic en CPython convencional. No usar ORM asíncrono de SQLAlchemy dentro de Python Workers.
- Hyperdrive sin caché SQL para coordinación y autenticación. Compatibility date 2026-09-08 o posterior, conforme a documentación oficial.
- Transacciones con `SELECT ... FOR UPDATE SKIP LOCKED`, UUID, JSONB, TIMESTAMPTZ, constraints e índices. No Redis inicialmente.
- pgvector solo si se justifica en fase de conocimiento. Los archivos grandes quedan fuera de la BD.

## Alternativas

Cloudflare D1/SQLite: descartado como motor principal antes de comenzar implementación, por decisión del propietario. Redis como cola separada: descartado en MVP para reducir infraestructura. PostgreSQL autohospedado: alternativa opcional de desarrollo, no dependencia permanente de la PC. Supabase u otro proveedor PostgreSQL: alternativa si Neon no satisface requisitos.

## Consecuencias

Mejor coordinación transaccional y flexibilidad relacional, con un único motor. Se requiere conectividad cloud, gestión de roles, migraciones y control de cuotas. Polling frecuente puede impedir la suspensión de Neon y aumentar consumo. Hyperdrive puede devolver lecturas obsoletas si se habilita caché: mantenerla desactivada en el binding operacional. La reserva no garantiza ejecución exactly-once.

## Validación pendiente

> Actualización 2026-11-30: asyncpg 0.31 (Pyodide) con transacción y `FOR UPDATE SKIP LOCKED` validado en workerd local contra PostgreSQL 18; concurrencia, reserva obsoleta y recuperación validadas con conexiones reales. Hyperdrive/Neon reales pendientes. Ver [evidencia 0001](../evidence/0001-runtime-feasibility.md).

- Probar asyncpg + Hyperdrive + FastAPI con una instancia autorizada, y transacciones reales.
- Comprobar permisos, cifrado, cierre de conexiones, migraciones y compatibilidad del empaquetado.
- Validar adquisición concurrente, rollback, idempotencia y expiración.
- Medir consumo y latencia; ajustar polling y confirmar cuotas gratuitas antes de producción.

No existen datos ni migraciones previos que convertir. No ejecutar migraciones destructivas ni crear recursos externos sin permiso.

## Referencias

- [DATABASE.md](../DATABASE.md)
- https://developers.cloudflare.com/hyperdrive/examples/python-workers/
- https://developers.cloudflare.com/hyperdrive/concepts/query-caching/
- https://neon.com/docs/introduction
- https://www.postgresql.org/docs/current/
- https://alembic.sqlalchemy.org/en/latest/
