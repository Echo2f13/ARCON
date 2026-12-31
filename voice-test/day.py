"""The daily briefing, and questions about the calendar.

The briefing is put together in code from what the other parts know, so nothing in it is made up.
The calendar is read from its private address (Google, Outlook and Apple all offer one), which the
user puts into .env as CALENDAR. ARCON can only read it.
"""

import asyncio
import ctypes
import html
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import dotenv_values
from loguru import logger

import agenda
import lookup
import manner
import repos
import skills
from agenda import Event, told
from notes import TODO, Notebook, joined
from reminders import clock_words, day_words, length_words
from repos import count, said
from skills import Skill, Turns, bare, shape

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "brain" / "state" / "briefing.json"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
AHEAD = timedelta(minutes=10)  # how long before an event ARCON speaks up


# -- the calendar ----------------------------------------------------------------------------------


def expand(texts: list[str], start: datetime, end: datetime) -> list[Event]:
    """The events in these calendars between two moments, repeating ones included."""
    import icalendar
    import recurring_ical_events

    found = set()
    for text in texts:
        calendar = icalendar.Calendar.from_ical(text)
        for item in recurring_ical_events.of(calendar, skip_bad_series=True).between(start.astimezone(), end.astimezone()):
            if str(item.get("STATUS", "")).upper() == "CANCELLED":
                continue
            first = item["DTSTART"].dt
            last = item["DTEND"].dt if "DTEND" in item else first + item["DURATION"].dt if "DURATION" in item else first
            whole = not isinstance(first, datetime)

            def here(moment) -> datetime:
                if not isinstance(moment, datetime):
                    return datetime(moment.year, moment.month, moment.day)
                return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment

            name = re.sub(r"\s+", " ", str(item.get("SUMMARY", "") or "Busy")).strip()[:120]
            event = Event(name, here(first), here(last) if here(last) > here(first) else here(first) + (timedelta(days=1) if whole else timedelta()), whole)
            if event.start < end and (event.end > start or event.start >= start):
                found.add(event)
    return sorted(found, key=lambda e: (e.start, not e.all_day, e.name))


class Calendar:
    """The user's calendars, read again every ten minutes."""

    def __init__(self):
        self._texts: list[str] = []
        self._read = -9999.0
        self._from: list[str] = []
        self._lock = asyncio.Lock()

    def addresses(self) -> list[str]:
        """Read each time, so that a new address works without a restart."""
        value = dotenv_values(ROOT / ".env").get("CALENDAR") or os.environ.get("ARCON_CALENDAR") or ""
        return [part.strip().replace("webcal://", "https://", 1) for part in value.split(",") if part.strip()]

    async def _fetch(self, address: str) -> str:
        if not address.startswith("http"):
            return await asyncio.to_thread(Path(address).expanduser().read_text, "utf-8-sig")
        reply = await lookup.web().get(address, timeout=15, follow_redirects=True)
        reply.raise_for_status()
        if "BEGIN:VCALENDAR" not in reply.text[:2000]:
            raise ValueError("that address gives no calendar")
        return reply.text

    async def between(self, start: datetime, end: datetime) -> list[Event]:
        """Raises an error if no calendar could ever be read."""
        async with self._lock:
            addresses = self.addresses()
            if addresses and (addresses != self._from or time.monotonic() - self._read > 600):
                got = await asyncio.gather(*(self._fetch(a) for a in addresses), return_exceptions=True)
                good = [g for g in got if isinstance(g, str)]
                for problem in got:
                    if not isinstance(problem, str):  # the address itself is secret, so it is not logged
                        logger.warning(f"Could not read a calendar: {type(problem).__name__}")
                if good or not self._texts:
                    self._texts, self._from, self._read = good, addresses, time.monotonic()
                if not self._texts:
                    self._read = -9999.0
                    raise OSError("no calendar could be read")
        return await asyncio.to_thread(expand, self._texts, start, end) if addresses else []

    async def all(self, start: datetime, end: datetime) -> list[Event]:
        """With what is in ARCON's own calendar."""
        own = await asyncio.to_thread(agenda.book.between, start, end)
        return sorted({*own, *await self.between(start, end)}, key=lambda e: (e.start, not e.all_day, e.name))


