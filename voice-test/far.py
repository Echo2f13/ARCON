"""The user's PC, seen from the ARCON on the home server.

The server understands requests itself and lets the PC carry out what needs Windows: see share.py, which runs there. The PC's
graphics card also does the listening and speaking. When the PC is off, the server's processor does both, more slowly.
"""

import asyncio
import ntpath
import os
import time
import uuid
from types import SimpleNamespace

import httpx
import numpy as np
from loguru import logger

import apps
import day
import files
import lookup
import moments
import music
import names
import notes
import repos
import research
import runner
import skills
import voiceprint
import wake
from elsewhere import NotHere
from runner import How, Result
from share import TOKEN, packed, unpacked

ADDRESS = "http://127.0.0.1:17870/pc"  # the PC, at this end of the connection it opened
AWAY = "Your PC isn't connected, so I can't do that right now."
QUIET = {"lists": "", "players": [], "loud": False, "others": False, "gauges": {}, "recording": False, "download": False, "jobs": {}, "watches": {}, "moment": None}


class Lost(NotHere):
    """The connection broke after the PC had been asked, so it may have done it."""


class PC:
    """The connection: whether the PC is there, and how things stand on it.

    on: it can do things. quick: its graphics card is also free enough to listen and speak, which it is not during a game.
    """

    def __init__(self):
        self.on = False
        self._busy, self._fine, self._tried = False, 0, 0.0  # too slow lately; quick tests in a row since; the last test
        self._missed = 0  # questions in a row that it did not answer in time
        self.now = dict(QUIET)
        self.names = {"apps": {}, "projects": [], "hint": "ARCON.", "country": "US"}
        head = {"x-arcon-pc": TOKEN.read_text("utf-8").strip() if TOKEN.exists() else ""}
        wait = httpx.Timeout(4, connect=1)
        self.http = httpx.AsyncClient(base_url=ADDRESS, headers=head, timeout=wait)
        self.sync = httpx.Client(base_url=ADDRESS, headers=head, timeout=wait)  # for the threads that hear and speak

    def lost(self, why: Exception):
        if self.on:
            logger.warning(f"The PC is gone: {why!r}")
        self.on, self.now = False, dict(QUIET)

    @property
    def quick(self) -> bool:
        return self.on and not self._busy and not os.environ.get("ARCON_BUSY")  # the last one is for tests

    def slow(self, what: str):
        """It is there, but took too long. The server listens and speaks itself until the PC is quick again."""
        if not self._busy:
            logger.info(f"The PC is busy ({what}), so the server listens and speaks itself")
        self._busy, self._fine, self._tried = True, 0, time.monotonic()

    def failed(self, why: Exception, what: str):
        self.slow(what) if isinstance(why, httpx.TimeoutException) and not isinstance(why, httpx.ConnectTimeout) else self.lost(why)

    async def _test(self):
        """Whether a busy PC is quick again: two good tests in a row, some seconds apart.

        A card that rests is always slow at first: 0.5 s, then 0.22 s. Measured without waking it first, no test was ever
        good, and one slow moment left the server on its own until the next start.
        """
        if not self._busy or time.monotonic() - self._tried < 4:
            return
        self._tried = time.monotonic()
        try:
            (await self.http.post("/awake", timeout=1.5)).raise_for_status()
            began = time.monotonic()
            (await self.http.post("/awake", timeout=1)).raise_for_status()
        except httpx.HTTPError:
            self._fine = 0
            return
        self._fine = self._fine + 1 if time.monotonic() - began < 0.35 else 0
        if self._fine >= 2:
            self._busy = False
            logger.info("The PC is quick again, so it listens and speaks")

    async def keep(self):
        """Keep looking how things stand on the PC."""
        if os.environ.get("ARCON_ALONE"):
            return  # for tests: as if the PC were off
        while True:
            try:
                reply = await self.http.get("/around", params={"news": bool(moments.waiting("message"))})
                now = reply.raise_for_status().json()
                if now["lists"] != self.now["lists"]:
                    await self._read_names()
                if not self.on:
                    logger.info("The PC is connected")
                self.on, self.now, self._missed = True, now, 0
                await self._test()
            except httpx.ReadTimeout as e:
                self._missed += 1
                self.slow("looking how things stand") if self.on and self._missed < 4 else self.lost(e)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                self.lost(e)
            await asyncio.sleep(1.5 if self.on else 3)

    async def _read_names(self):
        self.names = (await self.http.get("/lists", timeout=10)).raise_for_status().json()
        apps._apps = {key: apps.App(**app) for key, app in self.names["apps"].items()}
        apps._listed = time.monotonic()

    async def ask(self, what: str, timeout: float = 10, **want):
        """Have the PC do something."""
        if not self.on:
            raise NotHere(what)
        try:
            reply = await self.http.post(f"/{what}", json=want, timeout=httpx.Timeout(timeout, connect=1))
            return reply.raise_for_status().json()
        except httpx.TransportError as e:
            self.failed(e, what)
            raise (NotHere if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)) else Lost)(what) from e

    async def became(self, number: str, tries: int = 1) -> Result:
        """What came of something the PC was asked for. It may be back in a few seconds."""
        for n in range(tries):
            if n:
                await asyncio.sleep(1.5)
            try:
                reply = (await self.http.post("/job", json={"number": number}, timeout=httpx.Timeout(8, connect=1))).raise_for_status().json()
                return Result(reply["say"], reply["note"], How(reply["how"]), reply["checked"])
            except (httpx.HTTPError, ValueError, KeyError) as e:
                logger.info(f"The PC did not say what became of it: {type(e).__name__}")
        return Result("", how=How.CANNOT_TELL)

    async def undo(self, number: str) -> bool | None:
        try:
            return await self.ask("undo", number=number)
        except (NotHere, httpx.HTTPError):
            return None

    def tell(self, what: str, **want):
        """The same, without waiting for it."""

        async def send():
            try:
                await self.ask(what, **want)
            except (NotHere, httpx.HTTPError) as e:
                logger.debug(f"The PC did not do {what}: {e!r}")

        if self.on:
            asyncio.ensure_future(send())


