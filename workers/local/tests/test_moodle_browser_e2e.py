"""End-to-end Playwright browser tests against a realistic local Moodle 4.x HTTP server.

Exercises real Chromium navigation, silent OAuth2 SSO redirects, timed-quiz preflight modals,
multi-page POST -> 303 redirects with latency, all supported Moodle question types,
authenticated PNG images + canvas extraction, summary confirmation modal, and review grading.
"""

from __future__ import annotations

import base64
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from ponki_contracts.quizzes import (
    AIProviderName,
    EvaluationStatus,
    ExecutionStatus,
    MoodleAuthMode,
    QuestionType,
    QuizEngine,
    QuizExecutionConfig,
    QuizJobPayload,
    QuizMode,
    QuizMultimodalConfig,
    QuizQuestionRecord,
)
from ponki_worker.academic.autosubmit import render_simple_pdf
from ponki_worker.integrations.moodle.browser import (
    PersistentBrowserService,
    playwright_installed,
    system_browser_binary,
)
from ponki_worker.integrations.moodle.session import MoodleLabTarget
from ponki_worker.multimodal.capabilities import ProviderCapabilities
from ponki_worker.providers.base import ProviderAnswer
from ponki_worker.quizzes.runner import QuizRunner

# Distinct valid 1x1 PNGs (red and blue) so asset deduplication keeps both option images separate.
SAMPLE_PNG_RED = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
SAMPLE_PNG_BLUE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
SAMPLE_PNG = SAMPLE_PNG_RED
SAMPLE_PDF = render_simple_pdf("Guia de Examen", "La respuesta secreta del PDF es 42.")


def _has_real_browser() -> bool:
    if not playwright_installed():
        return False
    if system_browser_binary():
        return True
    cache = Path.home() / ".cache" / "ms-playwright"
    return cache.is_dir() and any(cache.glob("chromium*"))