calendar = Calendar()
agenda.connected = calendar.between


def period(when: str, heard: str, now: datetime) -> tuple[datetime, datetime, str]:
    """From when to when a question is about, and how to say it."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    text = f"{when} {heard}".lower()
    day = next((d for d in DAYS if d in text), None)
    if "tomorrow" in text:
        start, name = today + timedelta(days=1), "tomorrow"
        if "day after tomorrow" in text:
            start, name = today + timedelta(days=2), "the day after tomorrow"
    elif day:
        start = today + timedelta(days=(DAYS.index(day) - today.weekday()) % 7 or (7 if "next" in text else 0))
        name = f"on {day.capitalize()}"
    elif "next week" in text:
        start = today + timedelta(days=7 - today.weekday())
        return start, start + timedelta(days=7), "next week"
    elif "week" in text:
        return now, today + timedelta(days=7 - today.weekday()), "this week"
    elif "month" in text:
        return now, (today.replace(day=1) + timedelta(days=32)).replace(day=1), "this month"
    else:
        start, name = today, "today"
    for part, (first, last) in {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 24), "tonight": (18, 24)}.items():
        if part in text and "good " + part not in text:
            name = {"today": "tonight" if part == "tonight" else f"this {part}"}.get(name, f"{name} {part}")
            return start + timedelta(hours=first), start + timedelta(hours=last), name
    return start, start + timedelta(days=1), name


# -- the parts of the briefing ---------------------------------------------------------------------


async def the_weather(city: str, day: int) -> str:
    if not city:
        return ""
    forecast = await lookup.weather(city)
    lines, sorry = forecast.split("\n"), lookup.not_found(forecast)
    if len(lines) < day + 2:
        return sorry
    if sorry:
        city = lines[0].partition(",")[0]
    now = re.search(r"Now: (-?\d+) degrees Celsius, feels like (-?\d+), ([^,]+)", lines[0])
    later = re.search(r": ([^,]+), high (-?\d+), low (-?\d+), chance of rain (\d+)", lines[day + 1])
    if not now or not later:
        return ""
    rain = f", with a {later[4]}% chance of rain" if int(later[4]) >= 30 else ""
    if day:
        return f"The weather in {city}: {later[1]}, {later[3]} to {later[2]} degrees{rain}."
    return f"It's {now[1]} degrees in {city}, {now[3]}, going up to {later[2]}{rain}."


async def the_events(day: datetime) -> str:
    now = datetime.now()
    if not calendar.addresses() and not agenda.book.coming(now):
        return ""
    events = [e for e in await calendar.all(day, day + timedelta(days=1)) if e.all_day or e.end > now]
    name = "today" if day.date() == now.date() else "tomorrow"
    if not events:
        return f"Your calendar is empty {name}." if now.hour < 12 or name == "tomorrow" else f"Nothing more in your calendar {name}."
    more = f", and {len(events) - 5} more" if len(events) > 5 else ""
    return f"{count(len(events), 'event')} {name}: " + "; ".join(told(e, day.date()) for e in events[:5]) + more + "."


async def the_reminders(jobs: Callable[[], Awaitable[list[dict]]], day: datetime) -> str:
    due = []
    for job in await jobs():
        moment = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000)
        if moment.date() == day.date() and not job["name"].endswith("timer"):
            due.append(f"{job['name']} at {clock_words(moment)}")
    return f"{'Reminder' if len(due) == 1 else 'Reminders'}: {'; '.join(due[:5])}." if due else ""


def the_tasks() -> str:
    items = Notebook().open_items(TODO)
    if not items:
        return ""
    return f"{count(len(items), 'thing')} on your to-do list: {joined(items[:4])}" + (f", and {len(items) - 4} more." if len(items) > 4 else ".")


def the_applications() -> str:
    import applications

    if said := applications.for_the_day():
        lookup.keep_private(said)  # it is read to the user, and no cloud is told
    return said


async def the_code() -> str:
    states = await asyncio.gather(*(repos.state(f) for f in repos.repos()), return_exceptions=True)
    left = [said(s.name) for s in states if isinstance(s, repos.State) and s.changed]
    if not left:
        return ""
    return f"Uncommitted work in {joined(left[:4])}" + (f", and {len(left) - 4} more projects." if len(left) > 4 else ".")


def country() -> str:
    name = ctypes.create_unicode_buffer(85)
    ctypes.windll.kernel32.GetUserDefaultLocaleName(name, 85)
    return name.value.rpartition("-")[2] if re.fullmatch(r"[a-z]+-[A-Z]{2}", name.value) else "US"


async def the_news() -> str:
    """Two headlines from Google News and one from Hacker News."""

    async def headlines() -> list[str]:
        where = country()
        reply = await lookup.web().get("https://news.google.com/rss", params={"hl": f"en-{where}", "gl": where, "ceid": f"{where}:en"}, timeout=6, follow_redirects=True)
        reply.raise_for_status()
        titles = [html.unescape(t) for t in re.findall(r"<item>.*?<title>(.*?)</title>", reply.text, re.S)]
        return [re.split(r" [|–-] (?=[^|–-]*$)", t.split(" | ")[0])[0].strip() for t in titles]

    async def hacker_news() -> list[str]:
        base = "https://hacker-news.firebaseio.com/v0"
        ids = (await lookup.web().get(f"{base}/topstories.json", timeout=6)).json()[:3]
        stories = await asyncio.gather(*(lookup.web().get(f"{base}/item/{i}.json", timeout=6) for i in ids))
        return [s.json()["title"] for s in stories]

    news, tech = await asyncio.gather(headlines(), hacker_news(), return_exceptions=True)
    parts = []
    if isinstance(news, list) and news:
        parts.append("In the news: " + ". ".join(t[:140].rstrip(".") for t in news[:2]) + ".")
    if isinstance(tech, list) and tech:
        parts.append(f"Top on Hacker News: {tech[0][:140].rstrip('.')}.")
    return " ".join(parts)


class Settings:
    """When the briefing is spoken by itself, and when it was last."""

    def __init__(self):
        try:
            self._all = json.loads(SETTINGS.read_text("utf-8"))
        except (OSError, ValueError):
            self._all = {}

    def __getitem__(self, name: str) -> str:
        return self._all.get(name, "")

    def set(self, **new: str):
        self._all |= new
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(self._all), "utf-8")


class Briefing:
    def __init__(self, home: Callable[[], str], jobs: Callable[[], Awaitable[list[dict]]]):
        self._home, self._jobs = home, jobs
        self.settings = Settings()
        self.here: Callable[[], bool] = lambda: True  # whether this ARCON does it, or the one on the server

    async def text(self, days: int = 0) -> str:
        now = datetime.now()
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days)

        async def part(work: Awaitable[str]) -> str:
            try:
                return await asyncio.wait_for(work, 9)
            except Exception as e:
                logger.warning(f"A part of the briefing is missing: {e!r}")
                return ""

        parts = [the_weather(self._home(), days), the_events(day), the_reminders(self._jobs, day)]
        if not days:
            parts += [asyncio.to_thread(the_applications), asyncio.to_thread(the_tasks), the_code(), the_news()]
        said_parts = [p for p in await asyncio.gather(*(part(p) for p in parts)) if p]
        hello = manner.time_of_day(now) + (f", {manner.title()}" if manner.title() else "")
        start = f"Tomorrow is {day:%A}, {day.day} {day:%B}." if days else f"{hello}. It's {day:%A}, {day.day} {day:%B}, {clock_words(now)}."
        if not days:
            self.settings.set(last=f"{now:%Y-%m-%d}")
        return " ".join([start, *(said_parts or ["Nothing is planned."])])

    async def look_back(self, back: int = 0) -> str:
        """What a day was: only what is written down somewhere, and for today what comes next. The code is told by repos.py."""
        import counts
        import tasks

        now = datetime.now()
        day = (now - timedelta(hours=4)).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=back)  # after midnight it is still the evening before
        end, name, parts = day + timedelta(days=1), "today" if not back else "yesterday" if back == 1 else f"on {day:%A}", []
        try:
            if events := [e for e in await calendar.all(day, end) if e.all_day or e.end <= now]:
                parts.append(f"In your calendar {name}: " + "; ".join(told(e, day.date()) for e in events[:6]) + ".")
        except Exception as e:
            logger.warning(f"No calendar to look back at: {type(e).__name__}")
        sums: dict[tuple[str, str], float] = {}
        for entry in await asyncio.to_thread(counts.entries):
            if entry.at.date() == day.date():
                key = entry.name, counts.single(entry.unit)
                sums[key] = sums.get(key, 0) + entry.amount
        if sums:
            parts.append("You counted " + joined([f"{counts.much(amount, unit)} {'for' if unit in ('rupee', 'dollar', 'euro', 'pound') else 'of'} {what}" if unit else f"{counts.calc.spoken(amount)} {what}" for (what, unit), amount in list(sums.items())[:5]]) + ".")
        did = [w.name or " ".join(w.goal.split()[:8]) for w in tasks.desk.works if w.goal and w.status == "done" and day.timestamp() <= w.ended < end.timestamp() + 4 * 3600]
        if did:
            parts.append(f"I finished {joined(did[:4])} for you.")
        wrote = []
        for folder in ("Notes", "Writing", "Research"):
            with suppress(OSError):
                wrote += [f.stem for f in (agenda.vault.HOME / folder).glob("*.md") if day.timestamp() <= f.stat().st_mtime < end.timestamp() + 4 * 3600]
        if wrote:
            parts.append(f"New or changed notes: {joined(wrote[:5])}" + (f", and {len(wrote) - 5} more." if len(wrote) > 5 else "."))
        if not back:
            with suppress(Exception):
                if ahead := await calendar.all(end, end + timedelta(days=1)):
                    parts.append(f"Tomorrow begins with {told(ahead[0], end.date())}.")
        return " ".join(parts)

    async def watch(self):
        """The briefing at its time, and a word before each event in the calendar."""
        spoken: set[tuple] = set()
        while True:
            await asyncio.sleep(20)
            if not self.here():
                continue
            try:
                await self._brief_if_due()
                now = datetime.now()
                for event in await calendar.between(now, now + AHEAD) if calendar.addresses() else []:
                    if not event.all_day and event.start > now and (event.name, event.start) not in spoken:
                        spoken.add((event.name, event.start))
                        minutes = max(round((event.start - now).total_seconds() / 60), 1)
                        await skills.speak_up(f"In {count(minutes, 'minute')}: {event.name}.", must=True)
                for event, entry in agenda.book.due(now):
                    if (event.name, event.start) not in spoken:
                        spoken.add((event.name, event.start))
                        left = length_words(max(round((event.start - now).total_seconds() / 60), 1) * 60)
                        await skills.speak_up(f"In {left}: {event.name}{f', at {entry.place}' if entry.place else ''}.", must=True)
            except Exception as e:
                logger.warning(f"Could not look at the day: {type(e).__name__}")
                await asyncio.sleep(120)

    async def _brief_if_due(self):
        at, now = self.settings["time"], datetime.now()
        if not at or self.settings["last"] == f"{now:%Y-%m-%d}":
            return
        due = now.replace(hour=int(at[:2]), minute=int(at[3:]), second=0)
        if due <= now < due + timedelta(hours=3):  # later than that it is not a morning briefing any more
            await skills.speak_up(await self.text(), gentle=True)


# -- requests --------------------------------------------------------------------------------------

BRIEF = re.compile(
    r"(?:brief me|(?:give|read|tell) me (?:my |the |a )?(?:daily |morning |quick )*(?:briefing|update|summary of my day)|(?:daily|morning|my) briefing|what(?:'s| is) my (?:day|briefing)(?: (?:like|look like))?"
    r"|how(?:'s| is| does) my day(?: look(?:ing)?)?|what does my day look like|what do i have (?:on |going on |planned )?(?P<today>today)|catch me up)(?: (?:on|about|for))?(?: my day)?(?: (?:for )?(?P<day>today|tomorrow|this morning))?",
    re.I,
)
NEXT_ONE = re.compile(r"(?:what(?:'s| is)|when(?:'s| is)) my next (?:meeting|event|appointment|call)|what(?:'s| is) (?:next|coming up)(?: (?:in|on) my (?:calendar|schedule))|do i have (?:a |any )?(?:meetings?|events?) (?:coming up|soon)", re.I)
WHAT = re.compile(
    r"(?:what(?:'s| is)|show me|check|read)(?: me)? (?:on |in )?(?:my )?(?:calendar|schedule|agenda)(?: (?:look like|like))?(?: (?:for|on))?(?P<when>.*)"
    r"|(?:what does|how does|what's|what is|how is|how's) my(?P<when6> (?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|(?:next )?week(?:end)?) (?:look(?:ing)?(?: like)?|like)"
    r"|what(?:'s| is) (?:on|up|happening|planned|coming up)(?: for)?(?: me)?(?P<when7> (?:today|tomorrow|this week(?:end)?|next week))"
    r"|(?:do i have|have i got|is there) (?:anything|something)(?: (?:on|planned|scheduled|going on|to do))?(?P<when5> (?:on )?(?:today|tomorrow|next week|this week(?:end)?|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?: \w+)?)"
    r"|(?:do i have|have i got|are there) (?:any |some )?(?:meetings?|events?|appointments?|calls?)(?P<when2>.*)|what (?:meetings|events|appointments) do i have(?P<when3>.*)|what do i have (?:on |planned )?(?:for )?(?P<when4>(?:on )?(?:tomorrow|next week|this week|(?:mon|tues|wednes|thurs|fri|satur|sun)day)(?: \w+)?)",
    re.I,
)
AM_FREE = re.compile(r"(?:am i|are we|will i be) (?:free|busy|available)(?P<when>.*)|do i have (?:any )?(?:free )?time(?P<when2> .*)", re.I)
MORNING = re.compile(r"\W*good morning(?:,? arcon)?\W*", re.I)


class Day(Skill):
    WORDS = re.compile(r"\b(brief(ing)?|calendar|schedule|agenda|meetings?|appointments?|events?|catch me up|my (day|week))\b|\bam i (free|busy)\b", re.I)
    ASKS = """\
