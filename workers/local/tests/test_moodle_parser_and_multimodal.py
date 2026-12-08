"""Unit & integration tests for Moodle HTML parser (ES/EN), formulas, and multimodal pipeline."""

import base64
import io

import httpx
import pytest
from PIL import Image

from ponki_contracts.benchmarks import ContentBlock, QuestionType
from ponki_worker.integrations.moodle.parser import (
    parse_page,
    parse_quiz_html,
    parse_review_html,
)
from ponki_worker.multimodal.cache import MediaCache
from ponki_worker.multimodal.downloader import MediaSecurityError, SafeMediaDownloader
from ponki_worker.multimodal.extractor import MultimodalPipeline
from ponki_worker.multimodal.formulas import extract_formulas
from ponki_worker.multimodal.processor import MediaProcessor


def _make_png_bytes(
    color: tuple[int, int, int] = (255, 0, 0), size: tuple[int, int] = (16, 16)
) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), (0, 128, 255)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_webp_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), (0, 200, 100)).save(buf, format="WEBP")
    return buf.getvalue()


def test_parse_all_eight_question_types_es_and_en():
    png_b64 = base64.b64encode(_make_png_bytes()).decode("ascii")
    html = f"""
    <html><body>
      <div id="quiz-time-left">Tiempo restante 0:15:30</div>

      <div id="question-101-1" class="que multichoice">
        <div class="info"><h3 class="no">Pregunta <span class="qno">1</span></h3></div>
        <div class="qtext">
          Calcula <script type="math/tex">x^2 + 1</script> mirando el diagrama:
          <img src="data:image/png;base64,{png_b64}" alt="diagrama" />
          <table><tr><th>x</th><th>y</th></tr><tr><td>2</td><td>5</td></tr></table>
        </div>
        <div class="answer">
          <div class="r0"><input type="radio" id="q1_a" name="q101:1_answer" value="0" />
            <label for="q1_a">a. 5 <img src="https://lab.example.edu/opt0.png" /></label></div>
          <div class="r1"><input type="radio" id="q1_b" name="q101:1_answer" value="1" />
            <label for="q1_b">b. 7</label></div>
        </div>
      </div>

      <div id="question-101-2" class="que multichoice">
        <div class="info"><h3 class="no">Question <span class="qno">2</span></h3></div>
        <div class="qtext">Select all prime numbers</div>
        <div class="answer">
          <div class="r0">
            <input type="checkbox" id="q2_a" name="q101:2_choice0" value="1" />
            <label for="q2_a">2</label>
          </div>
          <div class="r1">
            <input type="checkbox" id="q2_b" name="q101:2_choice1" value="1" />
            <label for="q2_b">3</label>
          </div>
          <div class="r0">
            <input type="checkbox" id="q2_c" name="q101:2_choice2" value="1" />
            <label for="q2_c">4</label>
          </div>
        </div>
      </div>

      <div id="question-101-3" class="que truefalse">
        <div class="info"><h3 class="no">Pregunta <span class="qno">3</span></h3></div>
        <div class="qtext">PostgreSQL soporta transacciones ACID.</div>
        <div class="answer">
          <div>
            <input type="radio" id="q3_t" name="q101:3_answer" value="1" />
            <label for="q3_t">Verdadero</label>
          </div>
          <div>
            <input type="radio" id="q3_f" name="q101:3_answer" value="0" />
            <label for="q3_f">Falso</label>
          </div>
        </div>
      </div>

      <div id="question-101-4" class="que shortanswer">
        <div class="info"><h3 class="no">Pregunta <span class="qno">4</span></h3></div>
        <div class="qtext">Protocolo de capa de transporte orientado a conexión:</div>
        <div class="answer"><input type="text" name="q101:4_answer" value="" /></div>
      </div>

      <div id="question-101-5" class="que numerical">
        <div class="info"><h3 class="no">Question <span class="qno">5</span></h3></div>
        <div class="qtext">Value of pi to 2 decimals:</div>
        <div class="answer"><input type="text" name="q101:5_answer" value="" /></div>
      </div>

      <div id="question-101-6" class="que gapselect">
        <div class="info"><h3 class="no">Question <span class="qno">6</span></h3></div>
        <div class="qtext">Choose protocol:</div>
        <div class="answer">
          <select name="q101:6_p1">
            <option value="">Choose...</option>
            <option value="1">TLS</option>
            <option value="2">UDP</option>
          </select>
        </div>
      </div>

      <div id="question-101-7" class="que match">
        <div class="info"><h3 class="no">Pregunta <span class="qno">7</span></h3></div>
        <div class="qtext">Empareja puertos:</div>
        <div class="answer">
          <table class="answer">
            <tr>
              <td class="text">HTTP</td>
              <td>
                <select name="q101:7_sub0">
                  <option value="80">80</option><option value="443">443</option>
                </select>
              </td>
            </tr>
            <tr>
              <td class="text">HTTPS</td>
              <td>
                <select name="q101:7_sub1">
                  <option value="80">80</option><option value="443">443</option>
                </select>
              </td>
            </tr>
          </table>
        </div>
      </div>

      <div id="question-101-8" class="que ddimageortext">
        <div class="info"><h3 class="no">Pregunta <span class="qno">8</span></h3></div>
        <div class="qtext">Arrastra etiquetas:</div>
        <div class="answer"><span class="draghome">Nodo A</span></div>
      </div>
    </body></html>
    """
    qs = parse_quiz_html(html, base_url="https://lab.example.edu", attempt_id="att55")
    assert len(qs) == 8
    assert [q.question_type for q in qs] == [
        QuestionType.SINGLE_CHOICE,
        QuestionType.MULTIPLE_CHOICE,
        QuestionType.TRUE_FALSE,
        QuestionType.TEXT,
        QuestionType.NUMERIC,
        QuestionType.SELECT,
        QuestionType.MATCHING,
        QuestionType.UNSUPPORTED,
    ]
    q0 = qs[0]
    assert q0.remaining_ms == (15 * 60 + 30) * 1000
    assert q0.has_images is True
    assert any(b.type == "latex" and "x^2 + 1" in b.value for b in q0.content)
    assert any(b.type == "table" and "| x | y |" in b.value for b in q0.content)
    assert any(b.type == "image" for b in q0.options[0].content)
    assert not any(b.type == "image" for b in q0.options[1].content)


