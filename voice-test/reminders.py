"""Reminders, alarms and timers.

OpenClaw's scheduler keeps them, also across restarts, and the user sees them in Obsidian (reminder_page.py).
A model only reads what the user asked for.
The dates, the saving and the wording are done here, so what ARCON says is what was saved.
"""

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import date, datetime, timedelta

from loguru import logger
from pipecat.services.openclaw.client import OpenClawError, OpenClawGatewayClient

import clock
import elsewhere
import reminder_words
import runner
import skills
from calc import digits
from lookup import CLOUD, ask_cloud, ask_local
from reminder_page import WHEN, Page, plain
from verdict import AGAIN

MARK = "ARCON reminder"  # tells the user's reminders from OpenClaw's own jobs
LATE = 300  # seconds after which a reminder counts as missed

READ = """\
You turn what a user says to a voice assistant into one command about reminders, alarms and timers. Reply with one line of JSON only, and leave out every field that is empty, for example:
{"action": "set", "what": "to call your mum", "date": "2026-03-02", "time": "17:00"}
{"action": "cancel", "which": [2]}

action: "set" for a new one, "move" to change the time of one they have, "cancel" to remove, "list" when they ask what they have or how long a timer has left, "none" for anything else.
"none" is right when they only mention a plan ("my meeting is at five"), ask whether you can set reminders at all, or ask about one you already spoke ("what did you just remind me about?").
what: finishes the sentence "This is your reminder ...", spoken to the user: "to call your mum", "about the dentist". Only for "set a timer" it is "timer", and for an alarm "to wake up". If they only say "that" or "again", name the thing from the earlier messages. Leave it out if they did not say it.
seconds: for "in ten minutes" or "a two hour timer", that length in seconds.
date: YYYY-MM-DD, from the calendar below, only if they name a day. "Tonight" is today. "Friday", "this Friday" and "next Friday" are all the next Friday in the calendar.
time: the clock time as HH:MM. "Half past six" is 06:30, "quarter to nine" is 08:45, noon is 12:00, midnight is 00:00. Do not guess between morning and evening: "at five" is 05:00. Only if they name a time.
repeat: only if it repeats: "daily", "weekdays", "weekly", "monthly", "yearly", or "interval" for "every two hours", with that length in seconds. For weekly, date is the next such day.
which: for move and cancel, the numbers of the reminders they mean, from the list below.

The newest message counts. Use the earlier ones only for what it leaves out, for example the answer to "When should I remind you?". Never guess a day or a time that nobody said."""


