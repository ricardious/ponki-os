# Cómo funciona PonkiOS

Esta guía muestra cada flujo con un diagrama. Las capturas usan **datos inventados**. Lo que aún falta validar en uso real está en [Pendientes](PROGRESS.md#pendientes-reales).

[Mapa](#mapa-general) · [Dashboard](#el-dashboard) · [Entrar](#entrar-sin-copiar-el-token) · [Trabajos](#trabajos-y-aprobaciones) · [Tareas](#tareas-de-uedi) · [Cuestionarios](QUIZ_ENGINE.md) · [Clases](#clases) · [Estudio](#estudio) · [Publicar](#publicar-una-versión)

## Los repositorios

| Repositorio | Qué contiene | Cómo se instala |
|---|---|---|
| [ponki-os](https://github.com/ricardious/ponki-os) | API, dashboard, worker, bot de Telegram y documentación | `./install.sh` |
| [ponki-atlas](https://github.com/ricardious/ponki-atlas) | Bóveda de Obsidian con tema, plantillas y paneles | `./install.sh --atlas` |
| [ponki-meet](https://github.com/ricardious/ponki-meet) | Extensión de Brave y Chrome para las clases de Google Meet | `./install.sh --meet` |

## Mapa general

La nube guarda la cola de trabajos. Los materiales, las sesiones y los apuntes viven en tu PC.

```mermaid
flowchart LR
    You(["Tú"])
    subgraph Cloud["Nube"]
        Web["Dashboard<br/>Cloudflare Pages"]
        API["API<br/>Vercel"]
        DB[("PostgreSQL<br/>Neon")]
    end
    subgraph PC["Tu PC"]
        Bridge["Puente local"]
        Worker["Worker y temporizadores"]
        Bot["Bot"]
        Agents["Agentes de IA aislados"]
        Meet["ponki-meet"]
        Atlas["ponki-atlas"]
    end
    Telegram["Telegram"]
    Moodle["UEDi / Moodle"]
    Google["Drive y Calendar"]
    You --> Web
    You <--> Telegram
    Web --> API --> DB
    Web -.->|solo en la misma PC| Bridge
    Worker -->|HTTPS| API
    Telegram <--> Bot
    Bot --> Agents
    Worker --> Agents
    Worker <--> Moodle
    Google -->|solo lectura| Worker
    Meet -->|subtítulos y chat| Worker
    Worker -->|apuntes| Atlas
```

La API nunca abre conexiones hacia tu PC: es el worker quien pregunta si hay trabajo.

## El dashboard

![Resumen del dashboard con trabajos, estado del sistema y próximas fechas](images/dashboard-overview.png)

Cambia de sección con las teclas `0` a `9`, `q` y `p`, o abre los comandos con `Ctrl K`. Los indicadores **nube** y **pc** muestran si responden la API y el puente local.

| Calendario y plan semanal | Tareas de UEDi y avisos de clase |
|---|---|
| ![Calendario con el plan de la semana](images/dashboard-calendar.png) | ![Lista de tareas con su origen](images/dashboard-tasks.png) |

| Apuntes por concepto | Práctica nocturna |
|---|---|
| ![Conceptos en orden de estudio y lo que falta repasar](images/dashboard-knowledge.png) | ![Cuestionarios pendientes de practicar](images/dashboard-practice.png) |

Trabajos, aprobaciones y workers vienen de la API. Cursos, tareas, calendario, apuntes y prácticas vienen del puente local y solo se ven en la PC que ejecuta PonkiOS.

## Entrar sin copiar el token

![Pantalla de acceso con un código](images/dashboard-login.png)

```mermaid
sequenceDiagram
    actor You as Tú
    participant Bot as Bot de Telegram
    participant API
    participant Web as Dashboard
    You->>Bot: /entrar
    Bot->>API: Pide un código
    API-->>Bot: Código de un uso, válido 5 minutos
    Bot-->>You: Botón y código
    You->>Web: Toca el botón o escribe el código
    Web->>API: Cambia el código por una sesión
    API-->>Web: Sesión de 30 días para ese equipo
    Note over Bot,Web: /cerrarsesiones cierra todas
```

En la PC, `uv run ponki dashboard open` hace lo mismo y además conecta el puente local. Detalles en [ADR-0029](decisions/0029-dashboard-login-codes.md).

## Trabajos y aprobaciones

```mermaid
stateDiagram-v2
    state "En cola" as Queued
    state "En curso" as Running
    state "Esperando tu aprobación" as Waiting
    state "Completado" as Completed
    state "Rechazado" as Rejected
    state "Fallido" as Failed
    [*] --> Queued
    Queued --> Running: el worker lo toma
    Running --> Waiting: requiere revisión
    Running --> Completed: no requiere revisión
    Running --> Queued: error recuperable
    Running --> Failed: error definitivo
    Waiting --> Completed: apruebas
    Waiting --> Rejected: rechazas
```

![Revisión de un resultado con su archivo y su hash](images/dashboard-approvals.png)

Apruebas una versión exacta, identificada por su SHA-256. Aprobar no entrega nada en UEDi. Las cancelaciones y reservas están en [ADR-0006](decisions/0006-job-lifecycle-leases-idempotency.md).

## Tareas de UEDi

El respaldo automático está **apagado por defecto**. Este es el recorrido cuando lo activas:

```mermaid
flowchart TD
    Sync["Sincroniza UEDi"] --> Type{"¿Solo puedes<br/>hacerla tú?"}
    Type -->|Sí| Alert["Aviso con más tiempo<br/>y lista en /partes"]
    Type -->|No| Remind["Avisos a 24 h y 3 h"]
    Remind --> Due{"¿Falta 1 h o menos<br/>y no hay entrega?"}
    Due -->|No| Remind
    Due -->|Sí| Safe{"¿Texto oculto o<br/>dirigido a la IA?"}
    Safe -->|Sí| Stop["Se detiene y te avisa"]
    Safe -->|No| Draft["Borrador y revisión<br/>independiente"]
    Draft -->|No aprueba| Stop
    Draft -->|Aprueba| Tell["Te lo manda por Telegram"]
    Tell -->|"/entregar"| Send["Entrega y comprueba<br/>el archivo"]
    Tell -->|"/cancelar"| End["No entrega"]
    Tell -->|Sin respuesta a 10 min del cierre| Live{"¿Ya entregaste o<br/>cambiaste algo?"}
    Live -->|Sí| End
    Live -->|No| Send
```

Las ventanas cortas y los cuestionarios tienen reglas propias en [ADR-0028](decisions/0028-auto-draft-and-deadline-fallback-submission.md). El detalle técnico de cómo el motor recolecta, clasifica, responde y envía cuestionarios de Moodle está en [Motor de cuestionarios](QUIZ_ENGINE.md). La protección contra texto malicioso está en [ADR-0030](decisions/0030-untrusted-text-and-prompt-injection.md).

## Clases

```mermaid
flowchart TD
    Cal["Google Calendar<br/>o /horario"] --> Ask["Aviso en Telegram con<br/>«No entrar hoy»"]
    Ask --> Block{"¿Micrófono y cámara<br/>bloqueados?"}
    Block -->|No| Skip["No entra y avisa"]
    Block -->|Sí| Live["Sigue la clase con ponki-meet"]
    Live --> Notice["Avisos del catedrático y<br/>enlaces del chat a Telegram"]
    Live --> Text["Transcripción sin<br/>nombres de hablantes"]
    Drive["Grabación nueva en Drive"] --> Has{"¿Tiene<br/>transcripción?"}
    Has -->|No| None["Te avisa"]
    Has -->|Sí| Text
    Text --> Notes["Apuntes automáticos con IA"]
    Notes --> Atlas["Obsidian / ponki-atlas"]
    Text --> Dates["Fechas anunciadas y<br/>frases del catedrático"]
```

- Los avisos durante la clase buscan palabras y frases, **sin IA**. Los apuntes, el resumen y las fechas sí la usan.
- PonkiOS no habla, no escribe en el chat y no responde asistencia.
- En Drive lee solo el texto, sin descargar el video. El resumen y las fechas de una grabación se piden con un botón.

Instalación en [SETUP](SETUP.md#7-clases-en-vivo-opcional). Decisiones: [0033](decisions/0033-automatic-class-recordings.md), [0034](decisions/0034-automatic-notes-and-class-attendance.md) y [0035](decisions/0035-learned-teacher-phrases.md).

## Estudio

```mermaid
flowchart LR
    Notes["Preguntas de tus apuntes"] --> Cards["Tarjetas"]
    Quiz["Respuestas correctas<br/>según UEDi"] --> Cards
    Draft["Autoexamen de borradores"] --> Cards
    Cards --> Review["/repaso"]
    Cards --> Mock["/simulacro"]
    Review --> Rate["Te calificas"]
    Mock --> Rate
    Rate --> Next["Próxima fecha,<br/>antes del examen"]
    Next --> Review
    Rate --> Mastery["/dominio por tema"]
```

No usa IA. Las reglas están en [ADR-0031](decisions/0031-exam-study.md).

## Publicar una versión

```mermaid
flowchart LR
    PR["PR con CI en verde"] --> Mig{"¿Migración<br/>nueva?"}
    Mig -->|Sí| Neon["Respaldar y migrar Neon<br/>Registrar la revisión"]
    Mig -->|No| Merge["Fusionar a main"]
    Neon --> Merge
    Merge --> Deploy["Se despliegan API<br/>y dashboard"]
    Deploy --> Release["Crear el release"]
    Release --> PC["./install.sh --update<br/>en la PC"]
```

Los pasos completos están en [AGENTS.md](../AGENTS.md#publicar-una-versión).