def test_stable_keys_survive_moodle_option_randomization():
    html_a = """
    <div id="q-1" class="que multichoice">
      <div class="qtext">¿Qué es TCP?</div>
      <div class="answer">
        <div>
          <input type="radio" id="a1" name="q" value="0"/>
          <label for="a1">a. Protocolo confiable</label>
        </div>
        <div>
          <input type="radio" id="a2" name="q" value="1"/>
          <label for="a2">b. Protocolo sin conexión</label>
        </div>
      </div>
    </div>
    """
    html_b = """
    <div id="q-99" class="que multichoice">
      <div class="qtext">¿Qué es TCP?</div>
      <div class="answer">
        <div>
          <input type="radio" id="b1" name="q" value="0"/>
          <label for="b1">a. Protocolo sin conexión</label>
        </div>
        <div>
          <input type="radio" id="b2" name="q" value="1"/>
          <label for="b2">b. Protocolo confiable</label>
        </div>
      </div>
    </div>
    """
    qa = parse_quiz_html(html_a)[0]
    qb = parse_quiz_html(html_b)[0]
    assert qa.question_key == qb.question_key
    assert qa.options[0].option_key == qb.options[1].option_key
    assert qa.options[1].option_key == qb.options[0].option_key


def test_formula_extraction_mathjax_mathml_and_inline_latex():
    html = r"""
    <p>Inline \(a^2 + b^2 = c^2\) and display $$\int_0^1 x\,dx$$.</p>
    <math><semantics>
      <annotation encoding="application/x-tex">\frac{1}{2}</annotation>
    </semantics></math>
    """
    formulas = extract_formulas(html)
    assert "a^2 + b^2 = c^2" in formulas
    assert r"\int_0^1 x\,dx" in formulas
    assert r"\frac{1}{2}" in formulas