class RealisticMoodleServer:
    """Local HTTP server mimicking Moodle 4.x /campus/ with realistic redirects & modals."""

    def __init__(self, *, nav_delay_s: float = 0.12) -> None:
        self.nav_delay_s = nav_delay_s
        self.saved_answers: dict[str, list[str]] = {}
        self.finished = False
        self.attempt_started = False
        self.sso_redirects = 0
        self.image_requests: list[str] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/campus"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        moodle = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return None

            def _cookies(self) -> dict[str, str]:
                raw = self.headers.get("Cookie") or ""
                out: dict[str, str] = {}
                for part in raw.split(";"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        out[k.strip()] = v.strip()
                return out

            def _is_logged_in(self) -> bool:
                return self._cookies().get("MoodleSession") == "live-session-123"

            def _send_html(
                self, body: str, *, status: int = 200, cookies: list[str] | None = None
            ) -> None:
                raw = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                for c in cookies or []:
                    self.send_header("Set-Cookie", c)
                self.end_headers()
                self.wfile.write(raw)

            def _redirect(self, location: str, *, cookies: list[str] | None = None) -> None:
                self.send_response(303)
                self.send_header("Location", location)
                for c in cookies or []:
                    self.send_header("Set-Cookie", c)
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)

                # Authenticated pluginfile images and PDFs
                if path.startswith("/campus/pluginfile.php/"):
                    if not self._is_logged_in():
                        self._redirect("/campus/login/index.php")
                        return
                    if path.endswith(".pdf"):
                        self.send_response(200)
                        self.send_header("Content-Type", "application/pdf")
                        self.send_header("Content-Length", str(len(SAMPLE_PDF)))
                        self.end_headers()
                        self.wfile.write(SAMPLE_PDF)
                        return
                    moodle.image_requests.append(path)
                    payload_png = SAMPLE_PNG_BLUE if "q3_b" in path else SAMPLE_PNG_RED
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(payload_png)))
                    self.end_headers()
                    self.wfile.write(payload_png)
                    return

                # Silent OAuth2 SSO redirect chain (mimics UEDi oauthalternateloginurl)
                if path == "/campus/login/index.php":
                    moodle.sso_redirects += 1
                    self._redirect("/campus/local/oauthalternateloginurl/index.php")
                    return
                if path == "/campus/local/oauthalternateloginurl/index.php":
                    self._redirect("/campus/auth/oauth2/login.php?id=1&sesskey=abc")
                    return
                if path == "/campus/auth/oauth2/login.php":
                    # Simulates silent SSO HTML redirect via JS after short delay
                    self._send_html(
                        """<!doctype html><html><head><title>SSO Redirect</title></head>
                        <body><p>Redirigiendo a OAuth2...</p>
                        <script>
                        setTimeout(() => {
                            window.location.href = '/campus/auth/oauth2/callback.php?code=ok';
                        }, 150);
                        </script></body></html>"""
                    )
                    return
                if path == "/campus/auth/oauth2/callback.php":
                    self._redirect(
                        "/campus/my/",
                        cookies=["MoodleSession=live-session-123; Path=/campus/; HttpOnly"],
                    )
                    return

                if not self._is_logged_in():
                    self._redirect("/campus/login/index.php")
                    return

                if path in ("/campus/my/", "/campus/my"):
                    self._send_html(
                        """<!doctype html><html><head><title>Área personal</title></head>
                        <body>
                          <nav class="usermenu" data-userid="42">
                            <span class="userinitials">ES</span>
                            <a href="/campus/login/logout.php?sesskey=abc">Salir</a>
                          </nav>
                          <h1>Área personal</h1>
                        </body></html>"""
                    )
                    return

                if path == "/campus/mod/quiz/view.php":
                    self._send_html(moodle._render_view_page())
                    return

                if path == "/campus/mod/quiz/attempt.php":
                    page_num = int((qs.get("page") or ["0"])[0])
                    if moodle.nav_delay_s:
                        time.sleep(moodle.nav_delay_s)
                    self._send_html(moodle._render_attempt_page(page_num))
                    return

                if path == "/campus/mod/quiz/summary.php":
                    if moodle.nav_delay_s:
                        time.sleep(moodle.nav_delay_s)
                    self._send_html(moodle._render_summary_page())
                    return

                if path == "/campus/mod/quiz/review.php":
                    self._send_html(moodle._render_review_page())
                    return

                self._send_html("<h1>404</h1>", status=404)

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8", errors="replace")
                form = parse_qs(raw_body)

                if not self._is_logged_in():
                    self._redirect("/campus/login/index.php")
                    return

                if path == "/campus/mod/quiz/startattempt.php":
                    if moodle.nav_delay_s:
                        time.sleep(moodle.nav_delay_s)
                    moodle.attempt_started = True
                    # Simulate a client-side redirect hop that destroys the JS execution context
                    # mid-flight if the browser transport evaluates prematurely.
                    self._send_html(
                        """<!doctype html><html><body>Redirigiendo al intento...
                        <script>
                        setTimeout(() => {
                            window.location.replace('/campus/mod/quiz/attempt.php?attempt=1001&cmid=42&page=0');
                        }, 80);
                        </script></body></html>"""
                    )
                    return

                if path == "/campus/mod/quiz/processattempt.php":
                    if moodle.nav_delay_s:
                        time.sleep(moodle.nav_delay_s)
                    for k, v in form.items():
                        if k.startswith("q1001:"):
                            moodle.saved_answers[k] = v
                    if form.get("finishattempt") == ["1"]:
                        moodle.finished = True
                        self._send_html(
                            """<!doctype html><html><body>Finalizando...
                            <script>
                            setTimeout(() => {
                                window.location.replace('/campus/mod/quiz/review.php?attempt=1001&cmid=42');
                            }, 80);
                            </script></body></html>"""
                        )
                        return
                    thispage = int((form.get("thispage") or ["0"])[0])
                    if thispage < 2:
                        nxt = (
                            f"/campus/mod/quiz/attempt.php?attempt=1001&cmid=42&page={thispage + 1}"
                        )
                    else:
                        nxt = "/campus/mod/quiz/summary.php?attempt=1001&cmid=42"
                    self._send_html(
                        f"""<!doctype html><html><body>Guardando página...
                        <script>
                        setTimeout(() => {{ window.location.replace({nxt!r}); }}, 80);
                        </script></body></html>"""
                    )
                    return

                self._send_html("<h1>404 POST</h1>", status=404)

        return Handler

    def _render_view_page(self) -> str:
        return """<!doctype html><html><head><title>Examen de Prueba</title></head>
        <body>
          <nav data-userid="42"><a href="/campus/login/logout.php">Salir</a></nav>
          <h1>Examen Completo de Prueba</h1>
          <p>Intentos permitidos: 1</p>
          <p>Límite de tiempo: 30 minutos</p>
          <form method="post" action="/campus/mod/quiz/startattempt.php" id="start-quiz-form">
            <input type="hidden" name="cmid" value="42">
            <input type="hidden" name="sesskey" value="abc">
            <button type="submit" id="start-btn" class="btn btn-primary">
              Intente resolver el cuestionario ahora
            </button>
          </form>
          <div id="preflight-container"></div>
          <script>
            document.getElementById('start-quiz-form').addEventListener('submit', function(e) {
              e.preventDefault();
              setTimeout(() => {
                document.getElementById('preflight-container').innerHTML = `
                  <div class="moodle-dialogue-wrap" role="dialog"
                       style="display:block;width:400px;height:200px;">
                    <div class="moodle-dialogue-bd">
                      <form id="mod_quiz_preflight_form" method="post"
                            action="/campus/mod/quiz/startattempt.php">
                        <input type="hidden" name="cmid" value="42">
                        <input type="hidden" name="sesskey" value="abc">
                        <p>El cuestionario tiene un límite de tiempo de 30 minutos.</p>
                        <input type="submit" name="submitbutton" id="id_submitbutton"
                               class="btn btn-primary" value="Comenzar intento">
                      </form>
                    </div>
                  </div>
                `;
              }, 120);
            });
          </script>
        </body></html>"""

    def _render_attempt_page(self, page: int) -> str:
        if page == 0:
            body = """
            <div id="question-1001-1" class="que multichoice deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">1</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">
                  Observa la figura y elige la capital de Guatemala:
                  <img src="/campus/pluginfile.php/10/question/q1_stem.png" alt="figura 1">
                </div>
                <div class="ablock"><div class="answer">
                  <div class="r0">
                    <input type="radio" name="q1001:1_answer" value="0" id="q1_opt0">
                    <label for="q1_opt0">a. Quetzaltenango</label>
                  </div>
                  <div class="r1">
                    <input type="radio" name="q1001:1_answer" value="1" id="q1_opt1">
                    <label for="q1_opt1">b. Ciudad de Guatemala</label>
                  </div>
                  <div class="qtype_multichoice_clearchoice">
                    <input type="radio" name="q1001:1_answer" value="-1" id="q1_clear">
                    <label for="q1_clear">Quitar mi elección</label>
                  </div>
                </div></div>
              </div></div>
            </div>

            <div id="question-1001-2" class="que truefalse deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">2</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">Python es un lenguaje interpretado.</div>
                <div class="ablock"><div class="answer">
                  <div class="r0">
                    <input type="radio" name="q1001:2_answer" value="1" id="q2_true">
                    <label for="q2_true">Verdadero</label>
                  </div>
                  <div class="r1">
                    <input type="radio" name="q1001:2_answer" value="0" id="q2_false">
                    <label for="q2_false">Falso</label>
                  </div>
                </div></div>
              </div></div>
            </div>
            """
            next_label = "Siguiente página"
        elif page == 1:
            body = """
            <div id="question-1001-3" class="que multichoice deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">3</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">
                  Selecciona todos los números primos mostrados en el lienzo:
                  <canvas id="c3" width="40" height="20"></canvas>
                </div>
                <div class="ablock"><div class="answer">
                  <div class="r0">
                    <input type="checkbox" name="q1001:3_choice0" value="1" id="q3_opt0">
                    <label for="q3_opt0">2
                      <img src="/campus/pluginfile.php/10/question/q3_a.png" alt="dos">
                    </label>
                  </div>
                  <div class="r1">
                    <input type="checkbox" name="q1001:3_choice1" value="1" id="q3_opt1">
                    <label for="q3_opt1">4
                      <img src="/campus/pluginfile.php/10/question/q3_b.png" alt="cuatro">
                    </label>
                  </div>
                  <div class="r0">
                    <input type="checkbox" name="q1001:3_choice2" value="1" id="q3_opt2">
                    <label for="q3_opt2">7</label>
                  </div>
                </div></div>
              </div></div>
            </div>

            <div id="question-1001-4" class="que shortanswer deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">4</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">¿Qué protocolo cifra el tráfico web sobre TLS?</div>
                <div class="ablock"><div class="answer">
                  <input type="text" name="q1001:4_answer" id="q4_ans" value="">
                </div></div>
              </div></div>
            </div>

            <div id="question-1001-5" class="que numerical deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">5</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">
                  Calcula 6 * 7 (consulta la
                  <a href="/campus/pluginfile.php/10/question/guia.pdf">guía PDF</a>):
                </div>
                <div class="ablock"><div class="answer">
                  <input type="text" name="q1001:5_answer" id="q5_ans" value="">
                </div></div>
              </div></div>
            </div>
            <script>
              const cv = document.getElementById('c3');
              const ctx = cv.getContext('2d');
              ctx.fillStyle = '#0055aa';
              ctx.fillRect(0, 0, 40, 20);
            </script>
            """
            next_label = "Siguiente página"
        else:
            body = """
            <div id="question-1001-6" class="que essay deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">6</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">Explica brevemente qué es una transacción ACID.</div>
                <div class="ablock"><div class="answer">
                  <div class="editor_atto_content" contenteditable="true" id="q6_atto"></div>
                  <textarea name="q1001:6_answer" id="q6_ans" style="display:none;"></textarea>
                </div></div>
              </div></div>
            </div>

            <div id="question-1001-7" class="que match deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">7</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">Empareja cada puerto con su servicio:</div>
                <div class="ablock"><div class="answer">
                  <table>
                    <tr>
                      <td class="text">Puerto 443</td>
                      <td>
                        <select name="q1001:7_sub0" id="q7_sub0">
                          <option value="0">Elegir...</option>
                          <option value="1">HTTPS</option>
                          <option value="2">SSH</option>
                        </select>
                      </td>
                    </tr>
                    <tr>
                      <td class="text">Puerto 22</td>
                      <td>
                        <select name="q1001:7_sub1" id="q7_sub1">
                          <option value="0">Elegir...</option>
                          <option value="1">HTTPS</option>
                          <option value="2">SSH</option>
                        </select>
                      </td>
                    </tr>
                  </table>
                </div></div>
              </div></div>
            </div>

            <div id="question-1001-8" class="que ddwtos deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">8</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">
                  El protocolo orientado a conexión es
                  <span class="place1 drop group1"></span>
                  y el no orientado a conexión es
                  <span class="place2 drop group1"></span>.
                </div>
                <div class="answercontainer">
                  <div class="draggrouphomes1">
                    <span class="draghome group1 choice1">TCP</span>
                    <span class="draghome group1 choice2">UDP</span>
                  </div>
                </div>
                <input type="hidden" class="placeinput place1 group1" name="q1001:8_p1" value="0">
                <input type="hidden" class="placeinput place2 group1" name="q1001:8_p2" value="0">
              </div></div>
            </div>

            <div id="question-1001-9" class="que ddimageortext deferredfeedback notyetanswered">
              <div class="info"><h3 class="no">Pregunta <span class="qno">9</span></h3></div>
              <div class="content"><div class="formulation clearfix">
                <div class="qtext">Arrastra el dispositivo de capa 3 sobre el diagrama:</div>
                <div class="ddarea">
                  <div class="droparea">
                    <img class="dropbackground"
                         src="/campus/pluginfile.php/10/question/q9_bg.png"
                         alt="diagrama red">
                    <div class="dropzones">
                      <span class="drop place1 group1"></span>
                    </div>
                  </div>
                  <div class="draghomes">
                    <span class="draghome group1 choice1">Router</span>
                    <span class="draghome group1 choice2">Switch</span>
                  </div>
                </div>
                <input type="hidden" class="placeinput place1 group1" name="q1001:9_p1" value="0">
              </div></div>
            </div>
            <script>
              document.getElementById('q6_atto').addEventListener('input', function() {
                document.getElementById('q6_ans').value = this.textContent;
              });
            </script>
            """
            next_label = "Terminar intento..."

        return f"""<!doctype html><html><head><title>Intento página {page}</title></head>
        <body>
          <nav data-userid="42"><a href="/campus/login/logout.php">Salir</a></nav>
          <div id="quiz-timer">Tiempo restante <span id="quiz-time-left">0:29:45</span></div>
          <form id="responseform" method="post" action="/campus/mod/quiz/processattempt.php">
            <input type="hidden" name="attempt" value="1001">
            <input type="hidden" name="thispage" value="{page}">
            <input type="hidden" name="sesskey" value="abc">
            {body}
            <div class="submitbtns">
              <input type="submit" name="next" class="mod_quiz-next-nav btn btn-primary"
                     value="{next_label}">
            </div>
          </form>
        </body></html>"""

    def _render_summary_page(self) -> str:
        return """<!doctype html><html><head><title>Resumen del intento</title></head>
        <body>
          <nav data-userid="42"><a href="/campus/login/logout.php">Salir</a></nav>
          <h1>Resumen del intento</h1>
          <form id="finish-form" method="post" action="/campus/mod/quiz/processattempt.php">
            <input type="hidden" name="attempt" value="1001">
            <input type="hidden" name="finishattempt" value="1">
            <input type="hidden" name="sesskey" value="abc">
            <button type="submit" id="finish-btn" class="btn btn-primary">
              Enviar todo y terminar
            </button>
          </form>
          <div id="finish-modal"></div>
          <script>
            document.getElementById('finish-form').addEventListener('submit', function(e) {
              if (window.__confirmedFinish) return;
              e.preventDefault();
              setTimeout(() => {
                document.getElementById('finish-modal').innerHTML = `
                  <div class="modal show" role="dialog" style="display:block;">
                    <div class="modal-footer">
                      <button type="button" class="btn btn-primary" data-action="save"
                              onclick="window.__confirmedFinish=true;
                                       document.getElementById('finish-form').submit();">
                        Enviar todo y terminar
                      </button>
                    </div>
                  </div>
                `;
              }, 100);
            });
          </script>
        </body></html>"""

    def _render_review_page(self) -> str:
        blocks = "\n".join(
            f'<div id="question-1001-{i}" class="que correct">'
            f'<div class="state">Correcta</div>'
            f'<div class="grade">Puntúa 1,00 sobre 1,00</div>'
            f"</div>"
            for i in range(1, 10)
        )
        return f"""<!doctype html><html><head><title>Revisión</title></head>
        <body>
          <h1>Revisión del intento</h1>
          <table class="quizreviewsummary">
            <tr><th>Calificación</th><td>9,00 de un máximo de 9,00 (100%)</td></tr>
          </table>
          {blocks}
        </body></html>"""


