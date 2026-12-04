# ADR-0017: WhatsApp Not Integrated For Now

## Estado

**Proposed** (2026-12-03). Pendiente de decisión del propietario.

## Contexto

La Fase 4 pide evaluar e integrar WhatsApp de forma autorizada. El canal de Telegram ya cubre avisos, preguntas con IA y aprobaciones (ADR-0014, ADR-0015 y ADR-0016). La evaluación está en la [evidencia 0010](../evidence/0010-whatsapp-evaluation.md).

## Decisión propuesta

No integrar WhatsApp por ahora. Telegram es el único canal.

Si en el futuro hace falta, la única vía admitida es la Cloud API oficial, con estas condiciones:
- un número dedicado;
- solo avisos (plantillas *utility*), sin el asistente de IA;
- un relé de webhook en Vercel que no guarde contenido académico más tiempo del necesario.

Las bibliotecas no oficiales quedan descartadas de forma permanente.

## Alternativas

- **Cloud API completa ahora**, con avisos, IA y aprobaciones: exige segundo número, cuenta de empresa, coste por mensaje y relé en la nube, y la IA choca con las condiciones de Meta.
- **Bibliotecas no oficiales:** incumplen las condiciones de WhatsApp y ponen en riesgo el número personal.

## Consecuencias

- Los avisos solo llegan por Telegram.
- Sin costes ni cuentas nuevas.
- El punto del roadmap queda evaluado, pero no integrado.

## Referencias

[Evidencia 0010](../evidence/0010-whatsapp-evaluation.md), [ADR-0011](0011-academic-access-and-data.md), [ADR-0014](0014-telegram-academic-alerts.md), [ADR-0015](0015-telegram-bot-with-ai.md).