pc = PC()
LOST = {
    How.DONE: "Done. I lost the connection to your PC for a moment, but it worked.",
    How.NOT_DONE: "I lost the connection to your PC, and it did not get to that. Please ask me again.",
    How.CANNOT_TELL: "I lost the connection to your PC in the middle of that, so I can't tell whether it worked.",
    How.WAITING: "I lost the connection to your PC. Please ask me again.",
}

# -- what the PC can do ----------------------------------------------------------------------------

_call = ""  # the PC remembers for each call what was asked and found


def new_call():
    global _call
    _call = uuid.uuid4().hex


def on_pc(kind: type) -> type:
    """An ability that understands requests here and lets the PC do them."""

    class Far(kind):
        def __init__(self):
            super().__init__()
            self._call, self._asks, self._long = _call or "always", False, False
            self.choices: list[str] = []  # the answers its question can have, for the app

        @property
        def asked(self) -> bool:
            return self._asks

        @property
        def long(self) -> bool:
            return self._asks and self._long

        def _mine(self, turns, sure: bool) -> bool:
            """Whether the PC should look at a message. Most are plainly about something else, and asking takes time."""
            heard = turns[-1][1]
            if sure or self._asks or kind.__name__ in ("Apps", "Files", "Music", "Spotify"):  # these look at more than the words
                return True
            if kind.__name__ == "Browse":
                self._turns = turns
            return bool(self.plain(heard) or self.split(heard) or self._worth(heard))

        async def handle(self, turns, sure: bool = False) -> tuple[str, str, str]:
            heard = turns[-1][1]
            if not self._mine(turns, sure):
                return "", heard, ""
            try:
                if self.knows(heard):  # it will do something, so it goes into the book before it does
                    whole = {}

                    async def there() -> Result:
                        whole.update(await self._there(turns, sure=sure))
                        return self._came(whole)

                    came = await runner.run(kind.__name__, "by heart", there, lambda: self._asks, there=True)
                    return came.say, whole.get("rest", ""), came[1]
                done = await self._there(turns, sure=sure)
            except NotHere:
                if self.knows(heard):
                    return AWAY, "", ""
                apart = getattr(self, "split", lambda text: None)(heard)
                return (AWAY, apart["rest"], "") if apart else ("", heard, "")
            return done["say"], done["rest"], done["note"]

        async def act(self, want: dict, turns) -> tuple[str, str]:
            async def there() -> Result:
                return self._came(await self._there(turns, act=want))

            return await runner.run(kind.__name__, str(want.get("do", "")), there, lambda: self._asks, there=True)

        @staticmethod
        def _came(done: dict) -> Result:
            if "how" not in done:
                return runner.adapted((done["say"], done["note"]), False)
            return Result(done["say"], done["note"], How(done["how"]), done["checked"])

        async def _there(self, turns, **how) -> dict:
            """Let the PC's own ability look at it."""
            number = runner.next_number()
            want = {"call": self._call, "skill": kind.__name__, "turns": turns, "sure": False, "number": number} | how
            if kind.__name__ == "Reader":
                want["reader"] = {"at": self.at, "mute": self.mute, "stopped": min(time.monotonic() - self._stopped_at, 1e6)}
            try:
                done = await pc.ask("skill", timeout=150, **want)
            except Lost:
                self._asks, self.choices = False, []
                came = await pc.became(number, 3)
                return {"say": came.say or LOST[came.how], "note": came[1], "rest": "", "how": came.how, "checked": came.checked}
            except NotHere:
                self._asks, self.choices = False, []
                raise
            self._asks, self.hide, self.choices = done["asked"], done["hide"], done.get("choices", [])
            self._long = done.get("long", False)
            for name, value in done.get("reader", {}).items():
                setattr(self, name, value)
            for was in done.get("before", []):
                skills.before(was)
            if done.get("undo"):
                runner.can_undo()
            return done

    Far.__name__ = Far.__qualname__ = kind.__name__
    return Far


