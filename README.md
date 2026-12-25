# PonkiOS

**¿Qué vence esta semana y qué necesito repasar?** PonkiOS reúne las tareas de UEDi (Moodle), los recordatorios de Telegram y tus apuntes de Obsidian en un sistema personal de estudio.

[Ver cómo funciona](docs/HOW_IT_WORKS.md) · [Instalar en mi PC](docs/SETUP.md) · [Abrir el panel](https://ponki-dashboard.pages.dev) · [Resolver problemas](docs/OPERATIONS.md#3-recuperación-ante-fallos) · [Desarrollar en local](docs/DEVELOPMENT.md)

![Resumen del dashboard de PonkiOS con datos de ejemplo](docs/images/dashboard-overview.png)

*Dashboard con datos inventados. Más capturas y diagramas en [Cómo funciona](docs/HOW_IT_WORKS.md).*

## Repositorios

| Repositorio | Para qué sirve |
|---|---|
| **ponki-os** (este) | API, dashboard, worker y bot de Telegram |
| [ponki-atlas](https://github.com/ricardious/ponki-atlas) | Bóveda de Obsidian donde llegan tus apuntes |
| [ponki-meet](https://github.com/ricardious/ponki-meet) | Extensión para entrar a tus clases de Google Meet y seguirlas |

## Funciones opcionales

Elige [Ponki Atlas](docs/SETUP.md#obsidian-y-ponki-atlas) durante la instalación o ejecuta `./install.sh --atlas` para preparar la bóveda de Obsidian con el tema, las plantillas y los tres paneles.

En Linux, el asistente también ofrece [Antigravity](docs/SETUP.md#antigravity-con-tu-cuenta-de-google). Para conectar una instalación existente, ejecuta `./install.sh --agy` y completa el acceso de Google en esa PC. Para [actualizar las CLI instaladas](docs/SETUP.md#actualizar-los-agentes-en-linux), usa `./install.sh --update-agents`.

Para que PonkiOS siga tus clases de Google Meet, instala la extensión [Ponki Meet](docs/SETUP.md#7-clases-en-vivo-opcional) con `./install.sh --meet`.

## Una semana con PonkiOS

Imagina que el viernes tienes que entregar un informe. Así puedes organizarte con las integraciones configuradas.

| Momento | Qué puedes hacer |
|---|---|
| El lunes, al planificar | Abre el calendario del panel para ver el informe junto a los demás vencimientos de Moodle. |
| Durante la clase | Tu PC puede entrar a Meet a la hora de tu calendario, con micrófono y cámara bloqueados. Te manda a Telegram los avisos del catedrático y los enlaces del chat. |
| Después de clase | Los apuntes de cada clase nueva con transcripción llegan solos a Obsidian. También puedes generarlos desde un PDF. |
| Antes de la entrega | Recibe avisos en Telegram cuando falten 24 horas y 3 horas, y antes si la tarea solo puedes hacerla tú. Marca lo que ya tienes con `/partes`. Si preparaste un borrador, revísalo con `/borradores` y decide si lo entregas o lo cancelas. |
| Al estudiar | Usa `/repaso` en Telegram para las preguntas que tocan hoy, `/simulacro` para un examen de prueba y `/dominio` para ver qué tema te falta. |

> [!IMPORTANT]
> **Tú decides qué se envía a Moodle.** Las entregas requieren confirmación. Si preautorizas el [envío automático de respaldo](docs/decisions/0028-auto-draft-and-deadline-fallback-submission.md) en tu PC, PonkiOS puede actuar sin otra confirmación cuando falten 10 minutos. Los cuestionarios se habilitan por separado. La guía de estudio queda fuera de la entrega.

**Estado del proyecto** · La API y el panel están en producción. Aún falta validar en uso real las entregas, los cuestionarios, la práctica nocturna, la entrada a Meet y el resto de la [versión 2](docs/ROADMAP.md#versión-2-v200). Consulta los [pendientes](docs/PROGRESS.md#pendientes-reales) antes de depender de estas funciones.

## Primeros pasos

Para conectar una PC necesitas Git y acceso a una instancia de PonkiOS. El registro pide un token de administrador. Si solo quieres explorar el código, sigue la [guía de desarrollo](docs/DEVELOPMENT.md).

```bash
git clone https://github.com/ricardious/ponki-os.git ~/ponki-os
cd ~/ponki-os
./install.sh --check
```

La comprobación muestra qué herramientas faltan sin modificar el equipo. Continúa con `./install.sh` para la instalación guiada en Linux o macOS. La [guía de instalación](docs/SETUP.md) explica cómo elegir otra API y qué funciones requieren Linux.

En una PC ya configurada, ejecuta `uv run ponki doctor` para detectar problemas o [actualiza la instalación](docs/SETUP.md#actualizar).

## ¿Por qué hace falta la PC?

La nube guarda la cola de trabajos. El **worker** es el programa que corre en tu PC, recoge esos trabajos y los ejecuta. Para ver cursos, tareas y apuntes, el navegador se conecta a un **puente local** en esa misma PC.

```mermaid
flowchart LR
    Web["Panel web"] -->|Trabajos y aprobaciones| API["API en Vercel"]
    API --> DB[("PostgreSQL en Neon")]
    subgraph PC["Tu PC"]
        Worker["Worker local"]
        Bridge["Puente local"] --> Data["Datos académicos"]
        Worker --> Data
    end
    Web -.->|127.0.0.1:8766| Bridge
    Worker -->|HTTPS| API
    Worker <--> Moodle["UEDi / Moodle"]
```

**Si apagas la PC**, los trabajos en cola esperan. La sincronización, el bot, los recordatorios y los envíos automáticos se detienen. Si vence un plazo durante ese tiempo, la cola no garantiza la entrega.

## Privacidad

Guarda los tokens y las sesiones en tu equipo. No compartas el contenido de `~/.config/ponki/` ni subas materiales académicos al repositorio. Antes de activar una integración, revisa qué información envía a Telegram o al proveedor de IA. Los apuntes automáticos envían a tu proveedor de IA la transcripción de la clase sin los nombres de quienes hablan; un nombre dicho en voz alta puede quedar.

## Para profundizar

| Quiero… | Dónde empezar |
|---|---|
| Configurar el panel o usar la terminal | [Dashboard](apps/dashboard/README.md) · [Worker y CLI](workers/local/README.md) |
| Proteger mis datos | [Copias y recuperación](docs/OPERATIONS.md) · [Seguridad](SECURITY.md) |
| Entender la arquitectura | [Cómo funciona](docs/HOW_IT_WORKS.md) · [Especificación](docs/PROJECT_SPEC.md) · [Decisiones técnicas](docs/decisions/README.md) |
| Trabajar con la API | [Contratos](docs/CONTRACTS.md) · [PostgreSQL](docs/DATABASE.md) · [Infraestructura](infrastructure/README.md) |
| Seguir el proyecto | [Hoja de ruta](docs/ROADMAP.md) · [Progreso](docs/PROGRESS.md) · [Instrucciones para agentes](AGENTS.md) |

PonkiOS significa *Personal Orchestration Network for Knowledge and Intelligence*. Se distribuye bajo la [licencia MIT](LICENSE).
