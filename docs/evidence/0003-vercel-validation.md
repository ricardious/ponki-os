# Evidencia 0003 — Validación en Vercel + Neon reales

- Fecha: 2026-12-02 (UTC)
- Autor: coordinador, con autorización explícita del propietario.
- Código desplegado: commit `40e3240` (PR #4, CI en verde), desde una copia limpia con `git archive`.

## Recursos

| Recurso | Configuración |
|---|---|
| Proyecto Vercel `ponki-api` (Hobby) | Root Directory `apps/api`, archivos externos incluidos, sin vínculo con GitHub |
| Producción | `https://ponki-api.vercel.app` (pública); la URL propia de cada despliegue exige iniciar sesión en Vercel |
| Secretos | 4 variables sensibles, solo Production. Ni el token admin ni la URL de migraciones están en Vercel |
| Base de datos | Neon `ponki-os`, la misma que usa Cloudflare, rol `ponki_app` |

## Resultados

| Prueba | Resultado |
|---|---|
| `/health`; ruta privada sin token; `/docs` y `/openapi.json` | 200; 401; 404 |
| E2E HTTP | 11/11 en 5 de 5 ejecuciones |
| `GET /api/v1/status` con consulta a Neon (n=30, desde la PC) | p50 144 ms, p90 166 ms, máx. 329 ms |
| Worker real (`register`, `start`, `jobs create`, `jobs show`) | `COMPLETED` en el primer intento; parada limpia |
| TLS hacia Neon | Certificado y host verificados: `DirectConnectionProvider` lo exige y las consultas funcionan |
| Limpieza | 11 tokens de prueba revocados y sus workers deshabilitados; 401 comprobado con uno |

La E2E imprime "Hyperdrive binding" en la comprobación de estado: es un texto heredado del script; aquí no interviene Hyperdrive.

## No verificado

- **Logs de Vercel:** el CLI devolvió 0 registros, incluso tras generar tráfico. Es coherente con que la API solo registra errores, pero no demuestra la ausencia de secretos en ellos.
- **CPU activa y CU-horas reales:** medir durante una semana en los paneles de Vercel y Neon.
- **Arranque en frío tras inactividad larga** y con Neon suspendido.
- **Ciclo de ahorro real de 30 min** en la nube (probado con intervalos cortos en pruebas automáticas).
