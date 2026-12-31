"""One ARCON leads: the one on the home server. This PC's ARCON helps it, and steps in when the server is away.

While the server leads, the window on the PC talks to the server's ARCON, and the PC's own keeps quiet: no reminders, no
briefing, no notes page. It keeps a fresh copy of the server's memory and reminders. When the server has been away for a few
minutes, the PC speaks the reminders itself. A call lands on the PC at once if the server does not answer. When the server is
back, it gets what happened meanwhile: reminders spoken, changed or new, and the calls, so that it learns from them.

link.json with "leads": "server" switches this on. Without it the PC's ARCON is on its own, as it always was.
"""

import asyncio
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, Body, Depends, Query
from loguru import logger

import butler
import catchup
import copies
import link
import share
import tasks
from elsewhere import ON_PC
from memory import CALLS
from reminders import Reminders, announcement
from voiceprint import voice

STATE = Path(__file__).resolve().parent / "brain" / "state"
MEMORY = Path(__file__).resolve().parent / "brain" / "workspace" / "MEMORY.md"
COPY = STATE / "from-server.json"  # its reminders, as they were a moment ago
DUTY = STATE / "standing-in.json"  # there while this PC stands in, so it goes on after a restart
FOR_SERVER = STATE / "calls-for-server"
PATIENCE = 180  # seconds without the server before this PC speaks the reminders


def _write(file: Path, text: str):
    new = file.with_suffix(".new")
    new.write_text(text, "utf-8")
    os.replace(new, file)


