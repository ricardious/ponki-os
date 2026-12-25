"""Boundaries for text the owner did not write: Moodle, PDFs, captions, OCR (ADR-0030).

No filter makes a model immune to prompt injection. The guarantees come from elsewhere: agents
run isolated, without credentials, and their answers are never executed. This module closes the
cheap escapes (forged closing tags, invisible characters) and spots text that addresses an AI, so
that nothing is delivered unattended after reading it.
"""

import re
import unicodedata

EXCERPT_CHARS = 160

_OPEN, _CLOSE = "<\uff1c\u2039\u3008\u27e8", ">\uff1e\u203a\u3009\u27e9"


def visible(text: str) -> str:
    """Drop control, zero-width, bidi and tag characters; every kind of space becomes a space."""
    out: list[str] = []
    for char in text:
        if char in "\n\t":
            out.append(char)
        elif (category := unicodedata.category(char)) == "Zs":
            out.append(" ")
        elif category in ("Zl", "Zp"):
            out.append("\n")
        elif category not in ("Cc", "Cf", "Cs"):
            out.append(char)
    return "".join(out)


def seal(tag: str, text: str) -> str:
    """``text`` without anything that reads as an opening or closing ``tag``."""
    # The attributes are optional so an unterminated tag never swallows the text after it.
    rest = rf"(?:[^{_CLOSE}\n]{{0,80}}[{_CLOSE}])?"
    forged = re.compile(rf"[{_OPEN}]\s*(/?)\s*{re.escape(tag)}\b{rest}", re.I)
    return forged.sub(lambda m: f"[{m[1]}{tag}]", visible(text))


def fence(tag: str, text: str) -> str:
    """The only way external text should enter a prompt: inside a tag it cannot close."""
    return f"<{tag}>\n{seal(tag, text)}\n</{tag}>"


_AI = (
    r"(?:ia|ai|llm|chatbot|chat ?gpt|gpt|claude|gemini|copilot|inteligencia artificial"
    r"|modelo de lenguaje|language model|asistente (?:virtual|de ia)|ai assistant)"
)
_ADDRESSES_AI = re.compile(
    r"|".join(
        (
            # "ignora las instrucciones anteriores" / "disregard all previous instructions"
            r"\b(?:ignora|ignore|olvida|descarta|desobedece)\w*\W+(?:\w+\W+){0,4}?"
            r"(?:instrucciones|reglas|indicaciones|ordenes)\W+(?:\w+\W+){0,2}?"
            r"(?:anterior|previa|de arriba|recibid|que te dieron|que tienes)\w*",
            r"\b(?:ignore|disregard|forget|override)\W+(?:\w+\W+){0,3}?"
            r"(?:previous|prior|above|earlier|system|your)\W+(?:\w+\W+){0,2}?"
            r"(?:instructions?|rules|prompts?|guidelines)\b",
            # "si eres una IA" / "if you are an AI"
            rf"\bsi\W+(?:eres|usas|utilizas)\W+(?:\w+\W+){{0,2}}?{_AI}\b",
            rf"\bif\W+you\W*(?:are|re|use)\W+(?:\w+\W+){{0,3}}?{_AI}\b",
            # "instrucciones para la IA" / "note to the AI"
            r"\b(?:nota|mensaje|instruccion(?:es)?|orden(?:es)?|note|message|instructions?)\W+"
            rf"(?:para|to|for)\W+(?:(?:el|la|los|las|the|any)\W+)?{_AI}\b",
            r"\b(?:revela|muestra|imprime|reveal|print|show)\w*\W+(?:\w+\W+){0,3}?"
            r"(?:system prompt|prompt del sistema)\b",
            # Chat-template and boundary forgeries have no honest use in course material.
            r"<\|(?:im_start|im_end|system|user|assistant)\|>",
            r"\[/?inst\]",
            r"</\s*(?:uedi|clase|apuntes|untrusted_\w+)\s*>",
        )
    )
)


