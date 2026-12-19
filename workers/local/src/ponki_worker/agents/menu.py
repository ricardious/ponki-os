"""Per-chat preferences. Remote choices never set hosts or import credentials."""

import re
import secrets
import subprocess
import time
from dataclasses import dataclass, field, replace
from typing import Literal

from pydantic import BaseModel, Field

from ponki_worker.agents.antigravity import MODEL_ID, AntigravityAdapter
from ponki_worker.agents.base import AgentAdapter, AgentPaths, write_private
from ponki_worker.agents.catalog import codex_models, google_models, opencode_models
from ponki_worker.agents.codex import CodexAdapter
from ponki_worker.agents.opencode import OpenCodeAdapter, OpenCodeSettings
from ponki_worker.errors import ConfigurationError

COMMANDS = ("provider", "model", "effort", "usage")
EFFORTS = {
    "antigravity": ("none", "low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high", "xhigh"),
    "opencode": ("low", "medium", "high", "max"),
}


class Selection(BaseModel):
    agent: Literal["antigravity", "codex", "opencode"] | None = None
    model: str | None = Field(default=None, max_length=160)
    base_profile: str | None = None
    effort: str | None = Field(default=None, pattern="^[a-z]{2,16}$")


@dataclass(frozen=True)
class Screen:
    text: str
    options: tuple[str, ...] = ()
    page: int = 0
    labels: dict[str, str] = field(default_factory=dict)
    command: str = "model"


def google_info(adapter: AntigravityAdapter, action: Literal["models", "usage"]) -> str:
    binary = adapter.binary()
    env = adapter.environment()
    if not binary or not adapter.auth_file.is_file():
        return ""
    try:
        result = subprocess.run(  # noqa: S603
            [str(binary), action],
            env=env,
            cwd=env["HOME"],
            timeout=10,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""
    return re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)


def quota(text: str) -> str:
    # Never relay the raw account report, which may include identity or billing data.
    rows = []
    for line in text.splitlines():
        percent = re.search(r"(?<![\d.])(?:100|\d{1,2})(?:\.\d+)?%", line)
        if not percent:
            continue
        label = re.search(r"\b(?:gemini|claude|gpt|deepseek)[\w.-]*\b", line, re.I)
        direction = (
            "restante"
            if re.search("remaining|left|available", line, re.I)
            else ("usado" if re.search("used|consumed", line, re.I) else "reportado")
        )
        rows.append(f"{label[0] if label else 'Google'} · {percent[0]} {direction}")
    return "\n".join(rows[:12]) or "Consulta la cuota con uv run ponki agent antigravity usage."