def _read(file: Path) -> dict:
    try:
        return json.loads(file.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def facts(job: dict) -> dict:
    """What makes a reminder, without what one machine's scheduler adds to it."""
    return {"name": job["name"], "shown": job["displayName"], "schedule": job["schedule"]}


def due(job: dict) -> datetime | None:
    return datetime.fromisoformat(job["schedule"]["at"]).astimezone() if job["schedule"]["kind"] == "at" else None


def moment(job: dict) -> tuple:
    """Its name and time, to see whether the user changed it."""
    return job["name"], due(job), job["schedule"].get("expr"), job["schedule"].get("everyMs")


class StandIn:
    def __init__(self):
        self.linked = ON_PC and link.settings().get("leads") == "server"
        self.near = False  # the server answers
        self.here = not self.linked or DUTY.exists()  # this ARCON does what nobody asks for: reminders, briefing
        self.about: dict = {}  # what the server says about its voice and attention
        self._seen, self._copied, self._stepped = time.monotonic(), 0.0, 0.0
        # server.py fills these in
        self.reminders: Reminders | None = None
        self.say: Callable[[str], Awaitable[bool]] | None = None
        self.calls: list = []
        self._http = httpx.AsyncClient(base_url=share.SERVER, timeout=httpx.Timeout(5, connect=1)) if self.linked else None

    def mine(self, plan) -> bool:
        """Whether this machine looks after a plan of the rough book. On the PC those of the server are only borrowed."""
        if not self.linked:
            return True
        since = catchup.since()
        if since and plan.at > since:
            return True  # made here, while the server is away
        return self.here and (not since or plan.after == "time" or plan.after.startswith("when:"))  # the server's own tasks and downloads are not here

    async def _ask(self, way: str, address: str, **want):
        reply = await self._http.request(way, address, headers={"x-arcon-pc": share.token(), "x-arcon": "1"}, **want)
        return reply.raise_for_status().json()

    async def call(self, offer: dict) -> dict | None:
        """Pass a call on to the server's ARCON. None if it does not answer."""
        if not self.linked:
            return None
        try:
            return await self._ask("POST", "/api/offer", json=offer, timeout=httpx.Timeout(12, connect=1))
        except (httpx.HTTPError, ValueError) as e:
            logger.warning(f"The server did not take the call, so it stays here: {e!r}")
            self.near = False
            self._borrow()
            return None

    async def only_me(self, only: bool):
        if self.linked and self.near:
            try:
                self.about["voice"] = await self._ask("POST", "/api/only-me", json=only, timeout=5)
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"The server did not take the setting: {e!r}")

    async def keep(self):
        """Runs as long as the PC's ARCON does."""
        while self.linked:
            try:
                await self._look()
            except Exception as e:
                logger.warning(f"Standing in: {e!r}")
            await asyncio.sleep(3)

    async def _look(self):
        now = time.monotonic()
        try:
            self.about = await self._ask("GET", "/api/voices")
        except (httpx.HTTPError, ValueError):
            if self.near and now - self._seen < 12:
                return  # one slow answer says nothing
            if self.near:
                logger.info("The home server is away")
            self.near = False
            if not self.here and now - self._seen > PATIENCE:
                await self._step_in()
            return
        if not self.near:
            logger.info("The home server is there")
        self.near, self._seen = True, now
        if self.calls:
            return  # what this call changes is handed over once it has ended
        if self.here or now - self._copied > 30:
            if await self._hand_back():
                if self.here and now - self._stepped > 600:
                    await share.tell_server("I am running on your home server again; it was away for a while.", True, weight="later", kind="server")
                self.here = False
                await self._copy()
                self._copied = now

    async def keep_copies(self):
        """Once a day, a full copy of what the server knows."""
        while self.linked:
            await asyncio.sleep(60)
            if self.near and copies.age() > 20:
                try:
                    logger.info(f"Copied what the server knows: {(await asyncio.to_thread(copies.fetch)).name}")
                except Exception as e:
                    logger.warning(f"Could not copy what the server knows: {e!r}")
                    await asyncio.sleep(900)

    def _borrow(self):
        """Work with the server's books from now on, until it is back."""
        try:
            copy = _read(COPY)
            if copy.get("books") and not catchup.borrowed():
                catchup.borrow(copy["books"])
                tasks.desk.take(copy.get("works", []))
        except Exception as e:
            logger.warning(f"Could not take the server's books: {e!r}")

    async def _copy(self):
        new = await self._ask("GET", "/api/copy", params={"voice": voice.mark()})
        last = _read(COPY)
        if any(new.get(part) != last.get(part) for part in ("reminders", "books", "works")):
            _write(COPY, json.dumps({"reminders": new["reminders"], "books": new.get("books"), "works": new.get("works", []), "at": time.time()}))
        if new.get("voice"):
            voice.take_over(new["voice"])
            logger.info("Took over the user's voice as the server knows it")
        if new["memory"] and new["memory"] != (MEMORY.read_text("utf-8") if MEMORY.exists() else ""):
            _write(MEMORY, new["memory"])

    async def _step_in(self):
        """The server has been away for a while: this ARCON takes over its reminders."""
        logger.info("This PC stands in for the home server")
        if self._copied and not self._stepped:  # it was there a moment ago. At the start of the PC the greeting says it
            await butler.tell("I can't reach your home server any more, so I'm running on your PC until it is back.", "soon", "server", lasts=1800)
        self._stepped = time.monotonic()
        self._borrow()
        now, took, spoken = datetime.now().astimezone(), {}, []
        _write(DUTY, json.dumps({"id": uuid.uuid4().hex, "took": took, "gone": spoken}))
        self.here = True
        for job in _read(COPY).get("reminders", []):
            try:
                if (at := due(job)) and at <= now:  # it was due in the last minutes
                    if await self.say(announcement(job["name"], at)):
                        spoken.append(job["id"])
                else:
                    took[job["id"]] = job | {"id": await self.reminders.put(job["name"], job["shown"], job["schedule"])}
            except Exception as e:
                logger.warning(f"Could not take over a reminder: {e!r}")
            _write(DUTY, json.dumps(_read(DUTY) | {"took": took, "gone": spoken}))

    async def _hand_back(self) -> bool:
        """Tell the server what happened here while it was away. True once nothing is left to tell."""
        duty = _read(DUTY)
        took, gone = duty.get("took", {}), list(duty.get("gone", []))
        jobs = {j["id"]: j for j in await self.reminders._jobs()}
        now = datetime.now().astimezone()
        if any((at := due(j)) and at <= now for j in jobs.values()):
            self.here = True  # it is being spoken right now
            return False
        same = {id for id, job in took.items() if (mine := jobs.get(job["id"])) and moment(mine) == moment(job)}
        gone += [id for id in took if id not in same]
        ours = {took[id]["id"] for id in same}
        new = [facts(j) for id, j in jobs.items() if id not in ours]
        spoken = [id for id in same if took[id]["id"] in self.reminders._said_run]
        files = sorted(FOR_SERVER.glob("*.json"))
        books, began = catchup.news(), catchup.since()
        works = [w for w in tasks.desk.finished() if began and w["ended"] > began and w["began"] not in {x["began"] for x in _read(COPY).get("works", [])}]
        if duty or new or files or books or works:
            if not duty:  # the same number if the answer gets lost and this is sent again
                _write(DUTY, json.dumps(duty := {"id": uuid.uuid4().hex, "took": {}, "gone": []}))
            news = {"books": books, "works": works, "id": duty.get("id") or uuid.uuid4().hex, "gone": gone, "spoken": spoken, "new": new, "calls": [_read(f) for f in files]}
            await self._ask("POST", "/api/hand-back", json=news, timeout=30)
            logger.info(f"Handed back to the server: {len(gone)} reminders done, {len(new)} new, {len(files)} calls")
            for job in jobs.values():
                await self.reminders._remove(job)
            for file in files:
                file.unlink()
            DUTY.unlink(missing_ok=True)
        catchup.give_back()
        for item in list(butler.kept.get("waiting", [])):  # what waited here for a good moment
            if await share.tell_server(item["text"], True, item["private"], item["weight"], item["kind"], number=item["id"]):
                butler.passed(item["id"])
        return True


