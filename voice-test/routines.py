"""Routines: several things with one word, or by themselves at a time.

    "When I say good night, pause the music, lock the PC and wake me at 7."
    "Every morning at 8 tell me the news about AI."

They are on a page in the user's vault and can be changed there:

    ## Good night
    say: good night, off to bed
    at: 22:30 on mon, tue, wed, thu, fri
    - pause the music
    - lock the PC
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from loguru import logger

import pagefile
import rough
import skills
import vault
from reminders import clock_words
from skills import Skill, Turns, bare, shape

STATE = vault.STATE / "routines.json"  # when each was last done by itself
TITLE = "# Routines\n\nWhat ARCON does when you say the words, or by itself at the time. You can change them here.\n"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LATE = timedelta(hours=2)  # a routine that was due while ARCON was off is still done within this time


@dataclass
class Routine:
    name: str
    steps: list[str] = field(default_factory=list)
    say: list[str] = field(default_factory=list)  # the words that start it
    time: str = ""  # HH:MM, if it runs by itself
    days: list[str] = field(default_factory=list)  # empty: every day

    def text(self) -> str:
        lines = [f"## {self.name}"]
        if self.say:
            lines.append(f"say: {', '.join(self.say)}")
        if self.time:
            lines.append(f"at: {self.time}" + (f" on {', '.join(self.days)}" if self.days else ""))
        return "\n".join([*lines, *(f"- {step}" for step in self.steps)])

    def when(self) -> str:
        """As spoken."""
        parts = [f"when you say {self.say[0]}"] if self.say else []
        if self.time:
            on = "every day" if not self.days or len(self.days) == 7 else "every weekday" if self.days == DAYS[:5] else "every weekend" if self.days == DAYS[5:] else "on " + ", ".join(self.days)
            parts.append(f"{on} at {clock_words(datetime.strptime(self.time, '%H:%M'))}")
        return " and ".join(parts)


def key(text: str) -> str:
    return re.sub(r"\W+", " ", bare(text).lower()).strip()


class Book:
    def all(self) -> list[Routine]:
        found: list[Routine] = []
        for line in vault.read(vault.page(vault.ROUTINES)).splitlines():
            line = line.strip()
            if line.startswith("## "):
                found.append(Routine(line[3:].strip()))
            elif not found:
                continue
            elif match := re.match(r"say: *(.+)", line, re.I):
                found[-1].say = [w.strip() for w in match[1].split(",") if w.strip()]
            elif match := re.match(r"at: *(\d\d?:\d\d)(?: on (.+))?", line, re.I):
                found[-1].time = match[1].zfill(5)
                found[-1].days = [d for d in DAYS if d in (match[2] or "").lower()]
            elif match := re.match(r"[-*] (?:\[.\] )?(.+)", line):
                found[-1].steps.append(match[1].strip())
        return [r for r in found if r.steps]

    def write(self, routines: list[Routine]):
        pagefile.write(vault.page(vault.ROUTINES), "\n".join([TITLE, *(r.text() + "\n" for r in routines)]))

    def find(self, name: str) -> Routine | None:
        wanted = re.sub(r"\b(my|the|routine)\b", "", key(name)).split()
        for routine in self.all():
            if wanted and wanted in [re.sub(r"\b(my|the|routine)\b", "", key(n)).split() for n in (routine.name, *routine.say)]:
                return routine
        return next((r for r in self.all() if wanted and set(wanted) <= set(key(r.name).split())), None)

    def said(self, text: str) -> Routine | None:
        """The routine these words start, if they are nothing but its words."""
        words = key(text)
        return next((r for r in self.all() if words and any(words in (key(s), f"{key(s)} arcon") for s in r.say)), None)

    def text(self) -> str:
        """For hands.py."""
        lines = [f"- {r.name} ({r.when()}): {'; '.join(r.steps)}" for r in self.all()]
        return "Their routines:\n" + "\n".join(lines) if lines else ""


book = Book()


pagefile.card("Routines", ("make", "change", "delete", "add_steps", "remove_steps"), "does several things at a word or at a time")


class Routines(Skill):
    SHAPE = shape(do=str, name=str, say=[str], steps=[str], time=str, days=[str])

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Routines: {want['do']}")
        return await asyncio.to_thread(self._act, want), ""

    def _act(self, want: dict) -> str:
        routines, do = book.all(), want["do"]
        old = book.find(want["name"]) if want["name"] else None
        if do == "list":
            if old:
                return f"{old.name}, {old.when()}: {'; '.join(old.steps)}."
            if not routines:
                return "You have no routines yet. Say for example: when I say good night, pause the music and lock the PC."
            return f"You have {len(routines)} routine{'s' * (len(routines) != 1)}: " + "; ".join(f"{r.name}, {r.when()}" for r in routines[:8]) + "."
        steps = [s.strip(" .") for s in want["steps"] if s.strip(" .")]
        time = want["time"].zfill(5) if re.fullmatch(r"\d?\d:\d\d", want["time"]) else ""
        days = [d for d in DAYS if d in want["days"]]
        if do == "delete":
            if not old:
                return "I can't find that routine."
            skills.before(f"it was: {old.text()}".replace("\n", " / "))
            book.write([r for r in routines if r.name != old.name])
            return f"The routine {old.name} is gone."
        if do == "make":
            if not steps:
                raise ValueError("What should I do then?")
            name = want["name"].strip(" .") or (want["say"][0] if want["say"] else steps[0][:40])
            say = [s.strip(" .!?") for s in want["say"] if s.strip(" .!?")]
            if not say and not time:
                say = [name]
            new = Routine(name[:1].upper() + name[1:], steps, say, time, days)
            book.write([*(r for r in routines if r.name.lower() != new.name.lower()), new])
            if time:
                ran.did(new.name) if datetime.now().strftime("%H:%M") >= time else None  # from tomorrow on
            return f"Okay. {new.when()[:1].upper()}{new.when()[1:]}, I'll {self._told(steps)}."
        if not old:
            return "I can't find that routine."
        skills.before(f"it was: {old.text()}".replace("\n", " / "))
        if do == "add_steps":
            old.steps += [s for s in steps if s not in old.steps]
        elif do == "remove_steps":
            gone = {key(s) for s in steps}
            old.steps = [s for s in old.steps if key(s) not in gone and not any(set(g.split()) <= set(key(s).split()) for g in gone)]
        elif do == "change":
            old.steps, old.time, old.days = steps or old.steps, time or old.time, days or old.days
            old.say = [s.strip(" .!?") for s in want["say"] if s.strip(" .!?")] or old.say
        if not old.steps:
            raise ValueError(f"Then nothing is left of {old.name}. Should I delete it?")
        book.write([old if r.name == old.name else r for r in routines])
        return f"{old.name}, {old.when()}: {'; '.join(old.steps)}."

    def _told(self, steps: list[str]) -> str:
        told = [skills.to_you(s[:1].lower() + s[1:]) for s in steps]
        return told[0] if len(told) == 1 else f"{', '.join(told[:-1])} and {told[-1]}"


class Ran:
    """On which day each routine was last done by itself."""

    def __init__(self):
        try:
            self._days: dict[str, str] = json.loads(STATE.read_text("utf-8"))
        except (OSError, ValueError):
            self._days = {}

    def did(self, name: str):
        self._days[name] = f"{datetime.now():%Y-%m-%d}"
        STATE.write_text(json.dumps(self._days), "utf-8")

    def due(self, now: datetime) -> list[Routine]:
        found = []
        for routine in book.all():
            if not routine.time or routine.days and DAYS[now.weekday()] not in routine.days or self._days.get(routine.name) == f"{now:%Y-%m-%d}":
                continue
            hour, minute = map(int, routine.time.split(":"))
            at = now.replace(hour=min(hour, 23), minute=min(minute, 59), second=0, microsecond=0)
            if at <= now < at + LATE:
                found.append(routine)
        return found


ran = Ran()


def as_request(routine: Routine) -> str:
    """The steps as one message."""
    return ". ".join(s[:1].upper() + s[1:] for s in routine.steps) + "."


async def keep(here):
    """Runs as long as ARCON does. here: whether this ARCON does it, or the one on the server."""
    while True:
        await asyncio.sleep(15)
        try:
            for routine in ran.due(datetime.now()) if here() else []:
                ran.did(routine.name)
                logger.info("It is time for a routine")
                await rough.carry_out(as_request(routine), "")
        except Exception as e:
            logger.warning(f"Routines: {e!r}")
