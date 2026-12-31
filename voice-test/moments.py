"""Plans that wait for something: "when I'm back", "when I open VS Code", "when the battery is under 20", "when bitcoin
is under 60,000", "when Priya writes".

The plans themselves are in the rough book (rough.py). This looks every few seconds how things stand on the PC, and
every quarter of an hour on the web, and does what was planned when it is so.
"""

import asyncio
import ctypes
import re
import shutil
import time

from loguru import logger

import alerts
import announce
import apps
import elsewhere
import rough
import skills
from rough import Entry, book

AWAY = 5 * 60  # seconds without the keyboard and mouse after which the user was away
WEB_EVERY, WEB_FOR = 15 * 60, 7 * 24 * 3600
# What can be waited for, and how it is said back.
WHENS = {
    "back": "when you're back",
    "opens": "when {what} opens",
    "closes": "when {what} is closed",
    "battery": "when the battery is at {level} percent",
    "plugged_in": "when the PC is plugged in",
    "unplugged": "when the PC is unplugged",
    "web": "when {what}",
    "message": "when {what} writes",
}
BACK = re.compile(r"\W*(?:(?:hey|hi|okay|ok|so|arcon|alright|and)[\s,]+)*(?:i'?m|i am|we'?re) (?:finally |now )?back\b(?P<from> (?:from|at|home|now|again)\b[\w ]{0,25})?\W*", re.I)


def look(news: bool = False) -> dict:
    """How things stand on this PC. news: also who wrote just now, which is only looked up while somebody waits for it."""

    class Input(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("at", ctypes.c_uint)]

    last = Input(8, 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last))
    import psutil

    battery = psutil.sensors_battery()
    return {
        "idle": ((ctypes.windll.kernel32.GetTickCount() - last.at) & 0xFFFFFFFF) / 1000,
        "open": sorted({apps.app_of(x) for x in apps.windows()}),
        "battery": battery and round(battery.percent),
        "charging": bool(battery and battery.power_plugged),
        "disk": shutil.disk_usage("C:/").free / 1e9,
        "news": alerts.fresh() if news else None,
        "ears": announce.ears,
    }


async def now() -> dict | None:
    """None while the PC is off."""
    if elsewhere.ON_PC:
        return await asyncio.to_thread(look, bool(waiting("message")))
    import far

    return far.pc.now.get("moment") if far.pc.on else None


async def true_now(condition: str) -> str:
    """The facts if this is so right now, else nothing. server.py puts its own here: it looks on the web."""
    return ""


def words(entry: Entry) -> str:
    return WHENS[entry.after.removeprefix("when:")].format(what=entry.what, level=entry.level)


def waiting(kind: str = "") -> list[Entry]:
    return [e for e in book.of("after") if e.after.startswith(f"when:{kind}") and rough.mine(e)]


async def fire(entry: Entry, fact: str = ""):
    """It is so: tell it, or do what was planned."""
    if not entry.again:
        book.cross_out(entry)
    logger.info(f"What a plan waited for has happened: {entry.after}")
    start = fact or {"back": "Now that you're back:"}.get(entry.after.removeprefix("when:"), "You wanted to know:" if not entry.say else "")
    if entry.do:
        await rough.carry_out(entry.do, fact, entry.sure)
    else:
        await skills.speak_up(" ".join(filter(None, [start, entry.say])).strip(), True, must=True)


def back() -> list[Entry]:
    """The user is back: what waited for that. It is crossed out, so tell it or do it."""
    found = waiting("back")
    for entry in found:
        book.cross_out(entry)
    return found


class Watch:
    def __init__(self):
        self._before: dict | None = None
        self._away = False
        self._talked = time.monotonic()
        self._heard: set = set()  # the messages that were looked at already

    async def look(self):
        state = await now()
        if state and (before := self._before):
            opened, closed = set(state["open"]) - set(before["open"]), set(before["open"]) - set(state["open"])
            for entry in waiting():
                kind = entry.after.removeprefix("when:")
                level = state["battery"] if state["battery"] is not None else 101
                old = before["battery"] if before["battery"] is not None else 101
                if (
                    kind == "opens"
                    and any(entry.what.lower() == name.lower() for name in opened)
                    or kind == "closes"
                    and any(entry.what.lower() == name.lower() for name in closed)
                    or kind == "battery"
                    and (level <= entry.level < old if not state["charging"] else old < entry.level <= level)
                    or kind == "plugged_in"
                    and state["charging"] > before["charging"]
                    or kind == "unplugged"
                    and state["charging"] < before["charging"]
                ):
                    await fire(entry)
        if state and state.get("news") is not None:
            new = [n for n in state["news"] if n[0] not in self._heard]
            self._heard = {n[0] for n in state["news"]}
            for _, app, title, ago in new:
                for entry in waiting("message"):
                    if time.time() - ago >= entry.at and alerts.about(app, title, entry.what):
                        await fire(entry, f"{title or 'Somebody'} wrote to you, in {app}.")
        if state:
            self._away = self._away or state["idle"] > AWAY
            if self._away and state["idle"] < 10:
                self._away = False
                for entry in waiting("back"):
                    if time.time() - entry.at > AWAY:
                        await fire(entry)
        self._before = state or self._before

    async def web(self):
        for entry in waiting("web"):
            if time.time() < entry.due:
                continue
            entry.due = time.time() + WEB_EVERY
            book.save()
            if time.time() - entry.at > WEB_FOR:
                book.cross_out(entry)
                await skills.speak_up(f"I watched for a week whether {entry.what}, and it has not happened. I stop looking now.", True)
                continue
            if fact := await true_now(entry.what):
                await fire(entry, fact)

    async def keep(self):
        """Runs as long as ARCON does."""
        web: asyncio.Task | None = None
        while True:
            await asyncio.sleep(3)
            try:
                if waiting():
                    await self.look()
                    if not web or web.done():
                        web = asyncio.create_task(self.web())
                else:
                    self._before, self._away = None, False
            except Exception as e:
                logger.warning(f"Could not look whether a plan's time has come: {e!r}")


watch = Watch()