REPEATS = ("daily", "weekdays", "weekly", "monthly", "yearly", "interval")
# The same shape for the local model, which otherwise makes up its own.
SHAPE = {
    "type": "object",
    "properties": {
        "action": {"enum": ["set", "move", "cancel", "list", "none"]},
        "what": {"type": "string"},
        "seconds": {"type": "integer"},
        "date": {"type": "string"},
        "time": {"type": "string"},
        "repeat": {"enum": ["", *REPEATS]},
        "which": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["action"],
}


NAMES_TIME = re.compile(
    r"\b[ap]\.?m\b|\d:\d\d|o'clock|\bat (\d|one|two|three|four|five|six|seven|eight|nine|ten"
    r"|eleven|twelve|half|quarter|noon|midnight)",
    re.IGNORECASE,
)


CHANGES = re.compile(
    r"\b(move|cancel|delete|remove|change|clear|stop|postpone|push|reschedule|forget|make it|instead|one|all)\b",
    re.IGNORECASE,
)


def calendar(now: datetime) -> str:
    """Models are bad at counting days, so they get them written out."""
    days = [now.date() + timedelta(n) for n in range(15)]
    names = {0: " (today)", 1: " (tomorrow)"}
    return "\n".join(f"{d:%A %Y-%m-%d}{names.get(n, '')}" for n, d in enumerate(days))


def clock_words(t: datetime) -> str:
    return f"{t:%I:%M %p}".lstrip("0").replace(":00 ", " ")


def day_words(day: date, now: datetime) -> str:
    away = (day - now.date()).days
    if away in (-1, 0, 1):
        return ("yesterday", "today", "tomorrow")[away + 1]
    text = f"on {day:%A}"
    return text if 1 < away < 7 else f"{text}, {day.day} {day:%B}" + (f" {day.year}" if away > 330 else "")


def length_words(seconds: int) -> str:
    parts = []
    for size, name in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        n, seconds = divmod(seconds, size)
        if n:
            parts.append(f"{n} {name}{'s' if n > 1 else ''}")
    return " and ".join(parts)


# When they name a part of the day but no time.
PARTS = {"morning": "09:00", "afternoon": "15:00", "evening": "18:00", "tonight": "20:00", "night": "20:00"}


def usual_time(words: str) -> str:
    return next((time for part, time in PARTS.items() if re.search(rf"\b{part}\b", words, re.IGNORECASE)), "")


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def named_day(words: str, now: datetime) -> date | None:
    """The next "Thursday", also for "next Thursday", which the models count wrong."""
    named = {d for d in WEEKDAYS if re.search(rf"\b{d}\b", words, re.IGNORECASE)}
    if len(named) != 1 or re.search(r"\bweeks?\b|after next|\d(st|nd|rd|th)\b|\bof\b", words, re.IGNORECASE):
        return None
    away = (WEEKDAYS.index(named.pop()) - now.weekday()) % 7
    return now.date() + timedelta(away or 7)


def to_user(what: str) -> str:
    """"to call my mum" -> "to call your mum", so that ARCON can say it."""
    swap = {"my": "your", "me": "you", "i": "you", "i'm": "you're", "myself": "yourself", "mine": "yours"}
    what = re.sub(r"^(To|About|That)\b", lambda m: m[0].lower(), what.strip())
    what = re.sub(r"^(?:to )?remind (?:me|you) (?=(?:to|about|that)\b)", "", what.strip(), flags=re.IGNORECASE)
    what = re.sub(r"\b(my|me|i'm|i|myself|mine)\b", lambda m: swap[m[0].lower()], what.strip(" ."), flags=re.IGNORECASE)
    return what if not what or re.match(r"(to|about|that)\b|timer$", what) else f"about {what}"


def half_of_day(text: str) -> str:
    """"am" or "pm" if the user said which, else ""."""
    am = re.search(r"\b(a\.?m\b|morning)", text, re.IGNORECASE)
    pm = re.search(r"\b(p\.?m\b|afternoon|evening|tonight|night|noon)", text, re.IGNORECASE)
    return "am" if am and not pm else "pm" if pm and not am else ""


TONIGHT_AT = re.compile(r"\b(?:tonight|this evening) (?:at|by|around) |\b(?:at|by|around) [\w: ]{1,14} (?:tonight|this evening)\b", re.I)
NO_NAME = set("the that this one ones for you your and not but remind reminder timer alarm about cancel delete remove change move make stop drop forget first second third last next other tomorrow today tonight morning evening afternoon minute hour day week time all both every please can could now from until with".split())
SAID_HALF = re.compile(r"\b(?:[ap]\.?m\b|morning|noon|afternoon|evening|night|tonight|midnight|dinner|supper|tomorrow|today)|\b(?:1[3-9]|2[0-4])(?:[:.]\d\d)?\b", re.I)


def plan(f: dict, now: datetime, words: str = "") -> tuple[dict, str]:
    """(OpenClaw schedule, how to say it) for these fields and the user's own words.

    Raises ValueError with what to ask the user.
    """
    seconds, repeat = f["seconds"], f["repeat"]
    if repeat == "interval" and seconds >= 60:
        every = length_words(seconds)
        return {"kind": "every", "everyMs": seconds * 1000}, f"every {re.sub('^1 ', '', every)}"
    if repeat == "interval":
        raise ValueError("How often should I remind you?")
    if seconds > 0:
        return at(now + timedelta(seconds=seconds)), f"in {length_words(seconds)}"
    if not f["time"] and not f["date"] and repeat == "no":
        raise ValueError("When should I remind you?")

    if not f["time"] and NAMES_TIME.search(words):
        raise ValueError("no time")  # they said one, but it was not understood

    day = named_day(words, now) or (date.fromisoformat(f["date"]) if f["date"] else None)
    clock = f["time"] or usual_time(words)
    if not clock and day == now.date() and repeat == "no":
        raise ValueError("At what time?")
    hour, minute = map(int, (clock or "09:00").split(":")[:2])
    options = [hour % 24]
    unsaid = bool(f["time"]) and 1 <= hour <= 12
    early = re.search(r"\bwake\b|\balarm\b", words, re.IGNORECASE)
    if hour > 12 and repeat == "no" and day in (None, now.date(), now.date() + timedelta(1)) and not named_day(words, now) and not SAID_HALF.search(words):
        # "At nine", said at half past ten in the evening: the model made 21:00 of it, which is over. The next nine o'clock is in the morning.
        if datetime.combine(now.date(), datetime.min.time()).replace(hour=hour % 24, minute=minute) <= now:
            day, options, unsaid = None, [hour - 12, hour], True
    if unsaid:
        options = [hour % 12, hour % 12 + 12]
        if half := half_of_day(words):
            options, unsaid = [options[half == "pm"]], False
            if hour == 12 and re.search(r"\bnight\b|\btonight\b", words, re.IGNORECASE):
                options = [0]

    def when(on: date, h: int) -> datetime:
        return datetime.combine(on, datetime.min.time()).replace(hour=h, minute=minute)

    if day is None or day == now.date():
        # "At five" is the next five o'clock to come.
        coming = [t for h in options if (t := when(now.date(), h)) > now]
        if coming:
            moment = coming[0]
        elif day and repeat == "no" and not unsaid:
            raise ValueError("That time has already passed. When should I remind you?")
        else:
            # "At five", said in the evening, is not five in the morning, unless it is to wake them.
            moment = when(now.date() + timedelta(1), options[0] if early else next((h for h in options if h >= 7), options[-1]))
    elif day < now.date():
        raise ValueError("That day has already passed. When should I remind you?")
    else:
        # On another day nobody means three in the night, unless they say so.
        moment = when(day, options[0] if early and unsaid else next((h for h in options if h >= 7), options[-1]))

    said = f"at {clock_words(moment)}"
    if repeat == "no":
        return at(moment), f"{day_words(moment.date(), now)} {said}"
    rule, words = {
        "daily": ("* * *", "every day"),
        "weekdays": ("* * 1-5", "every weekday"),
        "weekly": (f"* * {moment.isoweekday() % 7}", f"every {moment:%A}"),
        "monthly": (f"{moment.day} * *", f"every month on day {moment.day}"),
        "yearly": (f"{moment.day} {moment.month} *", f"every year on {moment.day} {moment:%B}"),
    }[repeat]
    expr = f"{moment.minute} {moment.hour} {rule}"
    return {"kind": "cron", "expr": expr, "staggerMs": 0}, f"{words} {said}"


def at_fields(words: str, now: datetime) -> datetime:
    """The moment for plain words like "at 5 pm" or "tomorrow at 9"."""
    words = re.sub(r"\bnoon\b", "12 pm", re.sub(r"\bmidnight\b", "12 am", words, flags=re.I), flags=re.I)
    clock = re.search(r"(\d{1,2})(?:[:.](\d\d))?", words)
    if not clock or int(clock[1]) > 23 or int(clock[2] or 0) > 59:
        raise ValueError("At what time?")
    day = now.date() + timedelta(1) if re.search(r"\btomorrow\b", words, re.I) else now.date() if re.search(r"\b(today|tonight)\b", words, re.I) else None
    f = {"seconds": 0, "repeat": "no", "date": day.isoformat() if day else "", "time": f"{int(clock[1]):02d}:{clock[2] or '00'}"}
    return datetime.fromisoformat(plan(f, now, words)[0]["at"]).replace(tzinfo=None)


def joined(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def at(moment: datetime) -> dict:
    return {"kind": "at", "at": moment.astimezone().isoformat(timespec="seconds")}


async def read(turns: list[tuple[str, str]], have: list[str], now: datetime) -> dict:
    """What the user wants, as the fields described in READ."""
    before = "\n".join(f"{role.capitalize()}: {text}" for role, text in turns[-7:-1])

    def messages(have: list[str]) -> list[dict]:
        task = (
            f"Now: {now:%A %d %B %Y, %H:%M}\nCalendar:\n{calendar(now)}\n\nTheir reminders:\n"
            + ("\n".join(f"{n}. {text}" for n, text in enumerate(have, 1)) or "none")
            + (f"\n\nEarlier:\n{before}" if before else "")
            + f"\n\nNewest message:\nUser: {turns[-1][1]}"
        )
        return [{"role": "system", "content": READ}, {"role": "user", "content": task}]

    if CLOUD:
        try:
            return fields(await ask_cloud(messages(have), 3.5, 200))
        except Exception as e:
            logger.warning(f"The cloud could not read the reminder, trying locally: {e!r}")
    # It mixes the reminders they have into a new one, so it only sees them for a change.
    shown = have if CHANGES.search(turns[-1][1]) else []
    return fields(await ask_local(messages(shown), 20, 200, SHAPE, only_talk=True))


def fields(text: str) -> dict:
    """The model's answer with everything in the expected form, whatever it wrote."""
    raw = json.loads(text[text.index("{") : text.index("}") + 1])
    seconds = re.fullmatch(r"\d+", str(raw.get("seconds", "")))
    return {
        "action": raw.get("action"),
        "what": str(raw.get("what") or "").strip(),
        "seconds": int(seconds[0]) if seconds else 0,
        "date": str(raw.get("date") or ""),
        "time": str(raw.get("time") or ""),
        "repeat": raw["repeat"] if raw.get("repeat") in REPEATS else "no",
        "which": [int(n) for n in re.findall(r"\d+", str(raw.get("which") or ""))],
    }




class StillThere(Exception):
    """A reminder that was deleted and is there all the same."""


class NotKept(Exception):
    """A reminder that was saved and is not there."""


class Reminders(OpenClawGatewayClient):
    """The user's reminders in OpenClaw's scheduler.

    A connection of its own, because changing the schedule needs more rights than chatting does.
    """

    def __init__(self, say: Callable[[str], Awaitable[bool]]):
        super().__init__(
            url=os.environ["ARCON_GATEWAY_URL"],
            token=os.environ["ARCON_GATEWAY_TOKEN"],
            session_key="agent:main:reminders",
            scopes=["operator.admin"],
        )
        self._say = say  # speaks a due reminder; False if it could not
        self._fired = asyncio.Event()
        self._said_run: dict[str, int] = {}  # repeating reminder: the last run spoken
        self._said: set[str] = set()  # the others that were spoken, in case one cannot be removed
        self._started = time.time() * 1000
        self._talked: tuple[list[str], float] = ([], 0.0)  # which reminders the talk was about, and when
        self.page = Page(self)
        self.here: Callable[[], bool] = lambda: True  # whether this ARCON speaks them, or the one on the server
        self.settled = asyncio.Event()  # on the server: the PC has said what it spoke while the server was away
        self.elsewhere: set[str] = set()  # repeating reminders that the PC spoke meanwhile
        self._opening = asyncio.Lock()
        self._rang: tuple[str, float] = ("", 0.0)  # what was spoken last, and when: that is what "snooze" means
        self._ask: dict | None = None  # our question, what it was about, and the reminders it named

    async def connect(self):
        async with self._opening:  # the watch and the page would otherwise both open it at the start
            await super().connect()

    def takes(self, text: str) -> bool:
        """Whether this answers a question of ours. If not, they have moved on and the question is over."""
        ask = getattr(self, "_ask", None)
        if ask and time.monotonic() - ask["at"] < 120 and reminder_words.answers(ask["question"], text, ask["names"]):
            return True
        self._ask = None
        return False

    def _dispatch(self, frame):
        if frame.get("event") == "cron" and frame["payload"].get("action") == "finished":
            self._fired.set()
        super()._dispatch(frame)

    async def _jobs(self) -> list[dict]:
        await self.connect()
        found = await self._request("cron.list", {"includeDisabled": True, "limit": 200})
        return [j for j in found["jobs"] if j.get("description") == MARK]

    async def waiting(self) -> list[dict]:
        """Reminders still to come, the next one first."""
        jobs = [j for j in await self._jobs() if j["enabled"] and j["state"].get("nextRunAtMs")]
        return sorted(jobs, key=lambda j: j["state"]["nextRunAtMs"])

    async def _add(self, what: str, schedule: dict, words: str):
        # The same one again, for example when the user said it in two parts, replaces the first.
        for job in await self.waiting():
            if job["name"] == what and time.time() - job["createdAtMs"] / 1000 < 10:
                await self._remove(job)
        new = await self.put(what, words[:SHOWN] if schedule["kind"] != "at" else "once", schedule)
        if not any(j["id"] == new for j in await self._jobs()):
            raise NotKept(what)
        self._talked = [new], time.monotonic()
        if not what.endswith("timer"):  # asked for again a day later: they want to hear it once
            waiting = await self.waiting()
            due = next((j["state"]["nextRunAtMs"] for j in waiting if j["id"] == new), None)
            for job in waiting:
                if job["id"] != new and job["name"] == what and job["state"]["nextRunAtMs"] == due and job["schedule"]["kind"] == schedule["kind"]:
                    await self._remove(job)
        logger.info(f"Reminder saved: {what} | {words}")
        self.page.changed()

    async def put(self, what: str, shown: str, schedule: dict) -> str:
        """Give a reminder to the scheduler; returns its id."""
        job = await self._request(
            "cron.add",
            {
                "name": what[:200],
                "displayName": shown,
                "description": MARK,
                "enabled": True,
                "deleteAfterRun": False,  # it goes once it has been spoken
                "schedule": schedule,
                "sessionTarget": "isolated",
                "wakeMode": "now",
                # Nothing to run: no model, no tools. Only the moment matters.
                "payload": {"kind": "script", "script": "return {}", "toolsAllow": []},
                "delivery": {"mode": "none"},
            },
        )
        return (job.get("job") or job)["id"]

    def _keep(self, job: dict, f: dict, words: str) -> str:
        """Fill in what "move it to 7" leaves out from the reminder itself. Returns the words to go by."""
        if f["seconds"] or job["schedule"]["kind"] == "every":
            return words
        old = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000)
        f["date"] = f["date"] or old.date().isoformat()
        if job["schedule"]["kind"] == "cron" and f["repeat"] == "no":
            _, _, day, month, weekday = job["schedule"]["expr"].split()
            f["repeat"] = (
                "yearly" if month != "*" else "monthly" if day != "*"
                else {"*": "daily", "1-5": "weekdays"}.get(weekday, "weekly")
            )
        if f["time"] and not half_of_day(words) and 1 <= int(f["time"][:2]) <= 12:
            # "Move it to eight" stays in the same half of the day, or the closest one.
            was, hour = old.hour + old.minute / 60, int(f["time"][:2]) % 12
            return f"{words} {'pm' if abs(hour + 12 - was) < abs(hour - was) else 'am'}"
        if f["time"] or usual_time(words):
            return words
        f["time"] = f"{old:%I:%M}"
        return f"{old:%p}"

    async def _remove(self, job: dict):
        await self.connect()
        try:
            await self._request("cron.remove", {"id": job["id"]})
        except OpenClawError as e:
            if "not found" not in str(e):  # it may just have been spoken and removed
                raise
        if any(j["id"] == job["id"] for j in await self._jobs()):  # asking is not enough: a deleted one that still rings is worse than a "no"
            await self._request("cron.remove", {"id": job["id"]})
            if any(j["id"] == job["id"] for j in await self._jobs()):
                raise StillThere(job["name"])
        self.page.changed()

    async def cancel(self, job: dict):
        """For the page in Obsidian."""
        await self._remove(job)

    async def from_page(self, text: str, job: dict | None) -> bool:
        """Save a line the user wrote on the page, instead of `job` if there is one. False if it has no usable time."""
        now, line = datetime.now(), WHEN.match(text)
        if line and job and line["what"] == plain(job["name"]):
            what = job["name"]  # only its time was changed
        else:
            f = await read([("user", f"Remind me: {line['what'] if line else text}")], [], now)
            what = to_user(f["what"] or (line["what"] if line else ""))
        try:
            if line:
                moment = datetime.fromisoformat(f"{line['day']} {line['time'].zfill(5)}")
                if moment <= now:
                    return False
                schedule, words = at(moment), f"{day_words(moment.date(), now)} at {clock_words(moment)}"
            elif f["action"] in ("set", "none", "move") and (f["time"] or f["date"] or f["seconds"] or f["repeat"] != "no" or usual_time(text)):
                schedule, words = plan(f, now, text)
            else:
                return False
        except ValueError:
            return False
        if not what:
            return False
        await self._add(what, schedule, words)
        if job:
            await self._remove(job)
        return True

    async def handle(self, turns: list[tuple[str, str]]) -> str:
        """Do what the user asked and return what to say. Empty if it was not about reminders."""
        ask, said = getattr(self, "_ask", None), turns[-1][1]
        self._ask = None
        if ask and not reminder_words.answers(ask["question"], said, ask["names"]):
            ask = None
        if ask and AGAIN.fullmatch(said):
            self._ask = ask | {"at": time.monotonic()}
            return ask["question"]
        if ask and reminder_words.LEAVE.fullmatch(said):
            return "Okay, I'll leave it."
        if ask and (whole := reminder_words.complete(ask["question"], ask["request"], said)):
            turns, ask = [("user", whole)], None
        elif ask:
            turns = [("user", ask["request"]), ("assistant", ask["question"]), ("user", said)]
        parts = reminder_words.apart(turns[-1][1])
        if len(parts) == 1:
            reply = await self._one(turns, ask)
            if reply.endswith("?"):
                found = getattr(self, "_named", None) or []
                request = f"{ask['request'].rstrip(' .!?')}, {said}" if ask else turns[-1][1]
                self._ask = {"question": reply, "request": request, "at": time.monotonic(), "names": [j["name"] for j in found], "jobs": [j["id"] for j in found]}
            return reply
        said = []
        for part in parts:
            if said and re.search(r"\d AM", said[0]) and re.search(r"\balarm|\bwake\b", part, re.I) and not half_of_day(part):
                part += " in the morning"  # "for 7, 7:30 and 8"
            said.append(await self._one([*turns[:-1], ("user", part)]))
        if len(set(said)) == 1:
            return said[0]
        return " ".join([said[0], *(re.sub(r"^Okay\. I'll remind you (.+)", r"And \1", s) for s in said[1:])])

    async def _one(self, turns: list[tuple[str, str]], ask: dict | None = None) -> str:
        """One reminder. `ask` is our question, if this answers it."""
        now, said, self._named = datetime.now(), turns[-1][1], []
        if reminder_words.VAGUE.fullmatch(said) and not ask:
            return "What should I remind you about, and when?"
        if asks := reminder_words.problem(said, now.date()):
            return asks
        jobs = await self.waiting()
        have = [f"{job['name']}, {self._when(job, now)}" for job in jobs]
        early = reminder_words.before(said)
        if early:
            turns = [*turns[:-1], ("user", early[0])]
        f = await read(turns, have, now)
        logger.info(f"Reminder request: {f}")
        action, what = f["action"], to_user(f["what"])
        chosen = [jobs[n - 1] for n in f["which"] if 0 < n <= len(jobs)]
        # "The dentist", after "Which one?", still means what they asked before.
        before = ask["request"] if ask else turns[-3][1] if len(turns) > 2 and turns[-2][1].rstrip().endswith("?") else ""
        if ask and ask["jobs"]:  # "Which one?" and "To what time?" were about these, and to do the same with them
            action = "cancel" if reminder_words.CANCELS.search(before) else "move"
        if action == "cancel" and not reminder_words.CANCELS.search(f"{before} {said}") or action == "list" and re.search(r"\bremind me (to|about|that)\b", said, re.I) and not reminder_words.ASKS.search(said):
            action = "set"  # the model slipped: nothing goes away that they did not want gone
        if action in ("cancel", "move"):
            names = [job["name"] for job in jobs]
            times = [(t.hour, t.minute) for t in (datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000) for job in jobs)]
            newest, when = getattr(self, "_latest", ("", 0))
            latest = next((n for n, name in enumerate(names) if name == newest), None) if time.monotonic() - when < 300 else None
            asked = re.split(r"\b(?:to|by|until|till)\b (?=.*(?:\d|noon|night|day|morning))", digits(said), flags=re.I)[0] if action == "move" else said
            right = reminder_words.meant(asked, names, [n - 1 for n in f["which"] if 0 < n <= len(jobs)], times, latest)
            if ask and ask["jobs"]:
                named = [n for n, job in enumerate(jobs) if job["id"] in ask["jobs"]]
                fit = [n for n in named if reminder_words.fits(said, names[n])]
                place = next((i for i, w in enumerate(("first", "second", "third")) if re.search(rf"\b{w}\b", said, re.I)), None)
                last = re.search(r"\blast\b", said, re.I)
                right = named if len(named) == 1 or reminder_words.ALL.search(said) else fit if len(fit) == 1 else named[-1:] if last else named[place : place + 1] if place is not None else None
            if right is None and jobs:
                could = [n for n, job in enumerate(jobs) if job["id"] in ask["jobs"]] if ask and ask["jobs"] else reminder_words.among(before or said, names)
                if not could:
                    return "No timer is running."
                self._named = [jobs[n] for n in could[:4]]
                about = joined([re.sub(r"^(to|about|that) ", "", names[n]) for n in could[:4]])
                return f"Which one: {about}?" if len(could) > 1 else f"You only have one: {plain(names[could[0]])}. Do you mean that?"
            chosen = [jobs[n] for n in right or []]
        everything = " ".join(text for role, text in turns if role == "user")
        if f["time"] and not re.search(r"\d|\b(?:noon|midnight)\b", digits(everything)):
            f["time"] = ""  # nobody named one
        self._by_words(f, said, now, action)
        if reminder_words.words_of(what) - {"timer", "wake", "up"} and not reminder_words.fits(everything, what):
            what = ""  # the model made it up
            if ask and ask["question"].startswith("What should"):
                what = to_user(re.sub(r"^\W*(?:remind me )?", "", said))
        if action == "list":
            if re.search(r"\btimers?\b", said, re.I) and not re.search(r"\breminders?|alarms?\b", said, re.I):
                have = [h for h, job in zip(have, jobs) if job["name"].endswith("timer")]
                return " ".join(sentence(h) for h in have) or "No timer is running."
            if not have:
                return "You have no reminders."
            count = "one reminder" if len(have) == 1 else f"{len(have)} reminders"
            more = f" And {len(have) - 5} more." if len(have) > 5 else ""
            return f"You have {count}. " + " ".join(f"{sentence(h)}" for h in have[:5]) + more
        if action in ("cancel", "move") and not chosen:
            return "I can't find that reminder." if have else "You have no reminders."
        if action == "cancel":
            for job in chosen:
                await self._remove(job)
            if len(chosen) == 1:
                name = chosen[0]["name"]
                return f"Cancelled your {'' if name.endswith('timer') else 'reminder '}{name}."
            return f"Cancelled {len(chosen)} reminders."
        if action not in ("set", "move"):
            return ""
        if action == "move":
            what = chosen[0]["name"]
            if by := reminder_words.shift(said) or reminder_words.shift(before):
                if chosen[0]["schedule"]["kind"] != "at":
                    self._named = chosen[:1]
                    return "To what time?"
                moment = datetime.fromtimestamp(chosen[0]["state"]["nextRunAtMs"] / 1000) + timedelta(seconds=by)
                if moment <= now:
                    self._named = chosen[:1]
                    return "That would be in the past. To what time?"
                words = f"{day_words(moment.date(), now)} at {clock_words(moment)}"
                await self._add(what, at(moment), words)
                await self._remove(chosen[0])
                return f"Okay. I'll remind you {what} {words}."
            if not (f["time"] or f["date"] or f["seconds"] or usual_time(said)):
                self._named = chosen[:1]
                return "To what time?"
            said = self._keep(chosen[0], f, said)
        if not what or re.fullmatch(r"(?:to |about )?(?:remind(?: you)?|you|it|that|something)", what):
            return "What should I remind you about?"
        try:
            whole = turns[-1][1] if early else said
            if before and action == "set" and not half_of_day(said):
                whole = f"{said} {before}"  # "Wake me in the morning." "At what time?" "Half past six."
            schedule, words = self._fortnight(f, now, whole) or plan(f, now, whole)
            if early:
                if schedule["kind"] != "at":
                    raise ValueError("At what time should I remind you?")
                moment = datetime.fromisoformat(schedule["at"]).replace(tzinfo=None) - timedelta(seconds=early[1])
                if moment <= now:
                    raise ValueError("That time has already passed. When should I remind you?")
                schedule, words = at(moment), f"{day_words(moment.date(), now)} at {clock_words(moment)}"
        except ValueError as e:
            asks = str(e)
            return asks if asks.endswith("?") else "I didn't catch the time. When should I remind you?"
        if what == "timer" and schedule["kind"] == "at" and f["seconds"]:
            kind = re.search(r"\b(?!(?:an?|the|my|new|another|set|start|second|minute|hour|one|this|that|\d+)\b)([a-z]+) timer\b", said, re.I)
            kind = f"{kind[1].lower()} " if kind else ""  # "a pasta timer"
            await self._add(f"{re.sub(r's\b', '', length_words(f['seconds']))} {kind}timer", schedule, words)
            self._latest = f"{re.sub(r's\b', '', length_words(f['seconds']))} {kind}timer", time.monotonic()
            return f"{kind}timer set for {length_words(f['seconds'])}.".capitalize()
        await self._add(what, schedule, words)
        self._latest = what, time.monotonic()
        for job in chosen[:1] if action == "move" else ():
            await self._remove(job)
        return f"Okay. I'll remind you {what} {words}."

    # -- what hands.py read -------------------------------------------------------------------------

    async def listed(self) -> tuple[list[dict], list[str]]:
        """The reminders to come and how each is told to the model, in the same order."""
        now, jobs = datetime.now(), await self.waiting()
        return jobs, [f"{job['name']}, {self._when(job, now)}" + (f" ({datetime.fromtimestamp(job['state']['nextRunAtMs'] / 1000):%Y-%m-%d %H:%M})" if not job["name"].endswith("timer") else "") for job in jobs]

    def _meant(self, chosen: list[dict], jobs: list[dict], want: dict) -> list[dict]:
        """The reminders the talk was about, if "that one" was taken for another: the planner counts in its own list, they in what they heard."""
        ids, at_ = self._talked
        heard = want.get("heard", "")
        names = " ".join(j["name"].lower() for j in chosen)
        said = {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", heard.lower())} - NO_NAME
        named = [j for j in jobs if said & {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", j["name"].lower())}]
        if chosen and len(named) == 1 and named[0] not in chosen and want.get("do") in ("remove", "change") and not want.get("newest"):
            logger.info("The planner took another reminder than the one they named")
            return named  # "cancel the mom one" is not the electricity bill
        if not chosen or time.monotonic() - at_ > 180 or any(j["id"] in ids for j in chosen):
            return chosen
        if not re.search(r"\b(it|that|this|those|them|one|ones)\b", heard, re.I) or re.search(r"\b(all|every\w*|other)\b", heard, re.I):
            return chosen
        if {w for w in re.findall(r"[a-z]{3,}", heard.lower())} & ({w for w in re.findall(r"[a-z]{3,}", names)} - {"the", "that", "this", "for", "you", "timer", "about"}):
            return chosen  # they named it
        near = [j for i in ids for j in jobs if j["id"] == i]
        numbers = [n for n in want.get("which", []) if isinstance(n, int) and 0 < n <= len(near)]
        if len(near) == 1:
            return near
        if near and re.search(r"\blast\b", heard, re.I):
            return near[-1:]
        if near and numbers and re.search(r"\b(first|second|third|1st|2nd|3rd)\b", heard, re.I):
            return [near[numbers[0] - 1]]
        if near:
            raise ValueError(f"Which one do you mean: {'; or '.join(self._line(j, datetime.now())[:-1] for j in near[:4])}?")
        return chosen

    async def act(self, want: dict, jobs: list[dict]) -> runner.Result | str:
        """Do one step about reminders, alarms and timers. jobs: the list that the numbers in it are about. What it says was looked at."""
        try:
            return await self._act(want, jobs)
        except StillThere as e:
            return runner.Result(f"I couldn't delete {'the' if str(e).endswith('timer') else 'the reminder'} {e}. It is still there.", how=runner.How.NOT_DONE)
        except NotKept:
            return runner.Result("I couldn't save that. The scheduler didn't keep it.", how=runner.How.NOT_DONE)

    async def _act(self, want: dict, jobs: list[dict]) -> str:
        self._ask = None
        now, do = datetime.now(), want["do"]
        chosen = [jobs[n - 1] for n in dict.fromkeys(want.get("which", [])) if isinstance(n, int) and 0 < n <= len(jobs)]
        if do in ("list", "remove", "change") and not chosen and (want.get("kind") == "alarm" or clock.ABOUT.search(want.get("heard", ""))):
            if (clock.kept(now) or not jobs) and not any(clock.ABOUT.search(j["name"]) for j in jobs):  # one from before alarms went to the phone is still ours
                if do == "list":
                    return clock.told(now)
                return await clock.show("Your alarms are in your phone's Clock app, and only you can change or delete them there.")
        if do == "list":
            return self._tell(want, chosen, jobs, now)
        if do == "remove" and want.get("newest") and jobs:  # "undo the last thing", which was a reminder
            chosen = sorted(jobs, key=lambda j: j["createdAtMs"])[-int(want["newest"]) :]  # True is 1; "remind me at nine to ... and at ten to ..." made 2
        elif do in ("remove", "change"):
            chosen = self._meant(chosen, jobs, want)
        if do == "snooze":
            return await self._snooze(want, chosen, now)
        if do in ("pause", "resume") or do == "change" and chosen and all(paused(j) for j in chosen):
            return await self._hold(do, want, chosen, jobs, now)
        if do == "remove":
            if not chosen:
                return "I can't find that one." if jobs else "You have no reminders."
            for job in chosen:
                skills.before(f"there was {job['name']!r}, {self._when(job, now)} ({self._exact(job)})")
                await self._remove(job)
            names = [re.sub(r"^(to|about|that) ", "", job["name"]) for job in chosen]
            if len(chosen) > 1:
                return f"Cancelled: {', '.join(names[:-1])} and {names[-1]}." if len(names) < 5 else f"Cancelled {len(names)} {'timers' if all(n.endswith('timer') for n in names) else 'reminders'}."
            return f"Cancelled your {'' if names[0].endswith('timer') else 'reminder '}{chosen[0]['name']}."
        if do == "change":
            if not chosen:
                return "I can't find that one." if jobs else "You have no reminders."
            said = []
            for job in chosen:
                skills.before(f"it was {job['name']!r}, {self._when(job, now)} ({self._exact(job)})")
                what, schedule, words = self._changed(job, want, now)
                self._talked = [await self.put(what, words[:SHOWN] if schedule["kind"] != "at" else "once", schedule)], time.monotonic()
                await self._remove(job)
                logger.info(f"Reminder changed: {what} | {words}")
                said.append(f"Your {what} now ends {words}." if what.endswith("timer") else f"Okay. I'll remind you {what} {aloud(words, now)}.")
            return " ".join(said)
        kind = want.get("kind", "reminder")
        what = to_user(as_wish(want.get("what", ""))) if kind != "timer" else ""
        if kind == "alarm" and re.fullmatch(r"(to |about )?((an? )?alarm|(wake|get)( you)? up\b.*|morning alarm|)", what):
            what = "to wake up"
        if kind == "reminder" and not what:
            raise ValueError("What should I remind you about?")
        if kind != "timer" and (question := clock.which_day(want.get("heard", ""), now)):
            raise ValueError(question)
        schedule, words = self._scheduled(want, now)
        if kind == "alarm":
            moment = datetime.fromisoformat(schedule["at"]).astimezone().replace(tzinfo=None) if schedule["kind"] == "at" else None
            if moment and moment - now >= timedelta(1):  # the Clock app knows a time of day, not a date
                raise ValueError("Your phone's Clock app can only take an alarm for the next 24 hours, or one that repeats. Shall I make it a reminder instead?")
            if moment:
                if moment.second:
                    moment = (moment + timedelta(minutes=1)).replace(second=0, microsecond=0)
                with suppress(clock.OldApp):
                    return await clock.put(moment, [], what, aloud(words, now))
            elif schedule["kind"] == "cron" and re.fullmatch(r"\d+ \d+ \* \* \S+", schedule["expr"]) and not want.get("until") and not want.get("skip"):
                minute, hour, _, _, week = schedule["expr"].split()
                days = list(DAYS) if week == "*" else [DAYS[(n - 1) % 7] for n in weekdays_in(week)]
                following = next_run(schedule["expr"], now)
                with suppress(clock.OldApp):
                    return await clock.put(following.replace(tzinfo=None), days, what, aloud(words, now))
            else:
                raise ValueError("Your phone's Clock app can't repeat an alarm like that. It can do every day, or certain days of the week.")
        if kind == "timer":
            minutes = float(want.get("minutes") or 0)
            length = re.sub(r"s\b", "", length_words(round(minutes * 60))) if minutes else ""
            name = re.sub(r"^(?:to|about|for|the|an?) |\W*\btimer$|^timer\W*", "", want.get("what", "").strip(" ."), flags=re.I).lower()
            what = " ".join(filter(None, (name or length, "timer")))
            await self._add(what, schedule, words)
            return (f"{name} timer set for {length_words(round(minutes * 60))}.".strip().capitalize() if minutes else f"Timer set, it ends {words}.") + clock.with_me("timer")
        await self._add(what, schedule, words)
        if kind == "alarm" and what == "to wake up":
            return f"Alarm set, {aloud(words, now)}."
        return f"Okay. I'll remind you {what} {aloud(words, now)}."

    async def _snooze(self, want: dict, chosen: list[dict], now: datetime) -> str:
        """What just rang comes once more."""
        what, rang = self._rang
        if not what or time.time() - rang > 3600:
            if chosen and want.get("minutes"):  # it has not rung yet: a little later then
                return await self.act({"do": "change", "which": want["which"], "later": want["minutes"]}, await self.waiting())
            return "Nothing has gone off just now that I could snooze."
        minutes = float(want.get("minutes") or 10)
        moment = now + timedelta(minutes=minutes)
        await self._add(what, at(moment), f"{day_words(moment.date(), now)} at {clock_words(moment)}")
        return f"Okay, again in {length_words(round(minutes * 60))}."

    async def _hold(self, do: str, want: dict, chosen: list[dict], jobs: list[dict], now: datetime) -> str:
        """Stop a timer for a while, or let it go on. It waits in the scheduler, so it is not lost when ARCON restarts."""
        timers = [j for j in jobs if j["name"].endswith("timer")]
        fitting = [j for j in timers if bool(paused(j)) == (do != "pause")]
        chosen = [j for j in chosen if j in fitting] or fitting
        if not chosen:
            if not timers:
                return "Only a timer can be paused, and none is running." if do == "pause" else "No timer is paused."
            return "It's paused already." if do == "pause" else "No timer is paused."
        if len(chosen) > 1 and not want.get("which") and not re.search(r"\b(all|both|every\w*|them|timers)\b", want.get("heard", ""), re.I):
            raise ValueError(f"Which one do you mean: {'; or '.join(self._line(j, now)[:-1] for j in chosen[:4])}?")
        said = []
        for job in chosen:
            left = paused(job) or max(1, round(job["state"]["nextRunAtMs"] / 1000 - now.timestamp()))
            skills.before(f"it was {job['name']!r}, {self._when(job, now)}")
            if do == "change":
                left = round(float(want["minutes"]) * 60) if want.get("minutes") else left + round(float(want.get("later") or 0) * 60)
                if left < 1:
                    raise ValueError("That would leave nothing of it. How long should it be?")
            shown = length_words(left if left < 120 else round(left / 60) * 60)
            schedule, words = (at(now + timedelta(seconds=left)), "once") if do == "resume" else (at(now + timedelta(days=1)), f"paused, {left} seconds left")
            self._talked = [await self.put(job["name"], words, schedule)], time.monotonic()
            await self._remove(job)
            logger.info(f"Timer {do}: {job['name']} | {left} s")
            said.append(f"{sentence(job['name'])[:-1]} {'paused' if do == 'pause' else 'goes on' if do == 'resume' else 'still paused'}, {shown} left.")
        return " ".join(said)

    def _exact(self, job: dict) -> str:
        """The moment or the rhythm, so that it can be set again."""
        if job["schedule"]["kind"] == "at":
            return f"{datetime.fromtimestamp(job['state']['nextRunAtMs'] / 1000):%Y-%m-%d %H:%M}"
        return job["displayName"]

    def _next_clock(self, want: dict, now: datetime) -> dict:
        """The step with the hour the user means, when the one the planner chose is over for today."""
        heard, clock = want.get("heard", ""), want.get("time", "")
        if want.get("repeat", "no") != "no" or not re.fullmatch(r"(1[3-9]|2[0-3]):[0-5]\d", clock) or want.get("date", "") not in ("", f"{now:%Y-%m-%d}", f"{now + timedelta(1):%Y-%m-%d}"):
            return want
        if f"{now:%H:%M}" < clock:
            return want
        if TONIGHT_AT.search(heard) and int(clock[:2]) >= 17:
            what = to_user(as_wish(want.get("what", "")))
            raise ValueError(f"It's already past {clock_words(datetime.combine(now, datetime.min.time()).replace(hour=int(clock[:2]), minute=int(clock[3:])))} tonight. When should I remind you {what}?".replace(" ?", "?"))
        if heard and not SAID_HALF.search(heard) and int(clock[:2]) - 12 >= 7:  # "at nine", at half past ten in the evening: nine in the morning comes first
            return want | {"time": f"{int(clock[:2]) - 12:02}{clock[2:]}", "date": f"{now + timedelta(1):%Y-%m-%d}"}
        return want

    def _scheduled(self, want: dict, now: datetime) -> tuple[dict, str]:
        """(the schedule, how to say it). Raises ValueError with what to ask the user."""
        want = self._next_clock(want, now)
        repeat, days = want.get("repeat", "no"), [d for d in DAYS if d in want.get("days", [])]
        minutes = float(want.get("minutes") or 0)
        if repeat == "every" and not (every := round(float(want.get("every_minutes") or minutes or 0))):
            raise ValueError("How often should I remind you?")
        moment = self._moment(want, now)
        until, skip = self._until(want.get("until", ""), now), self._skipped(want.get("skip", []))
        if repeat == "no" or not moment and repeat != "every":
            if minutes > 0 and not (want.get("date") or want.get("time")):
                return at(now + timedelta(minutes=minutes)), f"in {length_words(round(minutes * 60))}"
            if not moment:
                raise ValueError("When should I remind you?" if not want.get("date") else "At what time?")
            if moment <= now:
                if want.get("date") and moment.date() < now.date() or not want.get("time"):
                    raise ValueError("That time has already passed. When should I remind you?")
                moment += timedelta(1)
            return at(moment), f"{day_words(moment.date(), now)} at {clock_words(moment)}"
        if repeat == "every":
            first = moment or now + timedelta(minutes=minutes or every)
            first = first if first > now else now + timedelta(minutes=every)
            words = f"every {re.sub('^1 ', '', length_words(every * 60))}"
            if abs((first - now).total_seconds() / 60 - every) > 2:
                words += f" from {day_words(first.date(), now) + ' at ' if first.date() != now.date() else ''}{clock_words(first)}"
            if until and until <= first:
                raise ValueError("That would be over before it starts. Until when should I do it?")
            schedule = {"kind": "every", "everyMs": every * 60000, "anchorMs": int(first.timestamp() * 1000)}
            return schedule, words + self._limits(until, skip, now)
        said = f"at {clock_words(moment)}"
        if repeat == "weekly" and len(days) == 7 or repeat == "daily":
            rule, words = "* * *", "every day"
        elif repeat == "weekly":
            days = days or [DAYS[moment.weekday()]]
            numbers = ",".join(str((DAYS.index(d) + 1) % 7) for d in days)
            rule = f"* * {'1-5' if days == DAYS[:5] else numbers}"
            names = [WEEKDAYS[DAYS.index(d)].capitalize() for d in days]
            words = "every weekday" if days == DAYS[:5] else "every weekend" if days == DAYS[5:] else f"every {' and '.join(filter(None, (', '.join(names[:-1]), names[-1])))}"
        elif repeat == "monthly":
            rule, words = f"{moment.day} * *", f"every month on day {moment.day}"
        else:
            rule, words = f"{moment.day} {moment.month} *", f"every year on {moment.day} {moment:%B}"
        return {"kind": "cron", "expr": f"{moment.minute} {moment.hour} {rule}", "staggerMs": 0}, f"{words} {said}" + self._limits(until, skip, now)

    def _moment(self, want: dict, now: datetime) -> datetime | None:
        """The date and time in a step; None if it has none."""
        day, clock = want.get("date", ""), want.get("time", "")
        clock = clock if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", clock) else ""
        try:
            on = date.fromisoformat(day) if day else None
        except ValueError:
            on = None
        if not on and not clock:
            return None
        if on and not clock and on == now.date():
            return None  # today, but when?
        hour, minute = map(int, (clock or "09:00").split(":"))
        moment = datetime.combine(on or now.date(), datetime.min.time()).replace(hour=hour, minute=minute)
        return moment if on or moment > now else moment + timedelta(1)

    def _until(self, text: str, now: datetime) -> datetime | None:
        try:
            until = datetime.fromisoformat(text.strip()) if text else None
        except ValueError:
            return None
        if until and len(text.strip()) <= 10:
            until = until.replace(hour=23, minute=59)
        if until and until <= now and until.date() == now.date():
            until += timedelta(1)  # "till six in the evening", said at night; without an end it would never stop
        return until if until and until > now else None

    def _skipped(self, days: list[str]) -> list[date]:
        found = []
        for day in days:
            with suppress(ValueError, TypeError):
                found.append(date.fromisoformat(day))
        return sorted(set(found))[:6]

    def _limits(self, until: datetime | None, skip: list[date], now: datetime) -> str:
        """The end and the silent days, in words that limits() can read again: they travel with the reminder."""
        text = f", until {until.day} {until:%B} at {clock_words(until)}" if until else ""
        return text + (f", but not on {' and '.join(f'{d.day} {d:%B}' for d in skip)}" if skip else "")

    def _changed(self, job: dict, want: dict, now: datetime) -> tuple[str, dict, str]:
        """(what, schedule, words) of a reminder after a change. What the step leaves out stays as it was."""
        old = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000)
        what = to_user(want["what"]) if want.get("what") and not job["name"].endswith("timer") else job["name"]
        kind, timer = job["schedule"]["kind"], job["name"].endswith("timer")
        if later := float(want.get("later") or 0):
            if kind == "at":
                moment = old + timedelta(minutes=later)
                if moment <= now:
                    raise ValueError("That would be in the past. To what time?")
                left = round((moment - now).total_seconds())
                return what, at(moment), f"in {length_words(round(left / 60) * 60 or left)}" if timer else f"{day_words(moment.date(), now)} at {clock_words(moment)}"
            want = want | {"time": f"{old + timedelta(minutes=later):%H:%M}"}
        timing = {k: v for k, v in want.items() if k in ("minutes", "date", "time", "repeat", "days", "every_minutes", "until", "skip") and v}
        if timing.get("repeat") == "no" and kind != "at" and not timing.get("date"):
            timing.pop("repeat")  # they did not say that it should come only once
        if not timing:
            if what == job["name"]:
                raise ValueError("To what time?")
            return what, job["schedule"], job["displayName"] if job["displayName"] != "once" else f"{day_words(old.date(), now)} at {clock_words(old)}"
        if "minutes" not in timing:
            if kind == "at" or timing.get("repeat") == "no":
                timing.setdefault("date", old.date().isoformat())
                timing.setdefault("time", f"{old:%H:%M}")
            elif kind == "every" and "repeat" not in timing:
                timing |= {"repeat": "every", "every_minutes": timing.get("every_minutes") or job["schedule"]["everyMs"] / 60000}
            elif kind == "cron" and "repeat" not in timing:
                _, _, day, month, weekday = job["schedule"]["expr"].split()
                timing["repeat"] = "yearly" if month != "*" else "monthly" if day != "*" else "daily" if weekday == "*" else "weekly"
                if timing["repeat"] == "weekly" and not timing.get("days"):
                    timing["days"] = [DAYS[(n - 1) % 7] for n in weekdays_in(weekday)]
                timing.setdefault("time", f"{old:%H:%M}")
                if timing["repeat"] in ("monthly", "yearly"):
                    timing.setdefault("date", old.date().isoformat())
            until, skip = limits(job["displayName"], now)
            if timing.get("repeat", "no") != "no":
                if until and "until" not in timing:
                    timing["until"] = f"{until:%Y-%m-%d %H:%M}"
                timing["skip"] = [d.isoformat() for d in skip] + timing.get("skip", [])
        schedule, words = self._scheduled(timing, now)
        return what, schedule, words

    def _tell(self, want: dict, chosen: list[dict], jobs: list[dict], now: datetime) -> str:
        """Which reminders there are: those the step names, or on its day, or of its kind."""
        heard = want.get("heard", "")
        newest = max(jobs, key=lambda j: j["createdAtMs"]) if jobs else None
        if reminder_words.IS_SET.search(heard) and newest and time.time() - newest["createdAtMs"] / 1000 < 600:
            named = [j for j in jobs if reminder_words.fits(heard, j["name"])]
            new = [j for j in jobs if newest["createdAtMs"] - j["createdAtMs"] < 60_000]
            if not named and len(new) > 1 and re.search(r"\b(all|everything|both|them|those)\b", heard, re.I):
                self._talked = [j["id"] for j in new], time.monotonic()
                return f"Yes. {' '.join(self._line(j, now) for j in new)}"
            return f"Yes. {self._line(max(named, key=lambda j: j['createdAtMs']) if named else newest, now)}"
        if not chosen and len(jobs) > 1:
            named = [n for n, job in enumerate(jobs) if reminder_words.fits(heard, job["name"])]
            if 0 < len(named) < len(jobs):  # "how long on the eggs"
                chosen = [jobs[n] for n in named]
            elif re.search(r"\b(that|it|this one)\b", heard, re.I) and time.time() - newest["createdAtMs"] / 1000 < 180:
                chosen = [newest]  # "when is that exactly?"
        some = chosen or jobs
        day = ""
        if not chosen and want.get("date"):
            with suppress(ValueError):
                on = date.fromisoformat(want["date"])
                some, day = [j for j in jobs if comes_on(j, on, now)], day_words(on, now)
        if not chosen and want.get("kind") == "timer":
            some = [j for j in some if j["name"].endswith("timer")]
            if not some:
                return "No timer is running."
        if not chosen and want.get("kind") == "alarm":
            some = [j for j in some if re.match(r"to (wake|get) up\b", j["name"])]
            if not some:
                return f"No alarm is set{f' {day}' if day else ''}."
        if not some:
            return f"You have no reminders {day}.".replace(" .", ".") if day else "You have no reminders."
        told = [self._line(job, now) for job in some]
        self._talked = [j["id"] for j in some], time.monotonic()
        if len(told) == 1:
            return told[0]
        count = f"You have {len(told)} {'timers' if all(j['name'].endswith('timer') for j in some) else 'reminders'}{f' {day}' if day else ''}. "
        return count + " ".join(told[:6]) + (f" And {len(told) - 6} more." if len(told) > 6 else "")

    def _line(self, job: dict, now: datetime) -> str:
        next_one = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000)
        if left := paused(job):
            return f"{sentence(job['name'])[:-1]}: paused, {length_words(left if left < 120 else round(left / 60) * 60)} left."
        if job["name"].endswith("timer"):
            left = max(1, round((next_one - now).total_seconds()))
            return f"{sentence(job['name'])[:-1]}: {length_words(left if left < 120 else round(left / 60) * 60)} left."
        when = self._when(job, now)
        if job["displayName"] != "once":
            _, skip = limits(job["displayName"], now)
            while next_one.date() in skip and job["schedule"]["kind"] == "cron":
                next_one = next_run(job["schedule"]["expr"], next_one)
            when += f", next {day_words(next_one.date(), now)}"
        return f"{sentence(job['name'])[:-1]}, {aloud(when, now)}."

    def _by_words(self, f: dict, said: str, now: datetime, action: str = ""):
        """Correct the model where the words are clear."""
        if (clock := reminder_words.clock_in(said)) and (not f["time"] or f["action"] == "move" or action == "move") and not f["seconds"]:
            f["time"] = clock
        if f["repeat"] != "no" and not reminder_words.REPEATS.search(said):
            f["repeat"] = "no"  # "in 5 and in 10 minutes" is not every 5 minutes
        seconds = reminder_words.seconds_in(said)
        if seconds and f["seconds"] and f["repeat"] in ("no", "interval"):
            f["seconds"] = seconds
        if day := reminder_words.far_day(said, now.date()):
            f |= {"date": day.isoformat(), "seconds": 0, "repeat": "no"}

    def _fortnight(self, f: dict, now: datetime, said: str) -> tuple[dict, str] | None:
        """Every other Tuesday: the scheduler counts from the first one."""
        if not (match := reminder_words.FORTNIGHT.search(said)) or (match["day"] or "").lower() in ("day", "hour", "minute"):
            return None
        schedule, words = plan(f | {"repeat": "no", "seconds": 0}, now, said)
        first = datetime.fromisoformat(schedule["at"])
        return {"kind": "every", "everyMs": 14 * 86400 * 1000, "anchorMs": int(first.timestamp() * 1000)}, f"every other {first:%A} at {clock_words(first)}, starting {words.split(' at ')[0]}"

    def _when(self, job: dict, now: datetime) -> str:
        if left := paused(job):
            return f"paused, with {length_words(left if left < 120 else round(left / 60) * 60)} left"
        if job["displayName"] != "once":
            return job["displayName"]
        moment = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000)
        if job["name"].endswith("timer"):
            left = max(1, round((moment - now).total_seconds()))
            return f"with {length_words(left if left < 120 else round(left / 60) * 60)} left"
        return f"{day_words(moment.date(), now)} at {clock_words(moment)}"

    async def watch(self):
        """Speak every reminder when it is due, and at the start those missed while ARCON was off."""
        if not elsewhere.ON_PC:  # the PC may have spoken some of them
            with suppress(TimeoutError):
                await asyncio.wait_for(self.settled.wait(), 60)
        while True:
            if not self.here():
                await asyncio.sleep(3)
                continue
            self._fired.clear()
            wait = 60
            try:
                for job in await self._jobs():
                    try:
                        await self._speak_if_due(job)
                    except Exception as e:  # the others still get their turn
                        logger.warning(f"A reminder went wrong: {e!r}")
            except Exception as e:
                logger.warning(f"Could not check the reminders: {e!r}")
                wait = 5
            # Looking once a minute as well covers a lost connection.
            with suppress(TimeoutError):
                await asyncio.wait_for(self._fired.wait(), wait)

    async def _speak_if_due(self, job: dict):
        ran, once = job["state"].get("lastRunAtMs", 0), job["schedule"]["kind"] == "at"
        due = None
        if job["id"] in self._said:
            return await self._remove(job)
        if once:
            due = datetime.fromisoformat(job["schedule"]["at"]).astimezone()
            if due > datetime.now().astimezone():
                return
        # A minute or two before the start still counts: OpenClaw starts a little earlier.
        elif ran <= self._said_run.get(job["id"], self._started - 120_000):
            return
        elif job["id"] in self.elsewhere:  # the scheduler caught up on it after the start
            self.elsewhere.discard(job["id"])
            if ran < self._started + 180_000:
                self._said_run[job["id"]] = ran
                return
        elif job["schedule"]["kind"] == "cron":
            due = last_due(job["schedule"]["expr"], datetime.fromtimestamp(ran / 1000).astimezone())
        if not once:
            until, skip = limits(job["displayName"], datetime.now())
            this = due.replace(tzinfo=None) if due else datetime.fromtimestamp(ran / 1000)
            if until and this > until + timedelta(minutes=1):
                logger.info(f"Reminder over: {job['name']}")
                return await self._remove(job)
            if this.date() in skip:
                self._said_run[job["id"]] = ran
                return
        if paused(job):
            return await self._remove(job)  # paused a day ago and forgotten
        if not await self._say(announcement(job["name"], due)):
            return  # tried again within a minute
        self._rang = job["name"], time.time()
        logger.info(f"Reminder spoken: {job['name']}")
        if once:
            self._said.add(job["id"])  # whatever goes wrong from here on, it is not spoken again
            await self._remove(job)
            self.page.spoken(job)
        else:
            self._said_run[job["id"]] = ran
            if until and job["schedule"]["kind"] == "every" and this + timedelta(milliseconds=job["schedule"]["everyMs"]) > until + timedelta(minutes=1):
                await self._remove(job)  # that was the last time


