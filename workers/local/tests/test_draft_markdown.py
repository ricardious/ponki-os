"""The saved Markdown source stays intact. Only the PDF interprets the markup."""

import shutil

import pytest

from ponki_worker.academic.draft_pdf import PDF_TEMPLATES, _blocks, render_draft_pdf
from ponki_worker.notes.pdf import read_pdf

BODY = """## Función `saludar()`

Usa **negrita** y *cursiva*.

- Primer elemento
- Segundo elemento

```python
if ready:
    print("**literal**")
```

| Comando | Resultado |
| --- | --- |
| `a | b` | **Correcto** |

> Una cita.
"""


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")
@pytest.mark.parametrize("template", list(PDF_TEMPLATES))
def test_markdown_in_manual_pdf(tmp_path, template):
    path = tmp_path / "draft.pdf"
    path.write_bytes(render_draft_pdf("Prueba", "Curso", BODY, template))
    text = " ".join(" ".join(read_pdf(path).pages).split())
    for expected in (
        "saludar()",
        "negrita",
        "cursiva",
        "Primer elemento",
        "**literal**",
        "a | b",
        "Correcto",
        "Una cita.",
    ):
        assert expected in text
    for marker in ("`", "**negrita**", "*cursiva*", "##", "> Una", "python", "**Correcto**"):
        assert marker not in text


def test_outer_markdown_fence_keeps_real_code_and_whitespace():
    blocks = _blocks("~~~markdown\n" + BODY + "~~~", "minimalista")
    assert blocks[0]["kind"] == "heading"
    code = next(b for b in blocks if b["kind"] == "fence")
    assert code["value"] == 'if ready:\n    print("**literal**")\n'


def test_preserve_literal_characters_and_legacy_tables():
    blocks = _blocks("~~~js\nconst s = `x`;\n|a|b|\n|c|d|\n~~~\n\n| A | B |\n| 1 | 2 |", "word")
    assert blocks[0]["value"] == "const s = `x`;\n|a|b|\n|c|d|\n"
    assert blocks[1]["kind"] == "table"
    assert len(blocks[1]["value"]) == 2


def test_markdown_references_are_inert():
    text = '[Fuente](https://example.org)\n\n![Ejemplo](missing.png)\n\n#panic("stop")'
    pdf = render_draft_pdf("Ejemplo", "Curso", text, "word")
    assert pdf.startswith(b"%PDF")
    assert b"/URI" not in pdf