The user talks to a voice assistant that can read their calendar and give them a daily briefing (weather, events, reminders, tasks, news). Read what they want to know about their own day right now.

Reply as JSON: {"do": ..., "when": ..., "time": ..., "rest": ...}
- do: "brief" for a briefing or an overview of their day; "events" for what is in their calendar in some time; "next" for their next event; "free" for whether they are free or busy at some time; "every_day" to get the briefing by itself every morning; "stop" to end that daily briefing; "none" for everything else: adding, moving or cancelling an event, reminders, to-do lists, public events, sports fixtures, history, and talk about meetings or their day.
- when: the time they ask about, in their words, like "tomorrow afternoon", "friday" or "this week", else "".
- time: for "every_day" the time of day as "HH:MM", else "".
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"What have I got going on this Friday?" -> {"do": "events", "when": "friday", "time": "", "rest": ""}
"Give me my briefing at half past seven every day." -> {"do": "every_day", "when": "", "time": "07:30", "rest": ""}
"No more automatic briefings, please." -> {"do": "stop", "when": "", "time": "", "rest": ""}
"Could I squeeze in a call on Monday afternoon?" -> {"do": "free", "when": "monday afternoon", "time": "", "rest": ""}
"Put a meeting with Sam in my calendar at five." -> {"do": "none", "when": "", "time": "", "rest": ""}
"The meeting went well." -> {"do": "none", "when": "", "time": "", "rest": ""}
"What events are happening in Mumbai this weekend?" -> {"do": "none", "when": "", "time": "", "rest": ""}
"My day was long and boring." -> {"do": "none", "when": "", "time": "", "rest": ""}
"""
    SHAPE = shape(do=("brief", "events", "next", "free", "every_day", "stop", "none"), when=str, time=str, rest=str)

    def __init__(self, briefing: Briefing):
        super().__init__()
        self._briefing = briefing

    def plain(self, text: str) -> dict | None:
        request = bare(text)
        if match := BRIEF.fullmatch(request):
            return {"do": "brief", "when": "tomorrow" if "tomorrow" in request.lower() else ""}
        if NEXT_ONE.fullmatch(request):
            return {"do": "next"}
        for pattern, do in ((WHAT, "events"), (AM_FREE, "free")):
            if (match := pattern.fullmatch(request)) and not re.search(r",|\band\b", request):
                when = next((g for g in match.groups() if g), "").strip()
                if not when or re.fullmatch(rf"(?:for |on |later |the )?(?:(?:today|tomorrow|tonight|this|next|day after tomorrow|week|month|weekend|morning|afternoon|evening|{'|'.join(DAYS)})\s?)+", when, re.I):
                    return {"do": do, "when": when}
        if MORNING.fullmatch(text) and self._briefing.settings["last"] != f"{datetime.now():%Y-%m-%d}" and 4 <= datetime.now().hour < 12:
            return {"do": "offer"}
        return None

    def check(self, want: dict, heard: str) -> dict:
        if want["do"] in ("events", "next", "free") and re.match(r"(add|put|create|book|set up|schedule|cancel|move|delete|plan|arrange)\b", bare(heard), re.I):
            want["do"] = "none"
        return want

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        logger.info(f"Day: {do}")
        if do == "offer":
            if want.get("yes"):
                return await self._briefing.text(), ""
            self.question = want
            return f"{manner.time_of_day(datetime.now())}. Shall I brief you?", ""
        if do == "brief":
            return await self._briefing.text(1 if "tomorrow" in want.get("when", "").lower() else 0), ""
        if do == "review":
            self.hide = True
            say = await self._briefing.look_back(max(0, min(int(want.get("back") or 0), 7)))
            return say or want.get("else", "I have nothing written down for that day: no appointments, counts, notes or tasks."), ""
        if do == "stop":
            self._briefing.settings.set(time="")
            return "Okay, no more daily briefing. You can still ask me for one.", ""
        if do == "every_day":
            at = want.get("time", "")
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
                at = "08:00"
            due = datetime.strptime(at, "%H:%M")
            self._briefing.settings.set(time=at, last=f"{datetime.now():%Y-%m-%d}" if datetime.now().time() >= due.time() else self._briefing.settings["last"])
            return f"I'll brief you every day at {clock_words(due)}, as long as I'm running.", ""
        try:
            return await self._calendar(do, want.get("when", ""), turns[-1][1]), ""
        except Exception as e:
            logger.warning(f"The calendar failed: {type(e).__name__}")
            return "I couldn't read your calendar just now.", ""

    async def _calendar(self, do: str, when: str, heard: str) -> str:
        now = datetime.now()
        start, end, _ = (now, now, "") if do == "next" else period(when, heard, now)
        clock = lambda t: "" if t.time() == datetime.min.time() or abs(t - now) < timedelta(minutes=2) else f"{t:%H:%M}"  # noqa: E731
        last = (end - timedelta(seconds=1)).date()
        ends = end if end.date() == last else None  # midnight is the end of the day
        want = {"do": {"events": "list"}.get(do, do), "date": start.date().isoformat(), "last_date": last.isoformat(), "time": clock(start), "end": f"{ends:%H:%M}" if ends else "23:00" if clock(start) and do == "free" else "", "minutes": 0}
        return await agenda.Agenda()._tell(want, now)  # with ARCON's own calendar and the reminders