def paused(job: dict) -> int:
    """How many seconds a paused timer still has, or 0 if it is not paused."""
    match = re.fullmatch(r"paused, (\d+) seconds left", job["displayName"])
    return int(match[1]) if match else 0


SHOWN = 110  # characters of a repeating reminder's own words, which also hold its end and its silent days
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MONTHS = [f"{date(2000, m, 1):%B}" for m in range(1, 13)]


def _day_in(text: str, now: datetime) -> date | None:
    """ "1 January" as the closest such day, a little back or in the coming year."""
    if not (match := re.search(rf"(\d{{1,2}}) ({'|'.join(MONTHS)})", text)):
        return None
    with suppress(ValueError):
        day = date(now.year, MONTHS.index(match[2]) + 1, int(match[1]))
        return day if day >= now.date() - timedelta(90) else day.replace(year=now.year + 1)
    return None


DOING = re.compile(
    r"(call|pay|buy|get|send|e-?mail|text|message|take|drink|check|book|go|pick|make|clean|water|finish|start|submit|write|read|ask|tell|meet|bring|return|renew|order|wash|cook|eat|sleep|stretch|walk|study|practi[cs]e"
    r"|turn|put|feed|leave|join|visit|charge|update|fix|reply|answer|apply|do|cancel|move|prepare|pack|print|sign|talk|wake|watch|work|withdraw|deposit|transfer|schedule|look|find|give|register|file|upload|download"
    r"|install|back up|test|review|remind|collect|drop|empty|close|open|lock|log|order|plan|post|push|commit|record|refill|rest|run|say|see|set|share|stand|stop|switch|thank|throw|try|use|wait|wish|complete|compare)\b",
    re.I,
)