stand = StandIn()


# -- the server's side -----------------------------------------------------------------------------

router = APIRouter(prefix="/api", dependencies=[Depends(share.allowed)])
TAKEN = STATE / "handed-back.json"  # what was handed back already, in case the PC did not hear that it arrived, or this one restarted in between


@router.get("/copy")
async def copy(voice_there: str = Query("", alias="voice")):
    """What the PC needs to step in. It asks every half minute."""
    stand.reminders.settled.set()  # it has nothing to hand back, or did so already
    jobs = await stand.reminders.waiting()
    return {"reminders": [facts(j) | {"id": j["id"]} for j in jobs], "memory": MEMORY.read_text("utf-8") if MEMORY.exists() else "",
            "books": catchup.all_books(), "works": tasks.desk.finished(), "voice": voice.kept() if voice.known and voice.mark() != voice_there else None}


@router.post("/hand-back")
async def hand_back(id: str = Body(), gone: list[str] = Body(), spoken: list[str] = Body(), new: list[dict] = Body(), calls: list[dict] = Body(), books: dict = Body({}), works: list[dict] = Body([])) -> bool:
    if id in (taken := _read(TAKEN).get("ids", [])):
        return True
    ours = stand.reminders
    jobs = {j["id"]: j for j in await ours._jobs()}
    for job in new:
        await ours.put(job["name"], job["shown"], job["schedule"])
    for one in gone:
        if one in jobs:
            await ours._remove(jobs[one])
    ours.elsewhere |= set(spoken)
    catchup.take(books)
    tasks.desk.take(works)
    for n, call in enumerate(c for c in calls if c.get("turns")):
        CALLS.mkdir(exist_ok=True)
        _write(CALLS / f"{datetime.now():%Y%m%d-%H%M%S}-{n:06d}.json", json.dumps(call, ensure_ascii=False))
    ours.page.changed()
    ours.settled.set()
    _write(TAKEN, json.dumps({"ids": [*taken, id][-50:]}))
    logger.info(f"The PC stood in: {len(gone)} reminders done, {len(new)} new, {len(calls)} calls")
    return True