class DeterministicMultimodalProvider:
    """Fake AI provider that verifies received images and answers all 7 question types."""

    name = "mock-vision"
    model = "mock-vision-1"
    capabilities = ProviderCapabilities(images=True, cancellation=True)

    def __init__(self) -> None:
        self.seen_questions: list[QuizQuestionRecord] = []
        self.seen_images: dict[str, dict[str, tuple[bytes, str]]] = {}

    async def solve(
        self,
        question: QuizQuestionRecord,
        *,
        images: dict[str, tuple[bytes, str]] | None = None,
        timeout_seconds: float | None = None,
        cumulative: bool = False,
        prompt_override: str | None = None,
    ) -> ProviderAnswer:
        self.seen_questions.append(question)
        if images:
            self.seen_images[question.question_id] = dict(images)

        qtype = question.question_type
        if qtype is QuestionType.SINGLE_CHOICE:
            return ProviderAnswer(question_id=question.question_id, selected=[1])
        if qtype is QuestionType.TRUE_FALSE:
            return ProviderAnswer(question_id=question.question_id, selected=[0])
        if qtype is QuestionType.MULTIPLE_CHOICE:
            return ProviderAnswer(question_id=question.question_id, selected=[0, 2])
        if qtype is QuestionType.TEXT:
            if question.metadata.get("is_essay"):
                return ProviderAnswer(
                    question_id=question.question_id,
                    text="Garantiza atomicidad, consistencia, aislamiento y durabilidad.",
                )
            return ProviderAnswer(question_id=question.question_id, text="HTTPS")
        if qtype is QuestionType.NUMERIC:
            return ProviderAnswer(question_id=question.question_id, text="42")
        if qtype in (QuestionType.SELECT, QuestionType.MATCHING):
            if question.question_id.endswith("question-1001-8"):
                return ProviderAnswer(
                    question_id=question.question_id,
                    fields={"q1001:8_p1": "TCP", "q1001:8_p2": "UDP"},
                )
            if question.question_id.endswith("question-1001-9"):
                return ProviderAnswer(
                    question_id=question.question_id,
                    fields={"Zona 1": "Router"},
                )
            return ProviderAnswer(
                question_id=question.question_id,
                fields={"Puerto 443": "HTTPS", "Puerto 22": "SSH"},
            )
        raise AssertionError(f"Unexpected question type: {qtype}")

    async def cancel(self) -> None:
        return None

    async def close(self) -> None:
        return None