class Duck:
    """The music on the PC goes down while somebody talks."""

    def down(self):
        pc.tell("duck", down=True)

    def up(self, after: float = 1.2):
        pc.tell("duck", down=False, after=after)

    def restore(self):
        pass  # the PC does this itself


def gauges() -> dict:
    return pc.now["gauges"]


def job_went_well(kind: str) -> bool | None:
    return pc.now["jobs"].get(kind, [False, None])[1]


def job_runs(kind: str) -> bool:
    return pc.now["jobs"].get(kind, [False, None])[0]


async def watch_for(what: str) -> tuple[str, str]:
    """Let the PC watch its screen: (the name of the watch, what is in the way)."""
    try:
        done = await pc.ask("watch", timeout=30, what=what)
    except NotHere:
        return "", AWAY
    return done["name"], done["problem"]


def watching(name: str) -> bool:
    return not pc.now["watches"].get(name, [False, None])[0]


def seen(name: str):
    return pc.now["watches"].get(name, [False, None])[1]


def play_aloud(text: str):
    """Say something through the PC's speakers, outside a call."""
    if not pc.on:
        raise NotHere("the speakers")
    pc.sync.post("/play", json={"text": text}, timeout=90).raise_for_status()


# -- hearing and speaking --------------------------------------------------------------------------


