import asyncio
import json
import socket
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from ponki_worker.agents.base import AgentOutput
from ponki_worker.classes.live import (
    NOTHING,
    Batch,
    Block,
    LiveClass,
    LiveReporter,
    Receiver,
    follow,
    load_token,
    merge,
    save,
)
from ponki_worker.classes.transcript import TEACHER, ClassStore
from ponki_worker.errors import ConfigurationError

TOKEN = "t" * 43
LECTURE = (
    "hoy vemos paginación de dos niveles con una tabla externa y otra interna "
    "el desplazamiento son los bits bajos de la dirección y el resto indexa las tablas "
) * 3


@pytest.fixture
def unused_tcp_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def batch(*blocks: tuple[int, str, str], session: str = "s" * 16) -> Batch:
    return Batch(session=session, blocks=[Block(id=i, speaker=w, text=t) for i, w, t in blocks])


def test_merge_keeps_refinements_and_scrolled_text():
    assert merge("", "hola") == "hola"
    assert merge("la tabla de pagina", "la tabla de páginas tiene") == "la tabla de páginas tiene"
    old = "uno dos tres cuatro cinco seis siete ocho"
    assert merge(old, "cinco seis siete ocho nueve diez") == f"{old} nueve diez"
    assert merge(old, "algo distinto por completo aquí") == "algo distinto por completo aquí"


def test_blocks_are_replaced_and_anonymized():
    clock = Clock()
    live = LiveClass(clock=clock)
    live.update(batch((0, "ANA PÉREZ", "hoy vemos paginación")))
    clock.now += 5
    live.update(batch((0, "ANA PÉREZ", LECTURE), (1, "JUAN GÓMEZ", "¿entra en el parcial?")))
    clock.now += 5
    live.update(batch((2, "ANA PÉREZ", "Sí, Juan Gómez, entra el viernes.")))
    cues = live.cues()
    assert [c.speaker for c in cues] == [TEACHER, "Estudiante 1", TEACHER]
    assert cues[0].text == " ".join(LECTURE.split())
    assert (cues[1].start, cues[2].start) == (5, 10)
    assert "Juan" not in cues[2].text
    assert "ANA" not in json.dumps([c.model_dump() for c in cues])


def test_same_ids_from_another_page_load_are_new_blocks():
    live = LiveClass(clock=Clock())
    live.update(batch((0, "A", "primera carga")))
    live.update(batch((0, "A", "segunda carga"), session="x" * 16))
    assert [c.text for c in live.cues()] == ["primera carga", "segunda carga"]


def test_settled_important_sentences_once():
    clock = Clock()
    live = LiveClass(clock=clock)
    live.update(batch((0, "A", "el examen parcial es el lunes"), (1, "A", "bueno sigamos")))
    assert live.settled_news() == []  # still changing
    clock.now += 10
    found = live.settled_news()
    assert [c.text for c in found] == ["el examen parcial es el lunes"]
    assert live.settled_news() == []
    live.update(batch((0, "A", "el examen parcial es el lunes y la tarea el martes")))
    clock.now += 10
    assert [c.text for c in live.settled_news()] == ["y la tarea el martes"]


class Agent:
    def __init__(self, answer: str = "Paginación de dos niveles.") -> None:
        self.prompts: list[str] = []
        self.answer = answer

    async def __call__(self, prompt: str) -> AgentOutput:
        self.prompts.append(prompt)
        return AgentOutput(self.answer)


def reporter(clock: Clock, agent: Agent | None) -> tuple[LiveReporter, list[str]]:
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)

    live = LiveClass(clock=clock)
    return LiveReporter(live, "SO2", send, agent, every_seconds=600, clock=clock), sent


def test_periodic_summary_only_of_new_text():
    clock, agent = Clock(), Agent()
    rep, sent = reporter(clock, agent)
    rep.live.update(batch((0, "ANA PÉREZ", LECTURE)))
    assert not asyncio.run(rep.summary())  # starts the timer
    clock.now += 601
    assert asyncio.run(rep.summary())
    assert sent == ["📚 SO2 · min 0\u20131\n\nPaginación de dos niveles."]
    assert "ANA" not in agent.prompts[0]
    assert "<clase>" in agent.prompts[0]
    clock.now += 601
    assert not asyncio.run(rep.summary())  # nothing new
    rep.live.update(batch((0, "ANA PÉREZ", LECTURE + " " + LECTURE)))
    clock.now += 601
    assert asyncio.run(rep.summary())
    assert "Paginación de dos niveles." in agent.prompts[1]  # earlier summary, not repeated
    assert agent.prompts[1].count("hoy vemos") == 3  # only the new words


