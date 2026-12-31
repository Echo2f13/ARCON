"""ARCON's own calendar: "put the dentist in on Tuesday at 4", "move it to 5", "am I free on Friday?"

It is a page in the user's vault, one line for each event, so they can read and change it by hand too:

    - 2026-12-29 16:00-17:00 Dentist (at Banjara Hills; remind 30 min before)
    - 2026-12-28 10:00-10:15 Stand-up (every week on mon, wed; until 2027-03-01; not on 2027-01-04)
    - 2027-03-04 Divya's birthday (every year)

A calendar the user has connected (see day.py) is read next to it. ARCON cannot write into that one.
"""

import asyncio
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from loguru import logger

import pagefile
import skills
import vault
from reminders import clock_words, day_words, length_words
from skills import Skill, Turns, shape

PAGE = vault.CALENDAR
TITLE = "# Calendar\n\nARCON's calendar. One line for each event; you can change them here.\n\n"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
BEFORE = 10  # minutes before an event ARCON speaks up, if they did not say when
LINE = re.compile(r"[-*] (?P<day>\d{4}-\d\d-\d\d)(?: to (?P<last>\d{4}-\d\d-\d\d))?(?: (?P<from>\d\d?:\d\d)(?: ?[-\u2013] ?(?P<to>\d\d?:\d\d))?)? (?P<name>.+?)(?: \((?P<more>[^()]*)\))?\s*$")


@dataclass(frozen=True)
class Event:
    name: str
    start: datetime  # this PC's time, without a time zone
    end: datetime
    all_day: bool


@dataclass
class Entry:
    """A line of the page."""

    name: str
    start: datetime
    end: datetime  # for whole days: the midnight after the last one
    all_day: bool = False
    place: str = ""
    repeat: str = ""  # day, week, month or year
    days: list[str] = field(default_factory=list)  # for week
    until: date | None = None
    skip: list[date] = field(default_factory=list)
    before: int | None = None  # minutes; None is the usual, -1 is never

    def line(self) -> str:
        more = [f"at {self.place}"] if self.place else []
        if self.repeat:
            more.append(f"every {self.repeat}" + (f" on {', '.join(self.days)}" if self.days else ""))
        if self.until:
            more.append(f"until {self.until}")
        if self.skip:
            more.append(f"not on {', '.join(map(str, self.skip))}")
        if self.before is not None:
            more.append(f"remind {self.before} min before" if self.before >= 0 else "no reminder")
        last = self.end - timedelta(days=1)
        when = f"{self.start:%Y-%m-%d}"
        if self.all_day and last.date() > self.start.date():
            when += f" to {last:%Y-%m-%d}"
        elif not self.all_day:
            when += f" {self.start:%H:%M}" + (f"-{self.end:%H:%M}" if self.end > self.start else "")
        return f"- {when} {self.name}" + (f" ({'; '.join(more)})" if more else "")

    def on(self, start: datetime, end: datetime) -> Iterator[Event]:
        """Each time it takes place between two moments."""
        length, moment = self.end - self.start, self.start
        for _ in range(8000):
            if moment >= end or self.until and moment.date() > self.until:
                return
            fits = not self.repeat or self.repeat in ("day", "year", "month") or DAYS[moment.weekday()] in (self.days or [DAYS[self.start.weekday()]])
            if fits and moment.date() not in self.skip and (moment + length > start or moment >= start):
                yield Event(self.name, moment, moment + length, self.all_day)
            if not self.repeat:
                return
            moment = after(moment, self)

    def next(self, now: datetime) -> Event | None:
        return next(self.on(now, now + timedelta(days=800)), None)


