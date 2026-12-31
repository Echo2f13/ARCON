"""When ARCON speaks up by itself: what is worth a word, and the right moment for it.

    now    something is wrong or runs out: said at once
    soon   news: said in the next quiet moment, when the user is at the PC but doing nothing for a few seconds, or in an open
           call when nobody talks. If they are away for a while, the phone gets it as a notification; at night it waits
    later  small talk: only told together with something else, or when they ask what is new

Everything that ARCON says unasked goes through this one queue, except a reminder, which rings at its minute: speak_up() for what
the user is waiting for, tell() for the rest. Each piece has a number, so it is told once, also when two machines know about it,
and it is on the disk until it was told, so a restart loses nothing.

Never in the middle of a game, a film, a meeting, or a sentence. Several things are told together. "What did I miss?" tells
everything again, and "don't tell me about visitors" switches one kind off.
"""

import asyncio
import json
import os
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable

from loguru import logger

import manner
import vault
from reminders import clock_words, length_words
from skills import Skill, Turns, bare, shape

STATE = Path(os.environ.get("ARCON_BUTLER") or vault.STATE / "butler.json")
PAUSE = 4  # seconds without the keyboard and mouse that are a quiet moment
THERE = 150  # after so many seconds they are probably not at the PC any more
CALM = 7  # seconds of silence in a call
APART = 8 * 60  # between two things that can wait
TO_PHONE = 4 * 60  # so long it waits for a moment at the PC before the phone gets it
DAY = (8, 23)  # the hours in which the phone may get what is not urgent
KINDS = {
    "visitors": "visitors on your website", "server": "your home server", "applications": "your job applications", "battery": "batteries", "breaks": "breaks and late nights", "disk": "full disks",
    "welcome": "good mornings by myself", "claude": "Claude", "tasks": "tasks that are left over", "weather": "rain that is coming", "week": "the week on Sunday evening",
    "messages": "new messages",
}  # fmt: skip

calls: list = []  # the open calls; server.py puts its own list here
home: Callable[[], str] = lambda: ""  # where the user lives
Say = Callable[[str, str, bool], Awaitable[bool]]


async def say(text: str, where: str, private: bool) -> bool:
    """Say it in the call or at the PC ("here"), or send it to the phone ("phone"). server.py puts its own here."""
    return False


async def urgent(text: str, private: bool) -> bool:
    """Say it wherever they can be reached, now. server.py puts its own here."""
    return False


async def around() -> dict | None:
    """How things stand at the PC: {"idle": seconds, "full": "game", "others": microphone in use, "battery", "charging", "disk"}. server.py puts its own here."""
    return None


class Kept:
    def __init__(self):
        try:
            self.all = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.all = {}

    def get(self, name: str, default=None):
        return self.all.get(name, default)

    def set(self, **new):
        self.all |= new
        STATE.parent.mkdir(parents=True, exist_ok=True)
        part = STATE.with_suffix(".part")
        part.write_text(json.dumps(self.all, ensure_ascii=False), encoding="utf-8")
        part.replace(STATE)


kept = Kept()
_told: dict[str, float] = {}  # when each kind was last told, on this machine's clock
_joins: dict[str, Callable[[list], str]] = {}  # how several of one kind are told as one


def told_at(kind: str) -> float:
    return _told.get(kind, -1e9)


def _done(items: list[dict]):
    """They were told: keep them for "what did I miss?"."""
    for item in items:
        _told[item["kind"]] = time.monotonic()
    gone = {i["id"] for i in items}
    kept.set(waiting=[i for i in kept.get("waiting", []) if i["id"] not in gone], numbers=[*kept.get("numbers", []), *gone][-200:], told=[*kept.get("told", []), *({"text": i["text"], "at": i["at"], "kind": i["kind"], "private": i["private"]} for i in items)][-40:])


def new_number() -> str:
    return f"{time.time():.3f} {random.random():.4f}"


def known(number: str) -> bool:
    """Whether it was told already, or waits."""
    return number in kept.get("numbers", []) or any(i["id"] == number for i in kept.get("waiting", []))


async def pass_on(item: dict) -> bool:
    """Give it to the user's other machine, if that one does the talking. server.py puts its own here."""
    return False


async def barred() -> str:
    """Why nothing but the urgent may be said right now: "game", "film", "call" (another program uses the microphone) or "night"."""
    if in_call(time.monotonic()):
        return ""  # they are talking to ARCON
    pc, now = await around(), datetime.now()
    if pc and pc["idle"] < THERE or pc and pc.get("full"):
        return pc.get("full") or ("call" if pc.get("others") else "")
    return "" if DAY[0] <= now.hour < DAY[1] else "night"


