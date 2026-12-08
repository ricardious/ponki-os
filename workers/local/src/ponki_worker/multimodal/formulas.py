"""Extraction and normalization of MathJax, MathML, and LaTeX formulas from HTML."""

import re

from bs4 import BeautifulSoup

_TEX_DELIMS = re.compile(
    r"(\$\$.+?\$\$|\\\(.+?\\\)|\\\[.+?\\\]|\$(?!\s)([^$\n]+?)(?<!\s)\$)",
    re.DOTALL,
)


def _strip_delimiters(expr: str) -> str:
    s = expr.strip()
    if s.startswith("$$") and s.endswith("$$") and len(s) > 4:
        return s[2:-2].strip()
    if s.startswith(r"\(") and s.endswith(r"\)") and len(s) > 4:
        return s[2:-2].strip()
    if s.startswith(r"\[") and s.endswith(r"\]") and len(s) > 4:
        return s[2:-2].strip()
    if s.startswith("$") and s.endswith("$") and len(s) > 2:
        return s[1:-1].strip()
    return s


def extract_formulas(html_or_text: str) -> list[str]:
    """Extract LaTeX / MathJax / MathML expressions in document order without duplicates."""
    if not html_or_text:
        return []
    formulas: list[str] = []
    seen: set[str] = set()

    def _add(expr: str) -> None:
        cleaned = _strip_delimiters(expr)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            formulas.append(cleaned)

    soup = BeautifulSoup(html_or_text, "html.parser")

    # 1. MathJax <script type="math/tex"> or <script type="math/tex; mode=display">
    for script in soup.find_all("script"):
        stype = str(script.get("type") or "").lower()
        if "math/tex" in stype and script.string:
            _add(script.string)

    # 2. MathJax v3 / KaTeX <annotation encoding="application/x-tex">
    for ann in soup.find_all("annotation"):
        enc = str(ann.get("encoding") or "").lower()
        if "tex" in enc:
            _add(ann.get_text())

    # 3. <mjx-container data-tex="..."> or data-latex attributes
    for tag in soup.find_all(attrs={"data-tex": True}):
        _add(str(tag.get("data-tex") or ""))
    for tag in soup.find_all(attrs={"data-latex": True}):
        _add(str(tag.get("data-latex") or ""))

    # 4. Raw MathML <math> fallback when no TeX annotation was present
    for math_tag in soup.find_all("math"):
        if not math_tag.find("annotation"):
            text = " ".join(math_tag.get_text(" ").split())
            if text:
                _add(text)

    # 5. Inline / display TeX delimiters in plain text ($$...$$, \(...\), \[...\], $...$)
    plain = soup.get_text(" ")
    for match in _TEX_DELIMS.finditer(plain):
        _add(match.group(1))

    return formulas
