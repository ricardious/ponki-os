"""When a quiz question must be left to the owner instead of being answered (ADR-0030).

Text a person cannot see, or that talks to an AI, means the question is not what it seems. It is
never sent to the model: it stays blank, and the owner is told which one it is.
"""

from collections.abc import Iterable
from typing import Any

from bs4 import BeautifulSoup, Tag

from ponki_contracts.quizzes import QuizQuestionRecord
from ponki_worker.hidden_text import hidden_html
from ponki_worker.untrusted import addresses_ai

HELD = "E_LEFT_TO_OWNER"  # error code of a question the runner refused to answer
HIDDEN = "hidden_text"  # key in the metadata of a parsed question
# Renderers keep an invisible copy of each formula for screen readers.
_FORMULAS = "[class*=MathJax], [class*=MJX], [class*=katex], mjx-container, math"


def hidden_in_question(parts: Iterable[Tag | None]) -> str:
    """Hidden text of the statement and its options, ignoring copies of rendered formulas."""
    soup = BeautifulSoup("".join(str(part) for part in parts if part is not None), "html.parser")
    for formula in soup.select(_FORMULAS):
        formula.decompose()
    return hidden_html(str(soup))


def reason_to_hold(question: QuizQuestionRecord) -> str:
    """Why the owner must answer this question, or ``""``."""
    if question.metadata.get(HIDDEN):
        return "tiene texto que no se ve a simple vista"
    blocks = [*question.content, *(b for option in question.options for b in option.content)]
    texts = [block.value for block in blocks if block.type != "image"]
    for select in question.metadata.get("selects") or []:
        texts.append(str(select.get("prompt") or ""))
        texts += [str(choice.get("label") or "") for choice in select.get("options") or []]
    return "tiene texto dirigido a una IA" if addresses_ai("\n".join(texts), *texts) else ""


def _plain(source: str) -> str:
    return BeautifulSoup(source, "html.parser").get_text(" ")


def quiz_warnings(raw_quiz: dict[str, Any]) -> list[str]:
    """The same signs in the name and description, before any attempt is opened."""
    intro = str(raw_quiz.get("intro") or "")
    found: list[str] = []
    if hidden_html(intro):
        found.append("la descripción tiene texto que no se ve a simple vista")
    if addresses_ai(_plain(str(raw_quiz.get("name") or "")), _plain(intro)):
        found.append("la descripción tiene texto dirigido a una IA")
    return found