async def speak_up(text: str, gentle: bool = False, private: bool = False, must: bool = False, number: str = "") -> bool:
    """Say what the user waits for, like "the build is done": at once, or right after the game, the film, the meeting or the night.

    must: they asked for exactly this moment, so it does not wait. True once it is told, or safely in the queue."""
    if number and known(number):
        return True
    item = {"id": number or new_number(), "text": text, "kind": "", "weight": "soon", "private": private, "at": time.time(), "until": time.time() + 14 * 3600, "parts": []}
    if await pass_on(item | {"gentle": gentle, "must": must}):
        return True
    why = "" if must else await barred()
    kept.set(waiting=[*kept.get("waiting", []), item | {"saying": not why}][-30:])
    if why:
        logger.info(f"Something to tell waits: {why}")
        return True
    told = await now_or_later(text, gentle, private)
    if told:
        _done([item])
    else:
        settle([item["id"]])
    return True


def passed(number: str):
    """The other machine tells it."""
    kept.set(waiting=[i for i in kept.get("waiting", []) if i["id"] != number])


def settle(numbers: list[str]):
    """They were not told after all, so they wait like the others."""
    kept.set(waiting=[i | {"saying": False} if i["id"] in numbers else i for i in kept.get("waiting", [])])


async def now_or_later(text: str, gentle: bool, private: bool) -> bool:
    """Say it now, wherever they can be reached. server.py puts its own here."""
    return False


def after_restart():
    """What was being said when ARCON stopped was probably heard. "What did I miss?" still tells it, but it is not said twice."""
    if cut := [i for i in kept.get("waiting", []) if i.get("saying")]:
        _done(cut)


async def tell(text: str, weight: str = "soon", kind: str = "", private: bool = False, parts: list | None = None, join: Callable[[list], str] | None = None, lasts: float = 14 * 3600, number: str = ""):
    """Something worth a word. parts and join: more of the same kind before it is told becomes one sentence. lasts: seconds until it is old news.
    number: if another machine passed it on."""
    if kind in kept.get("off", []) or number and known(number):
        return
    if kind == "messages":  # old after three minutes, and nothing for the phone, which has its own notification
        lasts = min(lasts, 180)
    waiting = kept.get("waiting", [])
    if join:
        _joins[kind] = join
        if old := next((i for i in waiting if i["kind"] == kind and i.get("parts")), None):
            old["parts"] += parts or []
            old["text"] = join(old["parts"])
            kept.set(waiting=waiting)
            return
    if any(i["text"] == text for i in waiting):
        return
    item = {"id": number or new_number(), "text": text, "kind": kind, "weight": weight, "private": private, "at": time.time(), "until": time.time() + lasts, "parts": parts or []}
    kept.set(waiting=[*waiting, item][-30:])
    if weight == "now" and await urgent(text, private):
        _done([item])


def words(items: list[dict], now: float | None = None) -> str:
    """Several pieces of news as a butler would bring them."""
    now = now or time.time()
    items = sorted(items, key=lambda i: ("now", "soon", "later").index(i["weight"]))
    texts = [i["text"].rstrip() for i in items[:3]]
    if len(items) > 3:
        texts.append(f"And {len(items) - 3} smaller things; ask me what's new.")
    if len(items) == 1:
        return texts[0]
    old = now - min(i["at"] for i in items) > 3600
    return f"{'While you were away, ' if old else ''}{['two', 'three', 'a few'][min(len(items), 4) - 2]} things. ".replace("two things", "two things" if old else "Two things").replace("three", "three" if old else "Three").replace("a few", "a few" if old else "A few") + " ".join(texts)


def in_call(now: float) -> str:
    """ "talk" in the middle of a conversation, "quiet" when a call is open and nobody says anything, "" without a call anybody uses."""
    for brain in reversed(calls):
        silent = now - brain.heard
        if brain._busy or silent < CALM:
            return "talk"
        if silent < 240:
            return "quiet"
    return ""


async def moment(pc: dict | None, now: float | None = None) -> str:
    """Where a word would be welcome right now: "here", "phone" (they are not at the PC), or "" (wait)."""
    call = in_call(now or time.monotonic())
    if call == "talk":
        return ""
    if call == "quiet":
        return "here"
    if pc and pc["idle"] < THERE:
        if pc.get("full") or pc.get("others"):
            return ""  # a game, a film, or a meeting
        return "here" if pc["idle"] >= PAUSE else ""
    return "phone"