@pytest.mark.skipif(not _has_real_browser(), reason="playwright/browser not installed")
async def test_real_playwright_full_moodle_quiz_e2e(tmp_path: Path):
    moodle = RealisticMoodleServer(nav_delay_s=0.12)
    moodle.start()
    browser = PersistentBrowserService(headless=True, timeout_ms=20_000)
    try:
        cfg_dir = tmp_path / "cfg"
        data_dir = tmp_path / "data"
        target = MoodleLabTarget(
            slug="moodle-e2e",
            label="Local Moodle E2E",
            base_url=moodle.base_url,
            auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
            is_default=True,
        )
        runner = QuizRunner(config_dir=cfg_dir, data_dir=data_dir, browser_service=browser)
        provider = DeterministicMultimodalProvider()
        payload = QuizJobPayload(
            target="moodle-e2e",
            quiz_id="42",
            mode=QuizMode.DIRECT,
            engine=QuizEngine.PERSISTENT_BROWSER,
            provider=AIProviderName.OPENAI,
            model="mock-vision-1",
            execution=QuizExecutionConfig(
                question_timeout_ms=15_000,
                exam_timeout_ms=120_000,
                concurrency=1,
            ),
            multimodal=QuizMultimodalConfig(enabled=True, screenshot_fallback=False),
        )

        result = await runner.execute(
            payload,
            provider_override=provider,
            target_override=target,
        )

        assert result.execution_status is ExecutionStatus.COMPLETED
        assert result.questions_total == 9
        assert result.questions_answered == 9
        saved_run = runner.local_store.list_runs()[0]
        assert saved_run["moodle_attempt_id"] == "1001"
        assert moodle.sso_redirects >= 1
        assert moodle.attempt_started
        assert moodle.finished

        # Verify Moodle actually received all 9 answers across all 3 pages (including essay & D&D)
        assert moodle.saved_answers["q1001:1_answer"] == ["1"]
        assert moodle.saved_answers["q1001:2_answer"] == ["1"]
        assert moodle.saved_answers["q1001:3_choice0"] == ["1"]
        assert "q1001:3_choice1" not in moodle.saved_answers
        assert moodle.saved_answers["q1001:3_choice2"] == ["1"]
        assert moodle.saved_answers["q1001:4_answer"] == ["HTTPS"]
        assert moodle.saved_answers["q1001:5_answer"] == ["42"]
        assert "atomicidad" in moodle.saved_answers["q1001:6_answer"][0]
        assert moodle.saved_answers["q1001:7_sub0"] == ["1"]
        assert moodle.saved_answers["q1001:7_sub1"] == ["2"]
        assert moodle.saved_answers["q1001:8_p1"] == ["1"]
        assert moodle.saved_answers["q1001:8_p2"] == ["2"]
        assert moodle.saved_answers["q1001:9_p1"] == ["1"]

        # Verify all images (stem PNG, canvas, option PNGs, and ddimageortext bg PNG) reached AI
        q1_imgs = provider.seen_images.get("1001:question-1001-1") or {}
        assert len(q1_imgs) == 1
        assert next(iter(q1_imgs.values()))[0].startswith(b"\x89PNG\r\n\x1a\n")

        q3_imgs = provider.seen_images.get("1001:question-1001-3") or {}
        assert len(q3_imgs) == 3  # 1 canvas + 2 option PNGs
        for raw, mime in q3_imgs.values():
            assert mime == "image/png"
            assert raw.startswith(b"\x89PNG\r\n\x1a\n")

        q9_imgs = provider.seen_images.get("1001:question-1001-9") or {}
        assert len(q9_imgs) == 1
        assert next(iter(q9_imgs.values()))[0].startswith(b"\x89PNG\r\n\x1a\n")

        # Verify PDF attached to Q5 was downloaded with session cookies and extracted for AI
        q5 = next(q for q in provider.seen_questions if q.question_id == "1001:question-1001-5")
        q5_text = "\n".join(b.value for b in q5.content if b.type == "text")
        assert "[PDF adjunto: guia.pdf]" in q5_text
        assert "La respuesta secreta del PDF es 42." in q5_text

        # Verify review grades reconciled
        assert result.evaluation_status is EvaluationStatus.GRADED
        assert result.accuracy == 1.0
    finally:
        await browser.close()
        moodle.stop()


