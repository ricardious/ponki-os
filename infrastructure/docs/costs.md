# Cuotas gratuitas y costes potenciales

Objetivo: coste de hosting ≈ 0. Cifras de las páginas oficiales consultadas el **2026-12-01**; revisarlas antes de cada fase porque cambian sin aviso. Nada aquí está medido en la nube: los consumos por operación son **estimaciones** hasta la validación cloud.

## Límites relevantes

### Cloudflare Workers Free ([limits](https://developers.cloudflare.com/workers/platform/limits/), [pricing](https://developers.cloudflare.com/workers/platform/pricing/))

| Límite | Free | Paid (5 USD/mes mínimo) |
|---|---|---|
| Peticiones | 100 000/día (reset 00:00 UTC) | 10 M/mes incluidas, +0,30 USD/M |
| CPU por petición HTTP | **10 ms** | 30 s por defecto (hasta 5 min); 30 M ms-CPU/mes incluidos |
| CPU por Cron Trigger | 10 ms | 30 s – 15 min |
| Memoria | 128 MB | 128 MB |
| Tamaño del Worker | 64 MiB sin comprimir | 64 MiB |
| Arranque (startup) | 1 s | 1 s |
| Subpeticiones por invocación | 50 | 10 000 |
| Conexiones salientes simultáneas | 6 | 6 |
| Cron Triggers por cuenta | 5 | 1 000 |
| Variables de entorno por Worker | 64 | 128 |

### Hyperdrive ([pricing](https://developers.cloudflare.com/hyperdrive/platform/pricing/), [limits](https://developers.cloudflare.com/hyperdrive/platform/limits/))

| Límite | Free | Paid |
|---|---|---|
| Consultas | **100 000/día** (cacheadas o no; reset 00:00 UTC) | Ilimitadas, incluidas en Workers Paid |
| Configuraciones | 10 por cuenta | 100 |
| Conexiones a origen | ~20 por configuración | hasta 1 500 |
| Duración de sentencia | 60 s | 60 s |
| Timeout conexión inicial / idle | 15 s / 10 min | igual |

### Neon Free ([pricing](https://neon.com/pricing))

| Límite | Free |
|---|---|
| Compute | **100 CU-hours/mes por proyecto**; autoscaling hasta 2 CU |
| Scale-to-zero | tras 5 min sin actividad (no desactivable) |
| Almacenamiento | 1 GB por proyecto, 20 GB por cuenta |
| Transferencia (egress) | 5 GB/mes por proyecto |
| Ramas | 10 por proyecto |
| Historial / PITR | 6 h (límite 1 GB) |
| Al agotar compute o egress | el compute se **suspende** hasta el siguiente periodo (sin cargo) |

### GitHub Actions

Repositorio **público**: minutos de runners estándar gratuitos. Si pasa a privado, se consumen los minutos incluidos de la cuenta (cada ejecución de CI usa 3 jobs de ~2–5 min; estimación, no medida).

## Presupuesto de la Fase 1

### Peticiones y consultas por polling

Hipótesis conservadora (a medir): un *poll* vacío ≈ 1 petición Worker y ~6 consultas Hyperdrive (resolución del token + `BEGIN`/`SELECT … FOR UPDATE SKIP LOCKED`/`COMMIT` + heartbeat amortizado; se asume que cada sentencia cuenta).

| Intervalo de polling (24 h) | Peticiones/día | Consultas/día (≈6/poll) | ¿Cabe en Free? |
|---|---|---|---|
| 2 s | 43 200 | ~259 000 | **No** (Hyperdrive) |
| 5 s | 17 280 | ~104 000 | **No** (justo por encima) |
| 15 s | 5 760 | ~35 000 | Sí |
| 30 s | 2 880 | ~17 000 | Sí |

Más la API administrativa (despreciable con un único usuario). Conclusión: el worker local necesita **polling adaptativo**: intervalo corto solo mientras hay trabajo y backoff hasta ≥ 15–30 s en reposo. Un único worker; cada worker adicional multiplica el consumo.

### Compute de Neon — el límite más estricto

El compute se suspende tras 5 min **sin ninguna consulta**. Cualquier polling con intervalo < 5 min lo mantiene encendido todo el tiempo.

- Tamaño mínimo 0,25 CU → 100 CU-h/mes = **400 h/mes ≈ 13,3 h/día** de compute encendido.
- Worker local con polling 24/7: 0,25 × 24 × 30 = **180 CU-h/mes → excede** y Neon suspende el compute hasta el mes siguiente (la cola deja de funcionar).
- Worker activo solo mientras la PC está encendida (p. ej. 8 h/día): ~60 CU-h/mes. Cabe, con margen para la API y crons.
- Un Cron Trigger cada 5–15 min mantiene Neon despierto casi siempre; horario (`0 * * * *`) ≈ 24 despertares × ≥ 5 min ≈ 15 CU-h/mes.

Recomendaciones (para los workstreams 01–03 e integración, no implementadas aquí):

1. Polling adaptativo con techo de reposo configurable; documentar en el worker un modo "ahorro" con intervalo ≥ 6 min tras un periodo sin trabajos, que permite a Neon suspenderse.
2. El worker se detiene con la PC (comportamiento esperado por PROJECT_SPEC).
3. Cron de recuperación como máximo horario; o recuperación durante el claim.
4. Fijar el compute de Neon a 0,25 CU (sin autoscaling al alza) mientras la carga sea solo echo.
5. Vigilar el consumo de CU-h en la consola de Neon la primera semana de validación cloud.

### CPU de Workers Free (riesgo principal, no medido)

10 ms de CPU por petición es muy ajustado para FastAPI + Pydantic sobre Pyodide. El tiempo de espera de red/BD no cuenta como CPU, pero la validación, serialización y enrutado sí. `pywrangler dev` no aplica este límite, así que **solo se puede medir desplegando** (con autorización). Si se supera de forma sostenida:

- Workers Paid: **5 USD/mes** (coste fijo, supera el objetivo ≈ 0; requiere aprobación).
- Alternativa gratuita: hosting ASGI convencional ([cloudflare.md § Contingencia](cloudflare.md#contingencia-si-python-workers-resulta-bloqueante)).

### Tamaño y arranque

Bundle actual ~11 MiB (~2,7 MiB gzip), lejos de 64 MiB. El arranque usa snapshot de memoria en deploy; el límite de 1 s de startup debe comprobarse en cloud.

### Modo ahorro (ADR-0008, implementado)

Reposo 24/7 con consulta cada 30 min: 48 despertares/día × ~5 min × 0,25 CU ≈ **30 CU-h/mes** (estimación, por medir). Vercel Hobby: ~1 440 consultas de trabajo al mes más sus avisos de vida, frente a 1 M de invocaciones y 4 h de CPU activa.

## Fuentes de coste no permitidas sin aprobación

Workers Paid, planes Neon de pago (Launch 0,106 USD/CU-h, Scale 0,222 USD/CU-h), dominios propios, Redis u otros servicios gestionados. No se ha contratado nada.
