# Evidencia 0010 — Evaluación de WhatsApp

- Fecha: 2026-12-03. Investigación con fuentes públicas: documentación para desarrolladores de Meta y prensa técnica. Los precios y las condiciones cambian a menudo, así que hay que confirmarlos en Meta antes de cualquier integración.
- **No se hizo ninguna prueba ni se creó ninguna cuenta.**

## Vías

| Vía | ¿Autorizada? | Qué exige | Encaje con PonkiOS |
|---|---|---|---|
| **WhatsApp Business Platform (Cloud API)** de Meta | Sí | App de Meta y portafolio de empresa. **Un número que no esté en la app normal de WhatsApp**: el número personal habría que darlo de baja en WhatsApp ([números](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/phone-numbers/)). El número de prueba que da Meta sirve para pruebas, no para uso diario | Ver abajo |
| Bibliotecas no oficiales (whatsapp-web.js, Baileys) | **No** | Simulan WhatsApp Web con el número personal | **Descartada**: incumple las condiciones de WhatsApp y el número puede quedar bloqueado. AGENTS.md prohíbe eludir restricciones de plataforma |

## Cloud API, en detalle

- **Recibir mensajes** solo es posible por webhook HTTPS público. La PC no lo tiene, así que haría falta un relé en Vercel que guarde los mensajes en Neon para que la PC los recoja. Eso despierta a Neon con cada mensaje y hace pasar texto académico por la nube (ADR-0008, ADR-0011). Telegram, en cambio, funciona con long polling desde la PC.
- **Coste:** desde julio de 2025 Meta cobra por mensaje enviado. Los recordatorios y resúmenes fuera de la ventana de 24 h tienen que ser plantillas aprobadas de tipo *utility*, y esas son de pago. Las respuestas dentro de la ventana eran gratis; algunas fuentes indican cambios en 2026 ([resumen de precios](https://www.authgear.com/post/whatsapp-api-pricing/)). Es poco dinero por mensaje, pero va contra "evitar servicios de pago".
- **IA:** desde el 15 de enero de 2026 las condiciones de la API para empresas prohíben distribuir asistentes de IA de uso general ([TechCrunch](https://techcrunch.com/2025/10/18/whatssapp-changes-its-terms-to-bar-general-purpose-chatbots-from-its-platform/)). El bot de ADR-0015 responde sobre cualquier tema. Que sea personal y lo use una sola persona lo deja en una zona gris.

## Conclusión

Integrar WhatsApp de forma autorizada exigiría:
- un segundo número;
- una cuenta de empresa de Meta;
- plantillas de pago;
- un relé público en la nube.

A cambio no añade nada que Telegram no haga ya. Además, la parte de IA choca con las condiciones de Meta. Recomendación: no integrarlo ahora y reconsiderarlo solo si el propietario necesita WhatsApp de verdad (ver [ADR-0017](../decisions/0017-whatsapp-not-now.md)).