def as_wish(what: str) -> str:
    """ "pay the bill" as "to pay the bill", which follows "I'll remind you"."""
    what = what.strip(" .")
    return f"to {what[:1].lower()}{what[1:]}" if DOING.match(what) else what


def aloud(words: str, now: datetime) -> str:
    """How a reminder's times are said: "until 6 PM" and not today's date."""
    today, tomorrow = now.date(), now.date() + timedelta(1)
    words = words.replace(f"until {today.day} {today:%B} at", "until").replace(f"until {tomorrow.day} {tomorrow:%B} at", "until tomorrow at")
    return words.replace(" at 11:59 PM", "") if "until" in words else words


def limits(shown: str, now: datetime) -> tuple[datetime | None, list[date]]:
    """(when a repeating reminder ends, on which days it stays silent), from its own words."""
    until = None
    if match := re.search(r", until (\d{1,2} \w+) at (\d{1,2})(?::(\d\d))? ([AP]M)", shown):
        if day := _day_in(match[1], now):
            hour = int(match[2]) % 12 + (12 if match[4] == "PM" else 0)
            until = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=int(match[3] or 0))
    skip = shown.partition(", but not on ")[2]
    return until, [day for part in skip.split(" and ") if (day := _day_in(part, now))]


def weekdays_in(field: str) -> list[int]:
    """The days in a schedule's last field: 0 or 7 is Sunday."""
    days = []
    for part in field.split(","):
        first, _, last = part.partition("-")
        days += range(int(first), int(last or first) + 1)
    return days


