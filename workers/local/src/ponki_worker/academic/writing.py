"""Opt-in writing preferences. Keep only aggregate counts from owner-selected samples."""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

from ponki_worker.academic.session import write_private

Style = Literal["academico", "tecnico", "personal"]
CONNECTORS = (
    "por ejemplo",
    "por eso",
    "sin embargo",
    "en cambio",
    "además",
    "por tanto",
    "por lo tanto",
    "de hecho",
    "a partir de",
    "es decir",
    "en este caso",
    "aunque",
)
GUIDANCE = (
    "Redacta con naturalidad. Empieza por la idea o el problema concreto. Desarrolla cada "
    "párrafo con una razón, un dato o un ejemplo pertinente. Varía el ritmo y conecta las "
    "ideas por su significado. Evita introducciones genéricas, muletillas, adornos y listas "
    "innecesarias. No inventes fuentes, datos, experiencias ni resultados. Distingue hechos "
    "de supuestos. El enunciado y su idioma tienen prioridad sobre el estilo. Antes de "
    "responder, revisa la ortografía, la coherencia entre argumentos y conclusiones, las "
    "unidades y cada requisito. Indica en learning.explanation lo que falte verificar."
)
HELP = (
    "Usa /estilo academico, /estilo tecnico o /estilo personal.\n"
    "Para aprender, envía /estilo aprender seguido de un texto propio de al menos 40 palabras. "
    "Solo se guardan estadísticas locales. El mensaje sí pasa por Telegram.\n"
    "Ajusta el perfil personal con /estilo voz primera, impersonal o auto.\n"
    "/estilo ver muestra el perfil. /estilo olvidar lo borra."
)


class Patterns(BaseModel):
    model_config = ConfigDict(extra="forbid")
    words: NonNegativeInt = 0
    sentences: NonNegativeInt = 0
    paragraphs: NonNegativeInt = 0
    first_person: NonNegativeInt = 0
    examples: NonNegativeInt = 0
    connectors: dict[str, NonNegativeInt] = Field(default_factory=dict)

    def learn(self, sample: str) -> "Patterns":
        text = re.sub(r"\A---\r?\n.*?\r?\n---(?:\r?\n|$)", "", sample, flags=re.S)
        text = re.sub(
            r"```.*?```|~~~.*?~~~|https?://\S+|^#{1,6} [^\n]*", "", text, flags=re.S | re.M
        ).casefold()
        words = re.findall(r"[^\W\d_]+", text)
        if len(words) < 40:
            raise ValueError("Se necesitan al menos 40 palabras de prosa.")
        updated = self.model_copy(deep=True)
        updated.examples += 1
        updated.words += len(words)
        paragraphs = [p for p in re.split(r"\n\s*\n", text) if re.search(r"\w", p)]
        updated.paragraphs += len(paragraphs)
        updated.sentences += sum(
            1 for p in paragraphs for s in re.split(r"[.!?]+", p) if re.search(r"\w", s)
        )
        updated.first_person += sum(
            w in {"yo", "mi", "mis", "considero", "pienso", "observé", "noté", "creo", "encontré"}
            for w in words
        )
        for term in CONNECTORS:
            count = len(re.findall(rf"\b{term}\b", text))
            if count:
                updated.connectors[term] = updated.connectors.get(term, 0) + count
        return updated

    def describe(self, preference: str = "auto") -> str:
        phrases = sorted(
            (k for k in CONNECTORS if self.connectors.get(k)), key=lambda k: -self.connectors[k]
        )
        if not self.examples:
            return "Sin muestras confirmadas."
        voice = (
            "Primera persona cuando proceda."
            if preference == "primera"
            or (preference == "auto" and self.first_person >= self.examples)
            else "Tono impersonal."
        )
        return (
            f"Unas {max(1, round(self.words / max(1, self.sentences)))} palabras por oración "
            f"y {max(1, round(self.sentences / max(1, self.paragraphs)))} oraciones por párrafo. "
            f"{voice}"
            + (" Conectores frecuentes: " + ", ".join(phrases[:3]) + "." if phrases else "")
        )


class WritingProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Style = "academico"
    voice: Literal["auto", "primera", "impersonal"] = "auto"
    active: Patterns = Field(default_factory=Patterns)
    pending: Patterns | None = None

    @classmethod
    def load(cls, path: Path) -> "WritingProfile":
        try:
            return cls.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            return cls()

    def prompt(self) -> str:
        if self.mode == "personal" and self.active.examples:
            style = (
                "Estilo personal orientativo, sin forzar cifras ni expresiones. "
                + self.active.describe(self.voice)
            )
        elif self.mode == "tecnico":
            style = (
                "Estilo técnico. Prioriza términos precisos, condiciones, unidades y casos límite."
            )
        else:
            style = (
                "Estilo académico. Explica los conceptos con claridad y sustenta los argumentos."
            )
        return GUIDANCE + "\n" + style


def change_style(path: Path, command: str, sample: str = "") -> str:
    if command == "olvidar" and not sample:
        write_private(path, WritingProfile().model_dump_json())
        return "Perfil borrado. Estilo académico activo. Los mensajes anteriores se conservan."
    profile = WritingProfile.load(path)
    if sample and command not in ("aprender", "voz"):
        return HELP
    if command == "aprender":
        try:
            profile.pending = profile.active.learn(sample)
        except ValueError:
            return HELP
    elif command == "voz":
        if sample not in ("auto", "primera", "impersonal"):
            return HELP
        profile.voice = sample
    elif command == "confirmar":
        if not profile.pending:
            return "No hay una muestra pendiente."
        profile.active = profile.pending
        profile.pending = None
        profile.mode = "personal"
    elif command == "descartar":
        profile.pending = None
    elif command in ("academico", "tecnico", "personal"):
        if command == "personal" and not profile.active.examples:
            return "Primero confirma una muestra.\n" + HELP
        profile.mode = command
    elif command not in ("", "ver"):
        return HELP
    if command not in ("", "ver"):
        write_private(path, profile.model_dump_json(indent=2))
    result = (
        f"Estilo activo: {profile.mode}. Muestras: {profile.active.examples}.\n"
        f"Voz personal: {profile.voice}. {profile.active.describe(profile.voice)}"
    )
    if profile.pending:
        result += (
            "\nPropuesta: "
            + profile.pending.describe(profile.voice)
            + "\n/estilo confirmar para activarla o /estilo descartar."
        )
    return result + "\n" + HELP