def ears(near: type) -> type:
    """Speech recognition on the PC's card, or here while the PC is away. near: faster-whisper's model."""

    class Ears(near):
        def transcribe(self, sound, **want):
            if pc.quick:
                began, length = time.monotonic(), len(sound) / 16000
                try:
                    body = packed(want, (np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes()).body
                    reply = pc.sync.post("/hear", content=body, timeout=httpx.Timeout(1.5 + length / 10, connect=1))
                    parts = [SimpleNamespace(**part) for part in reply.raise_for_status().json()]
                    if time.monotonic() - began > 1 + length / 20:
                        pc.slow("listening")
                    return parts, None
                except httpx.HTTPError as e:
                    pc.failed(e, "listening")
            return super().transcribe(sound, **want)

        def encode(self, silence, *args, **kwargs):
            if not kwargs and not args and silence.ndim == 2 and not silence.any():  # only to keep the PC's card awake
                try:
                    if pc.quick:
                        pc.sync.post("/awake", timeout=httpx.Timeout(1, connect=1)).raise_for_status()
                except httpx.HTTPError as e:
                    pc.failed(e, "listening")
                return None
            return super().encode(silence, *args, **kwargs)

    return Ears


def hear_two(sound, language: str) -> tuple[str, str] | None:
    """What was said, in English or this language, from the PC's card. None if the PC is not there. See interpret.py."""
    if not pc.quick:
        return None
    try:
        body = packed({"between": language}, (np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes()).body
        reply = pc.sync.post("/hear", content=body, timeout=httpx.Timeout(12, connect=1))  # the first time it loads the model
        heard = reply.raise_for_status().json()[0]
        return heard["text"], heard["code"]
    except httpx.HTTPError as e:
        pc.failed(e, "listening")
        return None


def speak_on_pc(near, voices: list[str]):
    """Kokoro's way to make a piece of speech, on the PC's card when it is there. near: the way it does that here."""
    known: dict[bytes, str] = {}

    def make(self, sounds, style, speed, trim, pause=0.0):
        if not known:
            known.update({self.get_voice_style(name).tobytes()[:4096]: name for name in voices})
        name = known.get(style.tobytes()[:4096])
        if pc.quick and name:
            began = time.monotonic()
            try:
                want = {"sounds": sounds, "voice": name, "speed": speed, "trim": trim, "pause": pause}
                reply = pc.sync.post("/speak", json=want, timeout=httpx.Timeout(1.5 + len(sounds) / 200, connect=1))
                info, sound = unpacked(reply.raise_for_status().content)
                if time.monotonic() - began > 1 + len(sounds) / 400:
                    pc.slow("speaking")
                edges = info["edges"]
                return np.frombuffer(sound, np.float32).copy(), None if edges is None else np.array(edges, np.int64)
            except httpx.HTTPError as e:
                pc.failed(e, "speaking")
        return near(self, sounds, style, speed, trim, pause)

    return make


# -- where the server's own abilities look at the PC -----------------------------------------------


async def _players() -> list:
    return pc.now["players"]


async def _song(player) -> tuple[str, str]:
    return tuple(player["song"])


async def _loud() -> bool:
    return pc.now["loud"]


def _projects() -> list:
    return [SimpleNamespace(path=path, project=True, name=ntpath.basename(path)) for path in pc.names["projects"]]


def _show(path: str, select: bool = False):
    if not pc.on:
        raise NotHere("the folder")
    pc.sync.post("/open", json={"note": "", "page": ""}).raise_for_status()  # only ever ARCON's own folder


async def _show_note(self, file):
    await pc.ask("open", note=file.name, page="")


def _open_report(file):
    if not pc.on:
        raise NotHere("the report")
    pc.sync.post("/open", json={"note": "", "page": research.as_page(file.read_text("utf-8"), file.stem)}).raise_for_status()


async def _code() -> str:
    if not pc.on:
        return ""
    return (await pc.http.get("/code", timeout=15)).raise_for_status().json()


async def _forget_voice() -> bool:
    try:
        return await pc.ask("forget-voice")
    except (NotHere, httpx.HTTPStatusError):
        return False


def take_over():
    """From now on, the parts that ask Windows ask the PC."""
    music.players, music.playing, music.song = _players, lambda player: player["playing"], _song
    wake.music_out_loud, wake.others_listening = _loud, lambda: pc.now["others"]
    names.hint = lambda: pc.names["hint"]
    files.projects, files.show = _projects, _show
    repos.repos = _projects  # only to know their names; the PC looks which ones have git
    notes.Notes._show, research.open_report = _show_note, _open_report
    runner.ask_there, runner.undo_there = pc.became, pc.undo
    day.the_code, day.country = _code, lambda: pc.names["country"]
    voiceprint.other_copy = ("your PC", _forget_voice)
    slow = lookup.busy
    lookup.busy = lambda: slow() or pc.on and not pc.quick
