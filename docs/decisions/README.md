# Architecture Decision Records (ADR)

Este directorio registra decisiones arquitectónicas, alternativas, riesgos y validaciones de PonkiOS.

## Índice

| ADR | Decisión | Estado |
|---|---|---|
| [0001](0001-hybrid-architecture.md) | Arquitectura híbrida y FastAPI | Aceptada; hosting pendiente de validación |
| [0002](0002-database-selection.md) | PostgreSQL y estrategia de persistencia | Aceptada; proveedor y conectividad pendientes de validación |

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