def next_run(expr: str, after: datetime) -> datetime:
    """The first moment of a daily, weekly, monthly or yearly schedule after this one."""
    moment = after
    for _ in range(800):
        moment += timedelta(1)
        if on_day(expr, moment):
            return moment
    return after


def on_day(expr: str, t: datetime) -> bool:
    _, _, day, month, weekday = expr.split()
    return day in ("*", str(t.day)) and month in ("*", str(t.month)) and (weekday == "*" or t.isoweekday() % 7 in [n % 7 for n in weekdays_in(weekday)])


def comes_on(job: dict, on: date, now: datetime) -> bool:
    """Whether a reminder is spoken on this day."""
    first, schedule = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000), job["schedule"]
    until, skip = limits(job["displayName"], now)
    if on < first.date() or on in skip or until and on > until.date():
        return False
    if schedule["kind"] == "at" or on == first.date():
        return on == first.date()
    if schedule["kind"] == "cron":
        return on_day(schedule["expr"], datetime.combine(on, first.time()))
    end = datetime.combine(on, datetime.max.time())
    return (end - first).total_seconds() % (schedule["everyMs"] / 1000) < 86400


def last_due(expr: str, ran: datetime) -> datetime:
    """When a repeating reminder that ran at this moment should have been spoken."""
    minute, hour, *_ = expr.split()

    due = ran.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    while due > ran or not on_day(expr, due):
        due -= timedelta(1)
    return due


def sentence(text: str) -> str:
    text = re.sub(r"^(to|about) ", "", text)
    return f"{text[:1].upper()}{text[1:]}."


def announcement(what: str, due: datetime | None) -> str:
    now = datetime.now().astimezone()
    if due and (now - due).total_seconds() > LATE:
        when = f"{day_words(due.date(), now)} at {clock_words(due)}"
        if what.endswith("timer"):
            return f"Your {what} ended {when}, while I was off."
        return f"You missed a reminder {what}, {when}."
    return f"Your {what} is done." if what.endswith("timer") else f"This is your reminder {what}."