class Watch:
    """Looks every few seconds whether it is a good moment for what waits."""

    def __init__(self):
        self.last = -1e9
        self.away_since = 0.0

    def due(self, where: str, now: datetime) -> list[dict]:
        """What to say now, there."""
        waiting = [i for i in kept.get("waiting", []) if i["until"] > now.timestamp()]
        if len(waiting) != len(kept.get("waiting", [])):
            kept.set(waiting=waiting)
        waiting = [i for i in waiting if not i.get("saying")]
        real = [i for i in waiting if i["weight"] != "later"]
        if not where or not real:
            return []
        if where == "here":
            if time.monotonic() - self.last > APART or any(i["weight"] == "now" for i in real):
                return waiting
            return [i for i in real if i["kind"] == "messages"]
        ready = [i for i in real if now.timestamp() - i["at"] > TO_PHONE or i["weight"] == "now"]
        return ready if DAY[0] <= now.hour < DAY[1] or any(i["weight"] == "now" for i in ready) else []

    async def look(self, now: datetime | None = None):
        if not kept.get("waiting", []) or kept.get("hold", 0) > time.time():
            return
        pc = await around()
        where = await moment(pc)
        items = self.due(where, now or datetime.now())
        if not in_call(time.monotonic()) and not (pc or {}).get("ears"):  # without a talk or earphones the user reads them on the screen
            items = [i for i in items if i["kind"] != "messages"]
        if items:
            text = words(items)
            numbers = [i["id"] for i in items]
            kept.set(waiting=[i | {"saying": True} if i["id"] in numbers else i for i in kept.get("waiting", [])])
            told = False
            try:
                told = await say(text, where, any(i["private"] for i in items))
            finally:
                if told:
                    self.last = time.monotonic()
                    _done(items)
                else:
                    settle(numbers)

    async def keep(self, here):
        while True:
            await asyncio.sleep(2.5)
            try:
                if here():
                    await self.look()
            except Exception as e:
                logger.warning(f"Could not tell the news: {e!r}")


watch = Watch()

# -- the small things -------------------------------------------------------------------------------


def _dry(plain: str, *witty: str) -> str:
    """Now and then a dry remark, if they like that."""
    return random.choice(witty) if manner.jokes() and random.random() < 0.4 else plain


class Small:
    """What a good butler notices: batteries, a full disk, no break for hours, a late night before an early day."""

    def __init__(self):
        self.warned = {"PC": 101, "phone": 101}
        self.low = {"PC": False, "phone": False}  # whether it was under 80 while charging, so "full" is news
        self.active: float | None = None  # since when they have been at it
        self.break_told = 0.0
        self.gone: float | None = None

    def battery(self, name: str, level: int | None, plugged: bool) -> tuple[str, str] | None:
        """(what to say, its weight) about one battery."""
        if level is None:
            return None
        if plugged:
            self.warned[name] = 101
            if level < 80:
                self.low[name] = True
            if level >= 100 and self.low[name]:
                self.low[name] = False
                return (f"Your {name} is fully charged. You can unplug it.", "soon")
            return None
        self.low[name] = False
        limit = next((x for x in (5, 10, 20) if level <= x < self.warned[name]), None)
        if limit is None:
            return None
        self.warned[name] = limit
        if limit == 20:
            return (_dry(f"Your {name}'s battery is at {level} percent. Time to plug it in.", f"Your {name} is down to {level} percent and would appreciate a charger."), "now")
        if limit == 10:
            return (_dry(f"Your {name}'s battery is at {level} percent. It needs the charger now.", f"{level} percent left on your {name}. I'd rather not go down with the ship." if name == "PC" else f"{level} percent left on your {name}. This is its last polite request."), "now")
        return (f"Your {name} will switch off any minute: {level} percent left.", "now")

    def disk(self, free: float | None, now: datetime) -> tuple[str, str] | None:
        if free is None or free > 12 or now.timestamp() - kept.get("disk_told", 0) < 3 * 86400:
            return None
        kept.set(disk_told=now.timestamp())
        return (f"Your PC's disk has only {free:.0f} gigabytes free. Ask me what takes the space, and I'll look.", "soon")

    def sitting(self, idle: float | None, full: str, now: datetime) -> tuple[str, str] | None:
        """After two and a half hours without a break of five minutes."""
        at = now.timestamp()
        if idle is None or idle > 5 * 60 and not full:
            self.active = None
            return None
        self.active = self.active or at
        if at - max(self.active, self.break_told) < 2.5 * 3600:
            return None
        self.break_told = at
        long = length_words(round((at - self.active) / 1800) * 1800)
        return (_dry(f"You have been at it for {long} without a break. A few minutes away from the screen would do you good.", f"You have been at it for {long}. I don't need to stretch my legs, but you do."), "soon")

    def night(self, idle: float | None, first: datetime | None, now: datetime) -> tuple[str, str] | None:
        """Still up at night, although something begins early."""
        if idle is None or idle > 120 or not 0 <= now.hour < 5 or not first or first.date() != now.date() or first.hour >= 12 or kept.get("night_told", "") == f"{now:%Y-%m-%d}":
            return None
        if now.hour < 1 and first.hour > 8:
            return None
        kept.set(night_told=f"{now:%Y-%m-%d}")
        return (f"It is {clock_words(now)}, and your day begins at {clock_words(first)}. May I suggest some sleep?", "soon")

    def welcome(self, idle: float | None, now: datetime) -> bool:
        """The first time at the PC after the night."""
        at = now.timestamp()
        if idle is None or idle > 600:
            self.gone = self.gone or at - (idle or 0)
            return False
        gone, self.gone = self.gone, None
        if gone and at - gone > 4 * 3600 and 5 <= now.hour < 12 and kept.get("welcomed", "") != f"{now:%Y-%m-%d}":
            kept.set(welcomed=f"{now:%Y-%m-%d}")
            return True
        return False


