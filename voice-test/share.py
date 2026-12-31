"""What this PC does for the ARCON on the home server: its graphics card, its programs and its screen.

The server reaches these addresses only through the encrypted connection that link.py opens from here, and only with the
password in brain/state/pc-token. Nothing listens on the network.
"""

import asyncio
import contextvars
import dataclasses
import hmac
import json
import secrets
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from loguru import logger

import apps
import board
import card
import files
import interpret
import moments
import music
import runner
import names
import vault
import voiceprint
import wake
from day import country, the_code
from jobs import desk, unfinished
from screen import Screen
from skills import on_com, seeing_before

TOKEN = Path(__file__).resolve().parent / "brain" / "state" / "pc-token"
SERVER = "http://127.0.0.1:17870"  # the server's ARCON, at this end of the connection
KEEP = 4 * 3600  # seconds a call without news is remembered

# What server.py puts here when it starts.
abilities: Callable[[], list] = list
play: Callable[[str], None] = str
gauges: Callable[[], dict] = dict
recording: Callable[[], bool] = bool
model = None  # speech recognition
voice = None  # Kokoro
voice_thread = None

# Whether what is running now was asked for by the server. Tasks started meanwhile keep it.
for_server: contextvars.ContextVar[bool] = contextvars.ContextVar("for_server", default=False)


def token() -> str:
    if not TOKEN.exists():
        TOKEN.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return TOKEN.read_text(encoding="utf-8").strip()


def allowed(request: Request):
    # A website in the browser always names itself in "origin"; the server does not.
    if "origin" in request.headers or not hmac.compare_digest(request.headers.get("x-arcon-pc", "").encode(), token().encode()):
        raise HTTPException(403)


router = APIRouter(prefix="/pc", dependencies=[Depends(allowed)])


@dataclasses.dataclass
class Call:
    skills: dict
    used: float = 0.0
    task: asyncio.Task | None = None


_calls: dict[str, Call] = {}
_watches: dict[str, asyncio.Task] = {}


def packed(info, data: bytes = b"") -> Response:
    """Some facts and some sound in one answer."""
    head = json.dumps(info).encode()
    return Response(len(head).to_bytes(4, "little") + head + data, media_type="application/octet-stream")


def unpacked(body: bytes) -> tuple[dict, bytes]:
    size = int.from_bytes(body[:4], "little")
    return json.loads(body[4 : 4 + size]), body[4 + size :]


async def forget_voice_there() -> bool:
    """Delete the server's copy of the user's voice."""
    try:
        async with httpx.AsyncClient(timeout=5) as http:
            return bool((await http.post(f"{SERVER}/api/forget-voice", headers={"x-arcon-pc": token()})).raise_for_status().json())
    except (httpx.HTTPError, ValueError) as e:
        logger.warning(f"Could not delete the voice on the server: {e!r}")
        return False


@router.post("/forget-voice")
def forget_voice() -> bool:
    voiceprint.voice.forget()
    return True


async def tell_server(text: str, gentle: bool, private: bool = False, weight: str = "", kind: str = "", must: bool = False, number: str = "") -> bool:
    """Let the server say something, like "the build is done". weight and kind: see butler.tell, for what can wait. number: the server says it once, however often it gets it."""
    try:
        async with httpx.AsyncClient(timeout=60) as http:
            reply = await http.post(f"{SERVER}/api/from-pc", json={"text": text, "gentle": gentle, "private": private, "weight": weight, "kind": kind, "must": must, "number": number}, headers={"x-arcon-pc": token()})
            return bool(reply.raise_for_status().json())
    except (httpx.HTTPError, ValueError) as e:
        logger.warning(f"Could not tell the server: {e!r}")
        return False