def test_parse_review_html_deferred_vs_graded():
    deferred = (
        "<html><body>"
        "<div>Revisión no permitida hasta que cierre el cuestionario.</div>"
        "</body></html>"
    )
    assert parse_review_html(deferred)["available"] is False

    graded = """
    <html><body>
      <div>Calificación 1.5 / 2.0</div>
      <div id="q1" class="que correct"><div class="info"><div class="grade">1,00 de 1,00</div></div>
        <div class="rightanswer">La respuesta correcta es: A</div></div>
      <div id="q2" class="que partiallycorrect">
        <div class="info"><div class="grade">0.50 out of 1.00</div></div>
      </div>
    </body></html>
    """
    parsed = parse_review_html(graded, attempt_id="att1")
    assert parsed["available"] is True
    assert parsed["raw_score"] == 1.5
    assert parsed["max_score"] == 2.0
    assert parsed["questions"]["att1:q1"]["correct"] is True
    assert parsed["questions"]["att1:q2"]["score"] == 0.5


def test_parse_page_accessibility_snapshot_es_en():
    snap = (
        'heading "Pregunta 2"\n'
        "Puntúa: 2,0\n"
        'heading "Texto de la pregunta"\n'
        "  paragraph: Hola\n"
        'radio "Op A" [e1] checked\n'
        'button "Página siguiente" [e9]\n'
        "Tiempo restante 00:05:10"
    )
    parsed = parse_page(snap)
    assert parsed["number"] == 2
    assert parsed["options"][0]["checked"] is True
    assert parsed["timer"] == 310


async def test_multimodal_processor_ssrf_and_sha256_cache(tmp_path):
    proc = MediaProcessor()
    for raw, expected_mime in (
        (_make_png_bytes(), "image/png"),
        (_make_jpeg_bytes(), "image/jpeg"),
        (_make_webp_bytes(), "image/webp"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>', "image/svg+xml"),
    ):
        p = await proc.process_bytes(raw)
        assert p.mime_type == expected_mime

    # Dangerous SVG rejected
    with pytest.raises(MediaSecurityError):
        await proc.process_bytes(b"<svg><script>alert(1)</script></svg>", hint_mime="image/svg+xml")

    # SSRF protection blocks unauthorized host & unsafe redirect
    png = _make_png_bytes()
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if request.url.path == "/redirect-evil":
            return httpx.Response(302, headers={"location": "https://evil.invalid/img.png"})
        return httpx.Response(200, content=png, headers={"content-type": "image/png"})

    dl = SafeMediaDownloader(
        allowed_hosts={"lab.example.edu"},
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(MediaSecurityError):
        await dl.download("https://evil.invalid/x.png")
    with pytest.raises(MediaSecurityError):
        await dl.download("https://lab.example.edu/redirect-evil")

    cache = MediaCache(tmp_path / "cache", attempt_scope="run-1")
    pipe = MultimodalPipeline(cache, downloader=dl, processor=proc, enabled=True)
    b1, st1 = await pipe.enrich_blocks(
        [ContentBlock(type="image", value="https://lab.example.edu/fig1.png")]
    )
    assert len(b1) == 1
    assert b1[0].asset_id is not None
    assert "lab.example.edu" not in b1[0].value  # never leaks URL to model
    assert st1.cache_misses == 1
    assert calls == 2  # 1 blocked redirect + 1 valid fetch

    # Second fetch of same URL hits SHA-256 cache without hitting network
    _, st2 = await pipe.enrich_blocks(
        [ContentBlock(type="image", value="https://lab.example.edu/fig1.png")]
    )
    assert st2.cache_hits >= 1
    assert calls == 2
    await dl.close()