def after(moment: datetime, entry: Entry) -> datetime:
    if entry.repeat in ("day", "week"):
        return moment + timedelta(days=1)
    for n in range(1, 60):  # the 31st is not in every month, the 29th of February not in every year
        month = moment.month - 1 + n if entry.repeat == "month" else moment.month - 1
        year = moment.year + (month // 12 if entry.repeat == "month" else n)
        try:
            return moment.replace(year=year, month=month % 12 + 1, day=entry.start.day)
        except ValueError:
            continue
    return moment + timedelta(days=366)


def understand(line: str) -> Entry | None:
    """An entry from a line of the page, also one the user wrote."""
    if not (match := LINE.match(line.strip())):
        return None
    try:
        day = datetime.fromisoformat(match["day"])
        entry = Entry(match["name"].strip(), day, day + timedelta(days=1), all_day=not match["from"])
        if match["last"]:
            entry.end = datetime.fromisoformat(match["last"]) + timedelta(days=1)
        if match["from"]:
            entry.start = datetime.combine(day, datetime.strptime(match["from"], "%H:%M").time())
            entry.end = datetime.combine(day, datetime.strptime(match["to"], "%H:%M").time()) if match["to"] else entry.start
            if entry.end < entry.start:
                entry.end += timedelta(days=1)  # past midnight
        for part in (match["more"] or "").split(";"):
            part = part.strip()
            if part.startswith("at "):
                entry.place = part[3:]
            elif found := re.match(r"every (day|week|month|year)(?: on (.+))?$", part):
                entry.repeat, entry.days = found[1], [d for d in DAYS if d in (found[2] or "")]
            elif part.startswith("until "):
                entry.until = date.fromisoformat(part[6:].strip())
            elif part.startswith("not on "):
                entry.skip = [date.fromisoformat(d.strip()) for d in part[7:].split(",")]
            elif found := re.match(r"remind (\d+) min", part):
                entry.before = int(found[1])
            elif part == "no reminder":
                entry.before = -1
            elif part:  # brackets that belong to the name
                entry.name += f" ({part})"
        return entry
    except ValueError:
        return None


class Book:
    """The page, and a number for each event, by which hands.py names it."""

    def __init__(self):
        self._numbers: dict[tuple[str, str], int] = {}

    def entries(self) -> list[Entry]:
        return [e for line in vault.read(vault.page(PAGE)).splitlines() if (e := understand(line))]

    def number(self, entry: Entry) -> int:
        return self._numbers.setdefault((entry.name, entry.line()), len(self._numbers) + 1)

    def coming(self, now: datetime) -> list[Entry]:
        """What is still to come, the next one first."""
        found = [(event.start, entry) for entry in self.entries() if (event := entry.next(now))]
        return [entry for _, entry in sorted(found, key=lambda f: f[0])]

    def text(self, now: datetime) -> str:
        """For hands.py."""
        lines = [f"{self.number(e)}. {f'{e.next(now).start:%a} ' if not e.repeat else ''}{e.line()[2:]}" for e in self.coming(now)[:40]]
        return "Their calendar:\n" + "\n".join(lines) if lines else ""

    def change(self, old: Entry | None, new: Entry | None):
        """Put an entry in, take one out, or replace one. What else the user wrote on the page stays as it is."""
        text = vault.read(vault.page(PAGE)) or TITLE
        lines, done = text.rstrip("\n").split("\n"), False
        if old:
            for n, line in enumerate(lines):
                if (e := understand(line)) and e.line() == old.line():
                    lines[n : n + 1] = [new.line()] if new else []
                    done = True
                    break
        if new and not done:
            lines.append(new.line())
        if old and new:  # it keeps its number
            self._numbers[new.name, new.line()] = self.number(old)
        pagefile.write(vault.page(PAGE), "\n".join(lines) + "\n")

    def between(self, start: datetime, end: datetime) -> list[Event]:
        return sorted((event for entry in self.entries() for event in entry.on(start, end)), key=lambda e: (e.start, not e.all_day, e.name))

    def due(self, now: datetime) -> list[tuple[Event, Entry]]:
        """Events that are to be announced now."""
        found = []
        for entry in self.entries():
            before = BEFORE if entry.before is None else entry.before
            if before < 0 or entry.all_day:
                continue
            found += [(event, entry) for event in entry.on(now, now + timedelta(minutes=before)) if event.start > now]
        return found


book = Book()


# server.py puts these here
async def reminders_on(first: date, last: date) -> list[tuple[datetime, str]]:
    """The user's reminders on some days."""
    return []


async def connected(start: datetime, end: datetime) -> list[Event]:
    """The events in the calendar the user has connected."""
    return []


def applications_on(start: datetime) -> list[Event]:
    """Interviews, and the last days for tests, which ARCON knows from the user's applications."""
    import applications

    found = []
    for t, last_day, r in applications.ahead(start - timedelta(seconds=1)):
        name = r.company.split(" (")[0]
        if not last_day:
            found.append(Event(f"{'an interview' if r.stage == 'interview' else 'the next step'} with {name}", t, t + timedelta(hours=1), not t.hour and not t.minute))
        else:
            midnight = t.replace(hour=0, minute=0, second=0)
            found.append(Event(f"the last day for {name}'s {'test' if r.stage == 'test' else 'request'}", midnight, midnight + timedelta(days=1), True))
    return found


ENDS = re.compile(r"\b(until|till?|through|up to|ends?|ending|last(s|ing)?|for (the |a |an )?(next |coming |rest )?([\w-]+ ){0,2}(days?|weeks?|months?|years?)|this (week|month|year)|next (week|month|year))\b", re.I)


def told(event: Event, on: date | None = None) -> str:
    """ "Stand-up at 10 AM" """
    if event.all_day:
        return f"{event.name}, all day"
    if on and event.start.date() < on:
        return f"{event.name}, until {clock_words(event.end)}"
    return f"{event.name} at {clock_words(event.start)}"


def joined(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


EVERYTHING = re.compile(r"\b(everything|all (?:of it|my|the)|whole day|entire day|clear my)\b", re.I)


pagefile.card("Agenda", ("add", "change", "cancel"), "keeps the user's own calendar", "cannot change the calendar on their phone")


class Agenda(Skill):
    SHAPE = shape(do=str, which=str, name=str, date=str, last_date=str, time=str, end=str, place=str, repeat=str, days=[str], until=str, only=str)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Agenda: {want['do']}")
        now = datetime.now()
        if want["until"] and not ENDS.search(" ".join(text for role, text in turns[-3:] if role == "user")):
            want["until"] = ""  # the model likes to end repeating things with the days it can see
        if want["do"] == "add":
            return await self._add(want, now), ""
        if want["do"] in ("change", "cancel"):
            entries = {book.number(e): e for e in await asyncio.to_thread(book.entries)}
            which = want["which"] if isinstance(want["which"], list) else []
            chosen = [entries[n] for n in which if n in entries]
            if want["do"] == "cancel" and want["date"] and (not chosen or EVERYTHING.search(turns[-1][1])):
                if say := await asyncio.to_thread(self._cancel_day, want, now):
                    return say, ""
            if not chosen:
                return "I can't find that in my calendar. I can only change what you told me, not the calendar on your phone.", ""
            if want["do"] == "change" and want["only"] and not self._changes(want):
                want["do"] = "cancel"  # "no stand-up this Wednesday"
            if want["do"] == "cancel":
                return self._cancel(chosen, want, now), ""
            return " ".join([await self._change(entry, want, now) for entry in chosen]), ""
        want["only_first"] = want["do"] == "list" and bool(re.search(r"\b(?:the|my) first (?:thing|appointment|event|meeting|one)\b|\bwhat(?:'s| is| do i have) (?:on )?first\b", turns[-1][1], re.I))
        return await self._tell(want, now), ""

    def _cancel_day(self, want: dict, now: datetime) -> str:
        """ "Cancel everything on Monday": what is on that day; of a repeating one only that day."""
        try:
            day = date.fromisoformat(want["date"])
        except ValueError:
            return ""
        start = datetime.combine(day, datetime.min.time())
        there = [e for e in book.entries() if list(e.on(start, start + timedelta(days=1)))]
        if want["name"]:
            there = [e for e in there if want["name"].lower() in e.name.lower()] or []
        return " ".join(self._cancel([e], want | {"only": day.isoformat() if e.repeat else ""}, now) for e in there)

    def _changes(self, want: dict) -> bool:
        """Whether a step says what should be different."""
        return bool(want["name"] or want["time"] or want["end"] or want["place"] or want.get("minutes") or want["date"] and want["date"] != want["only"])

    # -- changing it --------------------------------------------------------------------------------

    def _times(self, want: dict, now: datetime, old: Entry | None = None) -> tuple[datetime, datetime, bool]:
        """(start, end, whole days). Raises ValueError with what to ask."""
        try:
            day = date.fromisoformat(want["date"]) if want["date"] else old.start.date() if old else None
            last = date.fromisoformat(want["last_date"]) if want["last_date"] else None
            time = datetime.strptime(want["time"], "%H:%M").time() if want["time"] else None if not old or old.all_day else old.start.time()
            end_time = datetime.strptime(want["end"], "%H:%M").time() if want["end"] else None
        except ValueError:
            raise ValueError("On which day, and at what time?") from None
        if not day and time:
            day = now.date() if datetime.combine(now.date(), time) > now else now.date() + timedelta(days=1)
        if not day:
            raise ValueError("On which day?")
        if not time:
            start = datetime.combine(day, datetime.min.time())
            length = (old.end - old.start) if old and old.all_day and not last else timedelta(days=max((last - day).days, 0) + 1 if last else 1)
            return start, start + length, True
        start = datetime.combine(day, time)
        minutes = float(want.get("minutes") or 0)
        if end_time:
            end = datetime.combine(last or day, end_time)
            end += timedelta(days=1) if end <= start else timedelta()
        elif minutes:
            end = start + timedelta(minutes=minutes)
        else:
            end = start + ((old.end - old.start) if old and not old.all_day else timedelta(hours=1))
        return start, end, False

    async def _add(self, want: dict, now: datetime) -> str:
        name = " ".join(want["name"].split()).strip(" .")
        if not name:
            raise ValueError("What should I put in your calendar?")
        name = name[:1].upper() + name[1:]
        start, end, all_day = self._times(want, now)
        entry = Entry(name, start, end, all_day, want["place"])
        self._more(entry, want)
        if not entry.repeat and (end if all_day else start) <= now:
            raise ValueError("That is in the past. On which day do you mean?")
        if any(e.line() == entry.line() for e in book.entries()):
            return f"{name} is in your calendar already."
        clash = await self._clash(entry, now)
        await asyncio.to_thread(book.change, None, entry)
        return f"{name} is in your calendar, {self._when(entry, now)}.{clash}"

    def _more(self, entry: Entry, want: dict):
        """Repeating, reminding and the like, where the step says something about it."""
        if repeat := {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}.get(want["repeat"], ""):
            entry.repeat, entry.days = repeat, [d for d in DAYS if d in want["days"]] if repeat == "week" else []
            while entry.repeat == "week" and entry.days and DAYS[entry.start.weekday()] not in entry.days:
                entry.start, entry.end = entry.start + timedelta(days=1), entry.end + timedelta(days=1)
        elif want["repeat"] == "no" and entry.repeat:
            entry.repeat, entry.days, entry.until, entry.skip = "", [], None, []
        if want["until"]:
            try:
                entry.until = date.fromisoformat(want["until"][:10])
            except ValueError:
                logger.info("No date for the end of an event")
        if want.get("remind") is not None:
            entry.before = int(want["remind"])

    async def _clash(self, entry: Entry, now: datetime, old: Entry | None = None) -> str:
        """What else takes place at that time."""
        first = entry.next(now)
        if entry.all_day or not first:
            return ""
        others = [e for x in book.entries() if not old or x.line() != old.line() for e in x.on(first.start, first.end)]
        try:
            others += await connected(first.start, first.end)
        except Exception as e:
            logger.warning(f"The connected calendar could not be read: {type(e).__name__}")
        others = [e for e in others if not e.all_day and e.start < first.end and e.end > first.start]
        return f" But that overlaps with {joined([told(e) for e in others[:3]])}." if others else ""

    def _when(self, entry: Entry, now: datetime) -> str:
        first = entry.next(now) or Event(entry.name, entry.start, entry.end, entry.all_day)
        hours = "" if entry.all_day else f" at {clock_words(first.start)}"
        if entry.repeat:
            named = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}
            days = entry.days or [DAYS[entry.start.weekday()]]
            every = {"day": "every day", "month": f"every month on day {entry.start.day}", "year": f"every year on {entry.start.day} {entry.start:%B}"}.get(entry.repeat) or ("every weekday" if days == DAYS[:5] else f"every {joined([named[d] for d in days])}")
            return every + hours + (f" until {entry.until.day} {entry.until:%B}" if entry.until else "")
        last = entry.end - timedelta(days=1)
        if entry.all_day and last.date() > entry.start.date():
            return f"from {day_words(entry.start.date(), now).removeprefix('on ')} to {day_words(last.date(), now).removeprefix('on ')}"
        minutes = round((entry.end - entry.start).total_seconds() / 60)
        long = f", for {length_words(minutes * 60)}" if not entry.all_day and minutes not in (0, 60) else ""
        return day_words(first.start.date(), now) + hours + long + (f", at {entry.place}" if entry.place else "")

    async def _change(self, old: Entry, want: dict, now: datetime) -> str:
        skills.before(f"it was: {old.line()[2:]}")
        only = self._only(old, want)
        base = replace(old, start=datetime.combine(only, old.start.time()), end=datetime.combine(only, old.start.time()) + (old.end - old.start), repeat="", days=[], until=None, skip=[]) if only else old
        start, end, all_day = self._times(want, now, base)
        name = " ".join(want["name"].split()).strip(" .")
        new = replace(base, name=name[:1].upper() + name[1:] if name else base.name, start=start, end=end, all_day=all_day, place=want["place"] or base.place, days=list(base.days), skip=list(base.skip))
        if new.repeat == "week" and want["date"] and not want["days"]:
            new.days = [DAYS[start.weekday()]] if len(new.days) < 2 else new.days
        self._more(new, want)
        if new.line() == old.line():
            raise ValueError("What should I change about it?")
        if not new.repeat and (end if all_day else start) <= now:
            raise ValueError("That is in the past. When should it be?")
        clash = await self._clash(new, now, old)
        if only:
            await asyncio.to_thread(book.change, old, replace(old, skip=sorted({*old.skip, only})))
            await asyncio.to_thread(book.change, None, new)
        else:
            await asyncio.to_thread(book.change, old, new)
        return f"{new.name} is now {self._when(new, now)}.{clash}"

    def _only(self, entry: Entry, want: dict) -> date | None:
        """The one day that is meant of something that repeats."""
        try:
            return date.fromisoformat(want["only"]) if entry.repeat and want["only"] else None
        except ValueError:
            return None

    def _cancel(self, chosen: list[Entry], want: dict, now: datetime) -> str:
        said = []
        for entry in chosen:
            skills.before(f"it was: {entry.line()[2:]}")
            if only := self._only(entry, want):
                book.change(entry, replace(entry, skip=sorted({*entry.skip, only})))
                said.append(f"{entry.name} {day_words(only, now)}")
            else:
                book.change(entry, None)
                said.append(entry.name if entry.repeat else f"{entry.name} {day_words(entry.start.date(), now)}")
        return f"Cancelled {joined(said)}."

    # -- reading it ---------------------------------------------------------------------------------

    async def _tell(self, want: dict, now: datetime) -> str:
        if want["do"] == "next":
            coming = [e for e in await self._events(now, now + timedelta(days=90)) if not e.all_day and e.start > now]
            if not coming:
                return "Nothing is coming up in the next three months."
            event = coming[0]
            left = (event.start - now).total_seconds()
            place = next((e.place for e in book.entries() if e.name == event.name), "")
            return f"{event.name}, {day_words(event.start.date(), now)} at {clock_words(event.start)}" + (f", at {place}" if place else "") + (f". That's in {length_words(round(left / 60) * 60)}." if left < 6 * 3600 else ".")
        try:
            first = date.fromisoformat(want["date"]) if want["date"] else now.date()
            last = date.fromisoformat(want["last_date"]) if want["last_date"] else first if want["date"] else first
        except ValueError:
            first = last = now.date()
        start, end = datetime.combine(first, datetime.min.time()), datetime.combine(last, datetime.min.time()) + timedelta(days=1)
        whole = True
        for name in ("time", "end"):
            if re.fullmatch(r"\d\d?:\d\d", want[name]):
                hour, minute = map(int, want[name].split(":"))
                moment = datetime.combine(first if name == "time" else last, datetime.min.time()).replace(hour=hour % 24, minute=minute)
                start, end = (moment, end) if name == "time" else (start, moment if moment > start else end)
                whole = False
        if want["time"] and not want["end"]:
            end = min(end, start + timedelta(minutes=float(want.get("minutes") or 60))) if want["do"] == "free" else end
        month = first.day == 1 and last == (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        name = day_words(first, now) if first == last else f"in {first:%B}" if month else f"from {day_words(first, now).removeprefix('on ')} to {day_words(last, now).removeprefix('on ')}"
        name += "" if whole else f" from {clock_words(start)} to {clock_words(end)}" if want["end"] or want["do"] == "free" else f" from {clock_words(start)}"
        events = [e for e in await self._events(start, end) if e.end > now or e.start >= now]
        if want["do"] == "free":
            busy, all_day = [e for e in events if not e.all_day], [e.name for e in events if e.all_day]
            if not busy:
                return f"You're free {name}." + (f" Only {joined(all_day)} {'is' if len(all_day) == 1 else 'are'} on that day." if all_day else "")
            listed = joined([f"{e.name} from {clock_words(e.start)} to {clock_words(e.end)}" if e.end > e.start else told(e) for e in busy[:5]])
            return f"Not completely. {name[0].upper() + name[1:]} you have {listed}." + (self._gaps(busy, start, end, now, float(want.get("minutes") or 60)) if first == last else "")
        due = [(t, what) for t, what in await reminders_on(first, last) if start <= t < end]
        if not events and not due:
            return f"You have nothing planned {name}."
        if first != last:
            return self._several(events, due, name, now)
        items = sorted([(e.start, not e.all_day, told(e, first) if first == last else f"{day_words(max(e.start, start).date(), now)}, {told(e)}") for e in events] + [(t, True, (f"a reminder {what} at {clock_words(t)}" if first == last else f"{day_words(t.date(), now)}, a reminder {what} at {clock_words(t)}")) for t, what in due])
        if want.get("only_first") and len(items) > 1:
            return f"{name[0].upper() + name[1:]} it's {items[0][2]}. {len(items) - 1} more after that."
        listed = "; ".join(text for *_, text in items[:8])
        more = f"; and {len(items) - 8} more" if len(items) > 8 else ""
        return f"{name[0].upper() + name[1:]} you have {listed}{more}." if first == last else f"{len(items)} things {name}: {listed}{more}." if len(items) > 1 else f"Only one thing {name}: {listed}."

    def _several(self, events: list[Event], due: list[tuple[datetime, str]], name: str, now: datetime) -> str:
        """What there is on several days. What comes again and again is said once."""
        same: dict[tuple, list[datetime]] = {}
        for e in events:
            same.setdefault((told(e) if not e.all_day else e.name, e.end - e.start if e.all_day else None), []).append(e.start)
        for moment, what in due:
            same.setdefault((f"a reminder {what} at {clock_words(moment)}", None), []).append(moment)
        items = []
        for (what, length), moments in same.items():
            day = day_words(moments[0].date(), now)
            if length and length > timedelta(days=1):
                items.append(f"{what} from {day.removeprefix('on ')} to {day_words((moments[0] + length - timedelta(days=1)).date(), now).removeprefix('on ')}")
            elif len(moments) > 3:
                items.append(f"{what} on {len(moments)} days, the first one {day}")
            else:
                items.append(f"{what} {joined([day_words(m.date(), now) for m in moments])}")
        more = f"; and {len(items) - 7} more" if len(items) > 7 else ""
        return f"{name[0].upper() + name[1:]} you have {'; '.join(items[:7])}{more}."

    def _gaps(self, busy: list[Event], start: datetime, end: datetime, now: datetime, long: float = 60) -> str:
        """When there is time on that day."""
        least = timedelta(minutes=max(long, 30))
        begin, close = max(start, start.replace(hour=9, minute=0), now), min(end, start.replace(hour=0) + timedelta(hours=21))
        gaps = []
        for event in sorted(busy, key=lambda e: e.start):
            if event.start - begin >= least:
                gaps.append((begin, event.start))
            begin = max(begin, event.end)
        if close - begin >= least:
            gaps.append((begin, close))
        if not gaps:
            return f" There is no gap of {length_words(round(long) * 60)}." if long != 60 else ""
        return " You have time " + joined([f"from {clock_words(a)}" + (f" to {clock_words(b)}" if b < close else " on") for a, b in gaps[:3]]) + "."

    async def _events(self, start: datetime, end: datetime) -> list[Event]:
        own = await asyncio.to_thread(book.between, start, end)
        if work := [e for e in await asyncio.to_thread(applications_on, start) if e.start < end]:
            own, self.hide = sorted([*own, *work], key=lambda e: (e.start, not e.all_day, e.name)), True  # their applications are nobody else's business
        try:
            others = await connected(start, end)
        except Exception as e:
            logger.warning(f"The connected calendar could not be read: {type(e).__name__}")
            others = []
        return sorted({*own, *others}, key=lambda e: (e.start, not e.all_day, e.name))