small = Small()


def rain(hours: list[tuple[datetime, int]], now: datetime) -> str:
    """hours: (when it begins, the chance of rain). Something to say if it stays dry now and rains soon."""
    ahead = [(t, chance) for t, chance in hours if now - timedelta(hours=1) < t <= now + timedelta(hours=3)]
    if not ahead or ahead[0][1] >= 50:
        return ""  # it rains already, and they see that
    if not (wet := next(((t, c) for t, c in ahead[1:] if c >= 70), None)):
        return ""
    left = (wet[0] - now).total_seconds() / 3600
    return f"Rain is likely {'within the hour' if left < 1 else 'in about an hour' if left < 1.5 else 'in about two hours' if left < 2.5 else 'in about three hours'}. If you go out, take an umbrella."


async def sunday_or_rain(now: datetime) -> list[tuple[str, tuple[str, str]]]:
    """What comes at most once a day: the rain ahead, and the week on Sunday evening."""
    found, today = [], f"{now:%Y-%m-%d}"
    if 7 <= now.hour < 20 and home() and kept.get("rain") != today and "weather" not in kept.get("off", []):
        import lookup

        try:
            if said := rain(await lookup.rain_ahead(home()), now):
                kept.set(rain=today)
                found.append(("weather", (said, "soon")))
        except Exception as e:
            logger.warning(f"Could not look for rain: {type(e).__name__}")
    if 9 <= now.hour < 21 and "tasks" not in kept.get("off", []):
        import keeper

        if said := keeper.bring_up():
            found.append(("tasks", (said, "later")))
    if now.weekday() == 6 and 18 <= now.hour < 22 and kept.get("week") != today and "week" not in kept.get("off", []):
        kept.set(week=today)
        found.append(("week", ("The week is nearly over. If you like, ask me how your week was.", "later")))
    return found


async def notice(here, phone: Callable[[], Awaitable[dict | None]], first: Callable[[datetime], Awaitable[datetime | None]], every: float = 30):
    """Runs as long as ARCON does. phone(): how the phone is, or None. first(): when the first thing in the calendar begins."""
    rounds = 0
    while True:
        await asyncio.sleep(every)
        if not here():
            continue
        rounds += 1
        try:
            now, pc = datetime.now(), await around() or {}
            idle, found = pc.get("idle"), []
            found.append(("battery", small.battery("PC", pc.get("battery"), bool(pc.get("charging")))))
            found.append(("disk", small.disk(pc.get("disk"), now)))
            found.append(("breaks", small.sitting(idle, pc.get("full", ""), now)))
            if now.hour < 5 and idle is not None and idle < 120 and rounds % 10 == 0:
                found.append(("breaks", small.night(idle, await first(now), now)))
            if rounds % 20 == 0 and (state := await phone()):  # every ten minutes, so the phone sleeps in between
                found.append(("battery", small.battery("phone", state.get("battery"), bool(state.get("plugged")))))
            if small.welcome(idle, now) and "welcome" not in kept.get("off", []):
                found.append(("welcome", (f"{manner.time_of_day(now)}{', ' + manner.title() if manner.title() else ''}.", "soon")))
            if rounds % 30 == 1:
                found += await sunday_or_rain(now)
            for kind, what in found:
                if what:
                    await tell(what[0], what[1], kind, lasts=1800 if kind in ("breaks", "welcome", "battery") else 14 * 3600)
        except Exception as e:
            logger.warning(f"Could not look after the small things: {e!r}")