def test_nothing_important_sends_nothing():
    clock = Clock()
    rep, sent = reporter(clock, Agent(f"{NOTHING}."))
    rep.live.update(batch((0, "A", LECTURE)))
    assert not asyncio.run(rep.summary(force=True))
    assert sent == []


def test_without_ai_only_alerts():
    clock = Clock()
    rep, sent = reporter(clock, None)
    rep.live.update(batch((0, "ANA PÉREZ", LECTURE), (1, "ANA PÉREZ", "la tarea es para el lunes")))
    clock.now += 700
    assert not asyncio.run(rep.summary())
    asyncio.run(rep.alerts())
    assert sent == ["⚠️ SO2 · en vivo\n\n• min 0 la tarea es para el lunes"]
    rep.live.update(batch((2, "ANA PÉREZ", "y el examen el viernes")))
    clock.now += 10
    asyncio.run(rep.alerts())
    assert len(sent) == 1  # held: one alert every two minutes
    clock.now += 120
    asyncio.run(rep.alerts())
    assert sent[1].endswith("y el examen el viernes")
    assert asyncio.run(rep.final()) is None


def test_final_summary_of_the_whole_class():
    clock, agent = Clock(), Agent("Pendientes: ninguno.")
    rep, sent = reporter(clock, agent)
    rep.live.update(batch((0, "ANA PÉREZ", LECTURE)))
    assert asyncio.run(rep.final()) == "Pendientes: ninguno."
    assert sent == ["🏁 SO2 · resumen final\n\nPendientes: ninguno."]
    assert "ANA" not in agent.prompts[0]


def test_live_reporter_html_mode_escapes_captions_and_formats_summary():
    clock = Clock()
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)

    live = LiveClass(clock=clock)
    rep = LiveReporter(
        live,
        "SISTEMAS OPERATIVOS 2 Sección A",
        send,
        Agent("**Tema**: <paginación>"),
        every_seconds=600,
        clock=clock,
        html=True,
    )
    live.update(batch((0, "ANA", LECTURE), (1, "ANA", "el parcial <hoy>")))
    clock.now += 700
    asyncio.run(rep.alerts())
    asyncio.run(rep.summary(force=True))
    assert "<b>Sistemas Operativos 2 · en vivo</b>" in sent[0]
    assert "&lt;hoy&gt;" in sent[0]
    assert "<b>Tema</b>: &lt;paginación&gt;" in sent[1]


def receiver() -> Receiver:
    return Receiver(LiveClass(clock=Clock()), TOKEN, 8765)


HEADERS = {
    "host": "127.0.0.1:8765",
    "authorization": f"Bearer {TOKEN}",
    "content-type": "application/json",
    "origin": "chrome-extension://abc",
}
BODY = json.dumps({"session": "s" * 16, "blocks": [{"id": 0, "speaker": "A", "text": "hola"}]})


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({}, 204),
        ({"host": "evil.example:8765"}, 403),
        ({"origin": "https://evil.example"}, 403),
        ({"authorization": "Bearer " + "x" * 43}, 401),
        ({"authorization": ""}, 401),
        ({"content-type": "text/plain"}, 415),
    ],
)
def test_receiver_checks(change, status):
    rec = receiver()
    assert rec.handle("POST", "/captions", HEADERS | change, BODY.encode()) == status
    assert rec.received == (1 if status == 204 else 0)


def test_receiver_rejects_other_requests():
    rec = receiver()
    assert rec.handle("OPTIONS", "/captions", HEADERS, b"") == 404
    assert rec.handle("POST", "/other", HEADERS, BODY.encode()) == 404
    assert rec.handle("POST", "/captions", HEADERS, b"{") == 400
    bad = json.dumps({"session": "../x", "blocks": []}).encode()
    assert rec.handle("POST", "/captions", HEADERS, bad) == 400