@router.post("/skill")
async def skill(request: Request, want: dict = Body()):
    """Let one ability look at a message. If the server hangs up, because the user talks on, it is stopped, unless it is changing
    something already: see runner.py."""
    for old in [name for name, c in _calls.items() if time.monotonic() - c.used > KEEP]:
        del _calls[old]
    call = _calls.setdefault(want["call"], Call({}))
    if not call.skills:
        call.skills = {type(s).__name__: s for s in abilities()}
    call.used = time.monotonic()
    able = call.skills[want["skill"]]
    if reading := want.get("reader"):
        able.at, able.mute, able._stopped_at = reading["at"], reading["mute"], time.monotonic() - reading["stopped"]
    for_server.set(True)
    turns = [tuple(t) for t in want["turns"]]

    async def do() -> tuple[str, str, str, list[str], runner.Scope]:
        with seeing_before() as was, runner.request(want.get("number", "")) as scope:
            if "act" in want:  # the server has read it already
                say, note = await able.act(want["act"], turns)
                return say, "", note, was, scope
            return *(await able.handle(turns, want["sure"])), was, scope

    work = asyncio.create_task(do())
    gone = asyncio.create_task(request.receive())
    try:
        await asyncio.wait([work, gone], return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            logger.info(f"{want['skill']}: the server no longer wants this")
            return {}
        say, rest, note, was, scope = work.result()
    finally:
        work.cancel()
        gone.cancel()
    answer = {"before": was, "say": say, "rest": rest, "note": note, "asked": bool(able.asked), "hide": bool(getattr(able, "hide", False)), "choices": board.choices(able), "long": bool(getattr(able, "long", False))}
    if scope.result:
        answer |= {"how": scope.result.how, "checked": scope.result.checked, "undo": scope.can_undo}
    if hasattr(able, "hide"):
        able.hide = False
    if want["skill"] == "Reader":
        answer["reader"] = {"aloud": able.aloud, "at": able.at, "wanted": able.wanted}
        able.wanted = False
    return answer


@router.post("/job")
async def job(number: str = Body(embed=True)) -> dict:
    """What became of something the server asked for, when the connection broke or the server was restarted."""
    came = await runner.settle(number)
    return {"say": came.say, "note": came[1], "how": came.how, "checked": came.checked}


@router.post("/undo")
async def undo(number: str = Body(embed=True)) -> bool | None:
    return await runner.undo_number(number)


@router.post("/hear")
async def hear(request: Request):
    """Speech recognition on this PC's graphics card."""
    want, sound = unpacked(await request.body())

    def listen():
        heard = np.frombuffer(sound, np.int16).astype(np.float32) / 32768
        if "between" in want:  # interpreting: English or this language
            text, code = interpret.hear(heard, want["between"])
            return [{"text": text, "code": code}]
        parts, _ = model.transcribe(heard, **want)
        return [{"text": p.text, "no_speech_prob": p.no_speech_prob, "avg_logprob": p.avg_logprob, "start": p.start, "end": p.end} for p in parts]

    return await asyncio.to_thread(card.first, listen)


@router.post("/awake")
async def awake():
    """A tiny job that keeps the graphics card fast while somebody talks: see Ears in server.py."""
    shape = (model.feature_extractor.mel_filters.shape[0], 3000)
    await asyncio.to_thread(model.encode, np.zeros(shape, np.float32))


@router.post("/speak")
async def speak(want: dict = Body()):
    """One piece of speech, made on this PC's graphics card."""
    style = voice.get_voice_style(want["voice"])
    sound, edges = await asyncio.get_running_loop().run_in_executor(
        voice_thread, lambda: type(voice)._create_batch(voice, want["sounds"], style, want["speed"], want["trim"], want["pause"])
    )
    return packed({"edges": None if edges is None else [int(e) for e in edges]}, sound.astype(np.float32).tobytes())


def _went_well(kind: str) -> bool | None:
    job = next((j for j in reversed(desk.jobs) if j.do == kind), None)
    return None if not job or job.stopped else job.process.returncode == 0


def _ended_well(task: asyncio.Task):
    return task.result() if task.done() and not task.cancelled() and not task.exception() else None


@router.get("/around")
async def around(news: bool = False):
    """How things stand here. The server asks every second or two."""
    players, loud = [], False
    try:
        async with asyncio.timeout(2.5):
            for player in await music.players():
                players.append({"playing": music.playing(player), "song": list(await music.song(player)) if music.playing(player) else ["", ""]})
            loud = await wake.music_out_loud()
    except Exception as e:
        logger.debug(f"Could not look at the players: {e!r}")
    try:
        others = await asyncio.to_thread(wake.others_listening)
    except OSError:
        others = False
    return {
        "lists": f"{apps._listed:.0f} {len(files._folders)}",
        "players": players,
        "loud": loud,
        "others": others,
        "gauges": await asyncio.to_thread(gauges),
        "recording": await asyncio.to_thread(recording),
        "download": bool(await asyncio.to_thread(unfinished)),
        "jobs": {kind: [bool(desk.find(kind)), _went_well(kind)] for kind in ("build", "test", "lint")},
        "moment": await asyncio.to_thread(moments.look, news),
        "watches": {name: [task.done(), _ended_well(task)] for name, task in _watches.items()},
    }


@router.get("/lists")
async def lists():
    """The names of the apps and projects here, which the server needs to understand a request."""
    projects = await asyncio.to_thread(files.projects)
    return {
        "apps": {key: dataclasses.asdict(app) for key, app in apps._apps.items()},
        "projects": [f.path for f in projects],
        "hint": await asyncio.to_thread(names.hint),
        "country": country(),
    }


@router.post("/watch")
async def watch(what: str = Body(embed=True)):
    for_server.set(True)
    task, problem = await Screen.watch_for(what)
    name = f"{id(task)}" if task else ""
    if task:
        _watches[name] = task
    return {"name": name, "problem": problem}


@router.get("/code")
async def code() -> str:
    return await the_code()


@router.post("/duck")
async def duck(down: bool = Body(), after: float = Body(0)):
    music.duck.down() if down else music.duck.up(after)


@router.post("/play")
async def play_here(text: str = Body(embed=True)):
    await asyncio.to_thread(play, text)


@router.post("/open")
async def open_here(note: str = Body(""), page: str = Body("")):
    """Show one of ARCON's notes in Obsidian, or a report in the browser."""
    if page:
        file = Path(tempfile.gettempdir()) / "arcon-report.html"
        file.write_text(page, "utf-8")
        await asyncio.to_thread(files.show, str(file))
        return
    file = (vault.HOME / note).resolve()
    if not file.is_relative_to(vault.HOME.resolve()):
        raise HTTPException(400)
    if not note or not vault.VAULT:
        await asyncio.to_thread(files.show, str(file if file.exists() else vault.HOME))
    else:
        await on_com(files.run, "explorer.exe", f'"{vault.link(file)}"')