class ChatMenu:
    def __init__(self, paths: AgentPaths) -> None:
        self.paths = paths
        self.file = paths.config_dir / "agents" / "chat.json"
        self.pending: dict[str, tuple[float, Selection, str, str | Screen]] = {}
        self.catalog: tuple[float, str, list[str]] = (0, "", [])

    def load(self) -> Selection:
        return (
            Selection.model_validate_json(self.file.read_bytes())
            if self.file.exists()
            else Selection()
        )

    def agent(self, choice: Selection) -> str:
        primary = self.file.with_name("primary")
        return choice.agent or (primary.read_text().strip() if primary.exists() else "opencode")

    def profile(self, choice: Selection) -> OpenCodeSettings:
        oc = OpenCodeAdapter(self.paths)
        profile = oc.profiles().get(choice.model) if choice.model else oc.settings()
        if not profile and choice.base_profile and choice.model:
            base = oc.profiles().get(choice.base_profile)
            if base and choice.model.startswith(base.model.split("/", 1)[0] + "/"):
                profile = OpenCodeSettings(model=choice.model, allowed_hosts=base.allowed_hosts)
        if not profile:
            raise ConfigurationError(
                "Configura un modelo en la PC con ponki agent configure-opencode."
            )
        return profile

    def adapter(self, choice: Selection) -> AgentAdapter:
        name = self.agent(choice)
        if name == "opencode":
            profile = self.profile(choice)
            if choice.effort:
                profile = profile.model_copy(update={"variant": choice.effort})
            return OpenCodeAdapter(self.paths, profile=profile)
        if name not in ("codex", "antigravity") or (
            choice.model and not MODEL_ID.fullmatch(choice.model)
        ):
            raise ConfigurationError("Modelo o agente inválido.")
        cls = CodexAdapter if name == "codex" else AntigravityAdapter
        return cls(self.paths, model=choice.model, effort=choice.effort)

    def current(self) -> tuple[str, AgentAdapter]:
        try:
            adapter = self.adapter(self.load())
            provider = adapter.name
            if isinstance(adapter, OpenCodeAdapter) and (settings := adapter.settings()):
                provider += "/" + settings.model.split("/", 1)[0]
            return provider, adapter
        except (ValueError, OSError):
            raise ConfigurationError("Revisa la configuración del chat.") from None

    def describe(self, choice: Selection) -> str:
        name = self.agent(choice)
        model, effort = choice.model, choice.effort
        if name == "opencode":
            oc = OpenCodeAdapter(self.paths)
            profile = (
                self.profile(choice)
                if choice.base_profile
                else (oc.profiles().get(model) if model else oc.settings())
            )
            if profile:
                model, effort = profile.model, effort or profile.variant
        elif name == "antigravity":
            model = model or AntigravityAdapter(self.paths).model()
        return f"{name} · {model or 'predeterminado'} · esfuerzo {effort or 'predeterminado'}"

    def screen(self, command: str, value: str = "") -> Screen:
        try:
            return self._screen(self.load(), command, value)
        except ConfigurationError as exc:
            return Screen(str(exc))
        except (ValueError, OSError, KeyError):
            return Screen("No pude leer o guardar la selección. Revisa la configuración en la PC.")

    def _screen(self, choice: Selection, command: str, value: str) -> Screen:
        name = self.agent(choice)
        title = self.describe(choice)
        oc = OpenCodeAdapter(self.paths)
        if command == "usage":
            detail = (
                quota(google_info(AntigravityAdapter(self.paths), "usage"))
                if name == "antigravity"
                else "Consulta la cuota externa en la cuenta del proveedor."
            )
            return Screen(f"{title}\n{detail}")
        if command == "provider":
            profiles = oc.profiles()
            providers = {m.split("/", 1)[0] for m in profiles}
            options = (
                "default",
                "antigravity",
                "codex",
                *(f"opencode/{p}" for p in sorted(providers)),
            )
            if not value:
                return Screen(
                    f"{title}\nElige quién recibirá tus preguntas y el contexto académico. "
                    "default sigue al agente principal.",
                    options,
                )
            if value == "opencode" and (active := oc.settings()):
                value = "opencode/" + active.model.split("/", 1)[0]
            if value not in options:
                return Screen("Proveedor sin configurar. Usa /provider para ver las opciones.")
            if value.startswith("opencode/"):
                prefix = value.split("/", 1)[1] + "/"
                model = next(m for m in reversed(profiles) if m.startswith(prefix))
                if (active := oc.settings()) and active.model.startswith(prefix):
                    model = active.model
                new = Selection(agent="opencode", model=model)
            else:
                new = Selection(agent=None if value == "default" else value)
        elif command == "model":
            labels = {}
            models = []
            if name == "opencode":
                profile = self.profile(choice)
                prefix = profile.model.split("/", 1)[0] + "/"
                models = [m for m in oc.profiles() if m.startswith(prefix)]
                expires, cached_prefix, discovered = self.catalog
                if not value or (
                    value not in models and (expires < time.monotonic() or cached_prefix != prefix)
                ):
                    discovered = opencode_models(oc, prefix)
                    self.catalog = (time.monotonic() + 300, prefix, discovered)
                if value and value not in models and value not in discovered:
                    return Screen("Elige un modelo local de /model o cambia de /provider.")
                models.extend(discovered)
            elif not value and name == "antigravity":
                labels = google_models(google_info(AntigravityAdapter(self.paths), "models"))
            elif not value and name == "codex":
                labels = codex_models(CodexAdapter(self.paths))
            if not value:
                models.extend(labels)
                options = tuple(
                    dict.fromkeys(models if name == "opencode" else ["default", *models])
                )
                return Screen(
                    f"{title}\nUsa /model ID. Al cambiar se restablece el esfuerzo."
                    + (
                        "\nNo se pudo leer el catálogo de la sesión de PonkiOS."
                        if not models
                        else (
                            "\nSolo perfiles guardados. Catálogo no disponible."
                            if name == "opencode" and not discovered
                            else ""
                        )
                    ),
                    options,
                    labels=labels,
                )
            if name != "opencode" and not MODEL_ID.fullmatch(value):
                return Screen("Identificador inválido. Usa /model ID.")
            new = Selection(
                agent=name,
                model=None if value == "default" else value,
                base_profile=(choice.base_profile or profile.model)
                if name == "opencode" and value not in oc.profiles()
                else None,
            )
        elif command == "effort":
            options = ("default", *EFFORTS[name])
            if not value:
                return Screen(
                    f"{title}\nElige un nivel compatible con tu modelo. "
                    "Un esfuerzo mayor puede consumir más cuota.",
                    options,
                )
            if value not in options:
                return Screen("Nivel inválido. Consulta /effort.")
            new = Selection(
                agent=name,
                model=self.profile(choice).model if name == "opencode" else choice.model,
                base_profile=choice.base_profile,
                effort=None if value == "default" else value,
            )
        else:
            return Screen("Usa /provider, /model, /effort o /usage.")
        adapter = self.adapter(new)
        if adapter.problem():
            return Screen(f"{adapter.name} no está listo. Revisa ponki agent status en la PC.")
        self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_private(self.file, new.model_dump_json().encode())
        return Screen(f"Guardado para el chat · {self.describe(new)}")

    def buttons(self, command: str, screen: Screen) -> list[list[dict[str, str]]]:
        self.pending.clear()
        rows = []
        if not screen.options:
            return rows
        try:
            choice = self.load()
        except (ValueError, OSError):
            return rows

        def button(label: str, value: str | Screen) -> dict[str, str]:
            key = "ai:" + secrets.token_hex(10)
            self.pending[key] = (time.monotonic() + 300, choice, command, value)
            return {"text": label, "callback_data": key}

        start = screen.page * 10
        for value in screen.options[start : start + 10]:
            rows.append([button(screen.labels.get(value, value), value)])
        nav = []
        if start:
            nav.append(button("← Anterior", replace(screen, page=screen.page - 1, command=command)))
        if start + 10 < len(screen.options):
            nav.append(
                button("Siguiente →", replace(screen, page=screen.page + 1, command=command))
            )
        if nav:
            rows.append(nav)
        return rows

    def click(self, key: str) -> Screen:
        item = self.pending.pop(key, None)
        try:
            choice = self.load()
        except (ValueError, OSError):
            return Screen("Revisa la configuración del chat en la PC.")
        if item and time.monotonic() < item[0] and choice == item[1]:
            self.pending.clear()
            if isinstance(item[3], Screen):
                return item[3]
            return self.screen(item[2], item[3])
        return Screen("Menú vencido. Abre el comando de nuevo.")