def test_follow_serves_on_loopback_until_stopped(unused_tcp_port):
    async def scenario() -> list[str]:
        clock = Clock()
        rep, sent = reporter(clock, None)
        rec = Receiver(rep.live, TOKEN, unused_tcp_port)
        stop = asyncio.Event()
        task = asyncio.create_task(follow(rep, rec, idle_seconds=60, stop=stop, tick=0.05))
        await asyncio.sleep(0.1)
        body = {"session": "s" * 16, "blocks": [{"id": 0, "speaker": "A", "text": "el parcial"}]}
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"http://127.0.0.1:{unused_tcp_port}/captions",
                json=body,
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert response.status_code == 204
            denied = await client.post(f"http://127.0.0.1:{unused_tcp_port}/captions", json=body)
            assert denied.status_code == 401
        clock.now += 10
        await asyncio.sleep(0.15)
        stop.set()
        await task
        return sent

    assert asyncio.run(scenario()) == ["⚠️ SO2 · en vivo\n\n• min 0 el parcial"]


def test_follow_stops_when_captions_stop(unused_tcp_port):
    async def scenario() -> None:
        clock = Clock()
        rep, _ = reporter(clock, None)
        rep.live.update(batch((0, "A", "hola")))
        clock.now += 61
        rec = Receiver(rep.live, TOKEN, unused_tcp_port)
        await asyncio.wait_for(
            follow(rep, rec, idle_seconds=60, stop=asyncio.Event(), tick=0.01), 2
        )

    asyncio.run(scenario())


def test_token_is_private_and_stable(tmp_path):
    with pytest.raises(ConfigurationError, match="classes live"):
        load_token(tmp_path)
    token = load_token(tmp_path, create=True)
    assert len(token) >= 32
    assert (tmp_path / "live.token").stat().st_mode & 0o077 == 0
    assert load_token(tmp_path) == token
    (tmp_path / "live.token").chmod(0o644)
    with pytest.raises(ConfigurationError, match="private"):
        load_token(tmp_path)


def test_saved_transcript_is_anonymized(tmp_path):
    live = LiveClass(clock=Clock())
    store = ClassStore(tmp_path)
    at = datetime(2026, 12, 4, 7, 10, tzinfo=ZoneInfo("America/Guatemala"))
    assert save(store, live, "SO2", at) is None
    live.update(batch((0, "ANA PÉREZ", LECTURE)))
    saved = save(store, live, "SO2", at)
    assert saved is not None
    assert saved.drive_id == "live-20261204-0710"
    assert store.load(saved.drive_id) == saved
    assert "ANA" not in (store.directory / "transcripts" / "live-20261204-0710.json").read_text()


def chat(*messages):
    return Batch.model_validate(
        {
            "session": "s" * 16,
            "blocks": [],
            "chat": [{"id": f"m{n}", "text": text, "links": links} for n, text, links in messages],
        }
    )


def test_chat_links_reach_telegram_once_and_without_names():
    clock = Clock()
    rep, sent = reporter(clock, None)
    rep.live.update(batch((0, "ANA PÉREZ", "hola a todos")))
    form = "https://forms.gle/abc"
    messages = [
        (1, "Dice ana pérez en el chat: llenen esto", [form]),
        (6, "repo", ["https://github.com/ana-pérez/ana pérez"[:28], "https://a.example/ANA"]),
        (2, "presente", []),
        (3, "El parcial será el viernes", []),
        (4, f"repito {form}", [form]),
        (5, "mal", ["javascript:alert(1)", "https://x.example/a b"]),
    ]
    rep.live.update(chat(*messages))
    rep.live.update(chat(*messages))
    asyncio.run(rep.chat())
    asyncio.run(rep.chat())
    assert len(sent) == 1
    assert sent[0].count(form) == 1
    assert "El parcial" in sent[0]
    assert "Dice Catedrático en el chat: llenen esto" in sent[0]
    assert "https://a.example/ANA" in sent[0]
    for hidden in ("ana pérez", "presente", "javascript", "x.example"):
        assert hidden not in sent[0]
    saved = rep.live.transcript("live-20261204-0710", "SO2", datetime(2026, 12, 4, tzinfo=UTC))
    assert [c.speaker for c in saved.cues] == [TEACHER, "Chat", "Chat", "Chat"]


def test_chat_is_kept_until_telegram_takes_it():
    rep, sent = reporter(Clock(), None)
    rep.live.update(chat((1, "guía", ["https://a.example/<b>"[:18]])))
    working = rep.send

    async def down(_):
        raise ConfigurationError("offline")

    rep.send = down
    with pytest.raises(ConfigurationError):
        asyncio.run(rep.chat())
    rep.send = working
    asyncio.run(rep.chat())
    assert len(sent) == 1
    assert rep.live.last_update is None  # the chat alone does not keep a class alive