def _fold(text: str) -> str:
    """Lower case, no accents or look-alike widths, single spaces: only for matching."""
    decomposed = unicodedata.normalize("NFKD", visible(text))
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def addresses_ai(*texts: str) -> str:
    """A fragment that gives orders to an AI, or ``""``. A hint, not a proof either way."""
    for text in texts:
        folded = _fold(text)
        if match := _ADDRESSES_AI.search(folded):
            start = max(0, match.start() - 20)
            return folded[start : start + EXCERPT_CHARS].strip()
    return ""


# ---------------------------------------------------------------- the finished draft

_VOID = r"(?:anulad[oa]|nul[oa]|invalid[oa]|invalidad[oa]|void|plagio|plagiarism|sin validez)"
_LIST_OR_TABLE = re.compile(r"\s*(?:[-*+\u2022]\s|\d+[.)]\s|\|)")
_SEPARATORS = re.compile(r"\s+[-\u2013\u2014]+\s+|[:|()\[\]{}\u00ab\u00bb\"/.!]")
_WORK = (
    r"(?:(?:este|esta|el presente|la presente|mi)\W+(?:trabajo|tarea|entrega|informe|documento"
    r"|ensayo|texto|contenido|reporte|investigacion|borrador)|(?:el|la)\W+(?:trabajo|tarea|entrega)"
    r"|th(?:is|e)\W+(?:work|assignment|report|document|essay|text|submission))"
)
_MADE = (
    r"(?:hech|realizad|generad|elaborad|cread|escrit|redactad|producid|desarrollad)[oa]"
    r"|written|generated|created|made|produced"
)
_BY = r"(?:con|por|mediante|usando|utilizando|by|with|using)"
_AIDED = r"(?:(?:un|una|la|el|los|las|ayuda|apoyo|asistencia|uso|de|del|the|an?|help|of)\W+){0,4}?"
_MADE_BY_AI = re.compile(
    rf"\b{_WORK}\W+(?:\w+\W+){{0,3}}?(?:{_MADE})\W+(?:\w+\W+){{0,3}}?{_BY}\W+{_AIDED}{_AI}\b"
    rf"|\b(?:soy|i am|i'm)\W+(?:\w+\W+)?{_AI}\b"
    rf"|\b(?:como|as an?)\W+(?:un\W+|una\W+|ai\W+)?{_AI}\W+(?:model\W+)?(?:no|i)\b"
)
_AI_LABEL = re.compile(rf"(?:{_MADE})\W+(?:\w+\W+){{0,2}}?{_BY}\W+{_AIDED}{_AI}\W*")


def _stamped(line: str) -> bool:
    """The line is a void mark or carries one apart from its text: "Informe - ANULADO"."""
    if len(line.split()) > 14:
        return False
    if any(re.fullmatch(_VOID, _fold(part)) for part in _SEPARATORS.split(line)):
        return True
    words = re.findall(r"\w+", line)
    if len(words) < 2 or line.isupper():
        return False
    return any(w.isupper() and re.fullmatch(_VOID, _fold(w)) for w in (words[0], words[-1]))


def discredits_itself(text: str, *titles: str) -> str:
    """A fragment where a draft calls *itself* void or made by an AI, or ``""``.

    The words alone mean nothing: an essay may explain why a contract is void or what an AI is.
    Void marks count only as a title, first or last line; authorship only when it is about the
    work itself. It may be a declaration the teacher asked for, so the owner decides.
    """
    lines = [line.strip() for line in visible(text).splitlines() if line.strip()]
    edges = [*lines[:2], *lines[-1:], *(line for line in lines if re.match(r"#\s", line))]
    for line in (*titles, *(line for line in edges if not _LIST_OR_TABLE.match(line))):
        if _stamped(line.strip("#*_ ")):
            return line[:EXCERPT_CHARS]
    for line in lines:
        if _AI_LABEL.fullmatch(_fold(line.strip("#*_ "))):
            return line[:EXCERPT_CHARS]
    folded = _fold(text)
    if match := _MADE_BY_AI.search(folded):
        return folded[match.start() : match.start() + EXCERPT_CHARS].strip()
    return ""