@pytest.mark.skipif(not _has_real_browser(), reason="playwright/browser not installed")
async def test_playwright_survives_execution_context_destroyed_during_navigation():
    """Directly stress PlaywrightBrowserSession.evaluate() during mid-flight page navigation."""
    from playwright.async_api import async_playwright

    from ponki_worker.integrations.moodle.transports.browser import PlaywrightBrowserSession

    moodle = RealisticMoodleServer(nav_delay_s=0.05)
    moodle.start()
    try:
        async with async_playwright() as pw:
            launch_kwargs: dict[str, Any] = {"headless": True}
            chrome = system_browser_binary()
            if chrome and "chrome" in chrome:
                launch_kwargs["executable_path"] = chrome
            br = await pw.chromium.launch(**launch_kwargs)
            ctx = await br.new_context()
            page = await ctx.new_page()
            sess = PlaywrightBrowserSession(ctx, page, timeout_ms=15_000)

            # Load a page that navigates away mid-evaluate (after 40ms) while evaluate awaits 120ms.
            dest = moodle.base_url + "/auth/oauth2/login.php"
            await page.set_content(
                f"""<!doctype html><html><body>
                <script>
                  setTimeout(() => {{
                    window.location.href = {dest!r};
                  }}, 40);
                </script>
                <div id="before">loading</div>
                </body></html>"""
            )
            # Without retry-on-navigation-destroyed, this reliably raises:
            # "Execution context was destroyed, most likely because of a navigation"
            val = await sess.evaluate(
                "new Promise(r => setTimeout(() => r(document.title || 'ok'), 120))"
            )
            assert isinstance(val, str)
            assert val
            await sess.close()
            await br.close()
    finally:
        moodle.stop()


