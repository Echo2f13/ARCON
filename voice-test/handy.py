"""Small things that have to be exact, or really random: coins, dice, a stopwatch, days between dates."""

import json
import re
import random
import time
from datetime import date, datetime

from loguru import logger

import clock
import vault
from reminders import day_words, length_words
from skills import Skill, Turns, shape

WATCH = vault.STATE / "stopwatch.json"  # so that it runs on over a restart
_chance = random.SystemRandom()


def _watch() -> dict:
    try:
        return json.loads(WATCH.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def running() -> str:
    """For hands.py: that a stopwatch is running."""
    since = _watch().get("since")
    return f"A stopwatch has been running since {datetime.fromtimestamp(since):%H:%M}." if since else ""


def _keep(watch: dict):
    WATCH.write_text(json.dumps(watch), encoding="utf-8")


def exactly(seconds: float) -> str:
    """ "2 minutes and 5 seconds"; under a minute with tenths, as on a real stopwatch."""
    return f"{seconds:.1f} seconds" if seconds < 60 else length_words(round(seconds))


def later_year(day: date) -> date:
    """The same day of the year, the next time it comes."""
    today = date.today()
    for year in range(today.year, today.year + 9):
        try:
            if (next_one := day.replace(year=year)) >= today:
                return next_one
        except ValueError:  # 29 February
            continue
    return day


def between(day: date, today: date) -> str:
    days = (day - today).days
    if abs(days) <= 1:
        return {0: "today", 1: "tomorrow", -1: "yesterday"}[days]
    weeks = f", which is {abs(days) // 7} weeks{f' and {abs(days) % 7} day' + 's' * (abs(days) % 7 != 1) if days % 7 else ''}" if 14 <= abs(days) < 120 else ""
    years = f", more than {abs(days) // 365.25:.0f} years" if abs(days) > 800 else ""
    return f"in {days} days{weeks}" if days > 0 else f"{-days:,} days ago{weeks}{years}"


class Handy(Skill):
    SHAPE = shape(do=str, count=float, low=float, high=float, options=[str], date=str, to_date=str, what=str)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        logger.info(f"Handy: {do}")
        count = min(max(int(want["count"] or 1), 1), 20)
        if do == "coin":
            sides = [_chance.choice(("heads", "tails")) for _ in range(count)]
            return (f"{sides[0].capitalize()}." if count == 1 else f"{', '.join(sides)}. That's {sides.count('heads')} times heads."), ""
        if do == "dice":
            most = min(max(int(want["high"] or 6), 2), 1000)
            rolls = [_chance.randint(1, most) for _ in range(count)]
            return (f"{rolls[0]}." if count == 1 else f"{', '.join(map(str, rolls[:-1]))} and {rolls[-1]}. Together {sum(rolls)}."), ""
        if do == "number":
            low, high = sorted((int(want["low"] or 1), int(want["high"] or 100)))
            return f"{_chance.randint(low, high):,}.", ""
        if do == "choose":
            options = [str(o).strip() for o in want["options"] if str(o).strip()]
            return (f"{(pick := _chance.choice(options))[:1].upper()}{pick[1:]}." if options else "Between what?"), ""
        if do == "days":
            return self._days(want, turns[-1][1]), ""
        return self._stopwatch(do), ""

    def _days(self, want: dict, heard: str = "") -> str:
        try:
            day = date.fromisoformat(want["date"][:10])
            other = date.fromisoformat(want["to_date"][:10]) if want["to_date"] else None
        except ValueError:
            return "Which day do you mean?"
        what, today = re.sub(r"^(?:(?:how many|the|number of) )*(?:days|weeks|time)(?: left)? (?:until|till|to|before|since) ", "", want["what"].strip(" ."), flags=re.I), date.today()
        if len(what.split()) < 6 and re.search(r"\d", what) and re.search(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", what, re.I):
            what = ""  # only the date again
        if other and today in (day, other):  # between today and that day
            day, other = other if day == today else day, None
        if re.search(r"\b(until|till|to go|left|away)\b", heard, re.I):  # that is always the next one
            day, other = (other, None) if other and day == today else (day, other)
            if (other or day) < today:
                day, other = (day, later_year(other)) if other else (later_year(day), None)
        if other:
            apart = abs((other - day).days)
            return f"{apart:,} day{'s' * (apart != 1)} from {day:%A}, {day.day} {day:%B %Y} to {other:%A}, {other.day} {other:%B %Y}."
        verb = "was" if day < today else "is"
        name = f"{what[:1].upper()}{what[1:]} {verb} {between(day, today)}, on" if what else f"That {verb}"
        return f"{name} {day:%A}, {day.day} {day:%B %Y}{'' if what else f', {between(day, today)}'}."

    def _stopwatch(self, do: str) -> str:
        watch, now = _watch(), time.time()
        passed = watch.get("before", 0) + (now - watch["since"] if watch.get("since") else 0)
        if do == "stopwatch_start":
            if watch.get("since"):
                return f"It is running already: {exactly(passed)}."
            if watch.get("before") and now - watch.get("stopped", 0) < 3600:  # "go on"
                _keep(watch | {"since": now})
                return f"It goes on from {exactly(passed)}."
            _keep({"since": now, "before": 0, "laps": []})
            return "The stopwatch is running." + clock.with_me("stopwatch")
        if not watch:
            return "No stopwatch is running."
        if do == "stopwatch_lap" and watch.get("since"):
            laps = [*watch.get("laps", []), passed]
            _keep(watch | {"laps": laps})
            return f"Lap {len(laps)}: {exactly(passed - (laps[-2] if len(laps) > 1 else 0))}. {exactly(passed).capitalize()} in all."
        if do == "stopwatch_stop":
            if not watch.get("since"):
                return f"It has stopped already, at {exactly(passed)}."
            _keep({"since": None, "before": passed, "stopped": now, "laps": watch.get("laps", [])})
            laps = len(watch.get("laps", []))
            return f"Stopped at {exactly(passed)}." + (f" You had {laps} lap{'s' * (laps != 1)}." if laps else "")
        if do == "stopwatch_reset":
            WATCH.unlink(missing_ok=True)
            return "The stopwatch is at zero."
        return f"{exactly(passed).capitalize()}{'' if watch.get('since') else ', and it is stopped'}."