# -- asking for it, and switching it off -------------------------------------------------------------

NEWS = re.compile(r"(?:so |well )?(?:is there |do you have |have you got )?(?:anything|something|what(?:'s| is)|any) (?:new|news)(?: for me| today| with you| here| since \w+(?: \w+)?)?|what did i miss|did i miss (?:anything|something)|(?:is there )?anything (?:i should know|to report|i need to know)(?: about)?|(?:any|what(?:'s| are) the) updates?(?: for me)?|catch me up|(?:give me a |status )report", re.I)
ABOUT = {
    "messages": r"(?:new )?messages",
    "visitors": r"visit\w*|people on my (?:web)?site|(?:web)?site traffic", "server": r"(?:home |my )?server|homelab", "applications": r"(?:job )?applications?|companies|jobs", "battery": r"batter(?:y|ies)|charging",
    "breaks": r"breaks?|late nights?|sleep|bed ?time", "disk": r"dis[ck]s?(?: space)?|storage", "welcome": r"good mornings?|greetings?", "claude": r"claude", "weather": r"(?:the )?(?:rain|weather)", "week": r"(?:the |my )?weeks?", "tasks": r"(?:open |unfinished )?tasks?",
}  # fmt: skip
OFF = re.compile(r"(?:stop|don't|do not|no longer|never|quit)\b.{0,12}\b(?:tell(?:ing)?|notify(?:ing)?|inform(?:ing)?|warn(?:ing)?|remind(?:ing)?|bother(?:ing)?|report(?:ing)?)\b(?: me)?(?: again| any ?more)? (?:about|of|on|with|to take|when)\s+(?P<what>.+)", re.I)
ON = re.compile(r"(?:tell|notify|inform|warn|let)\b(?: me)?(?: know)? (?:again |always )?(?:about|of|when there(?:'s| is)(?: a| new)?)\s+(?P<what>.+?)(?: again| from now on)?", re.I)
WHAT = re.compile(r"what (?:do|will|would|can) you (?:tell|notify|warn)(?: me)?(?: about)?(?: by yourself| on your own| without being asked)|which notifications (?:do i get|are on)", re.I)


def about(text: str) -> str:
    return next((kind for kind, pattern in ABOUT.items() if re.fullmatch(rf"(?:my |the |any |new |website |low |taking )*(?:{pattern})(?: (?:on|to|of) my (?:web)?(?:site|portfolio))?(?: any ?more| again)?", text.strip(" .!?"), re.I)), "")


class Butler(Skill):
    SHAPE = shape(do=("news", "off", "on", "what", "none"), kind=("", *KINDS))

    def plain(self, text: str) -> dict | None:
        said = bare(text).replace("’", "'")
        if NEWS.fullmatch(said):
            return {"do": "news", "kind": ""}
        if WHAT.fullmatch(said):
            return {"do": "what", "kind": ""}
        for do, pattern in (("off", OFF), ("on", ON)):
            if (m := pattern.fullmatch(said)) and (kind := about(m["what"])) and (do == "off" or kind in kept.get("off", [])):
                return {"do": do, "kind": kind}
        return None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do, kind, off = want["do"], want["kind"], kept.get("off", [])
        if do in ("off", "on") and kind not in KINDS:
            return "What should I stop telling you about?" if do == "off" else "What should I tell you about?", ""
        if do == "off":
            kept.set(off=sorted({*off, kind}), waiting=[i for i in kept.get("waiting", []) if i["kind"] != kind])
            return f"Very well, nothing about {KINDS[kind]} by myself any more. You can still ask.", ""
        if do == "on":
            kept.set(off=[k for k in off if k != kind])
            return f"I'll tell you about {KINDS[kind]} again.", ""
        if do == "what":
            on = [name for k, name in KINDS.items() if k not in off]
            return f"I speak up about {', '.join(on[:-1])} and {on[-1]}." + (f" Not about {' and '.join(KINDS[k] for k in off)}, as you wished." if off else ""), ""
        return self._news(), ""

    def _news(self) -> str:
        waiting = [i for i in kept.get("waiting", []) if i["until"] > time.time()]
        if waiting:
            text = words(waiting)
            self.hide = any(i["private"] for i in waiting)
            _done(waiting)
            return text
        fresh = [i for i in kept.get("told", []) if i["at"] > time.time() - 12 * 3600 and i["kind"] not in ("welcome", "breaks")][-3:]
        if not fresh:
            return _dry("Nothing new. All is quiet.", "Nothing new. I have been guarding the silence.")
        self.hide = any(i["private"] for i in fresh)
        return "Nothing since I last spoke up. That was: " + " ".join(i["text"] for i in fresh)