@pytest.mark.skipif(not _has_real_browser(), reason="playwright/browser not installed")
async def test_real_playwright_direct_start_without_modal_and_select_question(tmp_path: Path):
    """Covers quizzes without a preflight modal (direct POST -> 303) and SELECT/gapselect."""

    class DirectStartMoodle(RealisticMoodleServer):
        def _render_view_page(self) -> str:
            return """<!doctype html><html><head><title>Quiz Directo</title></head>
            <body>
              <nav data-userid="42"><a href="/campus/login/logout.php">Salir</a></nav>
              <form method="post" action="/campus/mod/quiz/startattempt.php">
                <input type="hidden" name="cmid" value="42">
                <button type="submit">Intente resolver el cuestionario ahora</button>
              </form>
            </body></html>"""

        def _render_attempt_page(self, page: int) -> str:
            return """<!doctype html><html><head><title>Quiz Directo P0</title></head>
            <body>
              <nav data-userid="42"><a href="/campus/login/logout.php">Salir</a></nav>
              <form method="post" action="/campus/mod/quiz/processattempt.php">
                <input type="hidden" name="attempt" value="1001">
                <input type="hidden" name="thispage" value="2">
                <div id="question-1001-1" class="que gapselect notyetanswered">
                  <div class="info"><h3 class="no">Pregunta <span class="qno">1</span></h3></div>
                  <div class="content"><div class="formulation">
                    <div class="qtext">El puerto seguro para HTTPS es:</div>
                    <div class="ablock"><div class="answer">
                      <p>
                        <label>Puerto</label>
                        <select name="q1001:1_p1" id="q1_p1">
                          <option value="0">Elegir...</option>
                          <option value="1">443</option>
                          <option value="2">80</option>
                        </select>
                      </p>
                    </div></div>
                  </div></div>
                </div>
                <input type="submit" name="next" value="Terminar intento...">
              </form>
            </body></html>"""

    moodle = DirectStartMoodle(nav_delay_s=0.08)
    moodle.start()
    browser = PersistentBrowserService(headless=True, timeout_ms=20_000)
    try:
        target = MoodleLabTarget(
            slug="moodle-direct",
            label="Local Moodle Direct",
            base_url=moodle.base_url,
            auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
            is_default=True,
        )
        runner = QuizRunner(
            config_dir=tmp_path / "cfg",
            data_dir=tmp_path / "data",
            browser_service=browser,
        )

        class SelectProvider(DeterministicMultimodalProvider):
            async def solve(self, question, **kwargs):
                assert question.question_type is QuestionType.SELECT
                return ProviderAnswer(question_id=question.question_id, fields={"0": "443"})

        payload = QuizJobPayload(
            target="moodle-direct",
            quiz_id="42",
            mode=QuizMode.DIRECT,
            engine=QuizEngine.PERSISTENT_BROWSER,
            provider=AIProviderName.OPENAI,
            model="mock-vision-1",
            execution=QuizExecutionConfig(question_timeout_ms=15_000, exam_timeout_ms=120_000),
            multimodal=QuizMultimodalConfig(enabled=True, screenshot_fallback=False),
        )
        res = await runner.execute(
            payload, provider_override=SelectProvider(), target_override=target
        )
        assert res.execution_status is ExecutionStatus.COMPLETED
        assert res.questions_total == 1
        assert res.questions_answered == 1
        assert moodle.saved_answers["q1001:1_p1"] == ["1"]
        assert moodle.finished
    finally:
        await browser.close()
        moodle.stop()
