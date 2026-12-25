# ADR-0032: Safe Updates and Failure Notices

## Estado

**Accepted** por el propietario (2026-12-24). Probado con repositorios y servicios simulados; pendiente en la PC real y en GitHub.

## Contexto

`./install.sh --update` detenía los servicios y, si algo fallaba, los dejaba apagados. Tampoco había aviso cuando un servicio moría. Un despliegue de la API podía adelantarse a sus migraciones, y el CI omitía sin avisar las pruebas de aislamiento y PDF.

## Decisión

1. **Actualizar con vuelta atrás.** Se detienen los temporizadores y se espera si hay trabajo en curso. Se copian los datos, se actualiza y se comprueba que los servicios sigan encendidos. Si algo falla, se vuelve al commit anterior y se reinstala. `--rollback` hace lo mismo a petición. Nunca descarta cambios locales (`git reset --keep`).
2. **Estado tolerante.** Los archivos de progreso ignoran campos que no conocen, para que una versión anterior pueda leer los de una más nueva.
3. **Aviso de fallos.** Cada servicio ejecuta `notify-failure.sh` al terminar mal. Es bash y curl, así que funciona aunque el entorno de Python esté roto. Envía el servicio, el nombre de la PC y el motivo de systemd; como máximo un aviso por servicio cada 6 horas.
4. **Migración antes del despliegue.** `API deploy` se detiene si la variable `PONKI_SCHEMA_REVISION` del repositorio no coincide con la última migración. El runner no tiene acceso a la base.
5. **CI sin omisiones.** Las pruebas de PDF, OCR y audio deben ejecutarse. El aislamiento real corre en un job aparte con Ubuntu 26.04 y un `passt` fijado por SHA-256, porque el de Ubuntu no trae `--splice-only`.

## Alternativas

- **`OnFailure=` de systemd:** no se activa mientras el servicio se reinicia solo, que es el caso del worker.
- **Dar al runner acceso a Neon:** otra credencial de producción que proteger.

## Consecuencias

- La actualización a la versión que trae esto aún usa el instalador anterior, salvo que se siga el paso previo de [SETUP](../SETUP.md#actualizar).
- La v1 no entiende el estado que escribe la v2. Para volver de v2 a v1 puede hacer falta restaurar la copia.
- El aviso no llega si la PC está apagada o sin red.
- La variable la mantiene el propietario: si la cambia sin migrar, el control no sirve.

## Validación

`test_update_rollback.py`, `test_check_schema_revision.py` y una unidad systemd real con el programa ausente. El workflow no se ha ejecutado todavía en GitHub.
