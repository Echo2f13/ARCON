"""Keeping count: glasses of water, coffees, money spent, weight, push-ups, whatever they want to follow.

It is a page in the user's vault, one line for each entry, so it can be read and corrected by hand:

    - 2026-12-26 09:15 | water | 1 glass
    - 2026-12-26 13:40 | spending | 250 rupees | lunch
    - 2026-12-26 07:05 | weight | 72.5 kilos
"""

import asyncio
import re
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from loguru import logger

import calc
import pagefile
import skills
import vault
from reminders import clock_words, day_words
from skills import Skill, Turns, shape

TITLE = "# Counts\n\nWhat ARCON keeps count of. One line for each entry; you can change them here.\n\n"
LINE = re.compile(r"[-*] (?P<at>\d{4}-\d\d-\d\d \d\d:\d\d) \| (?P<name>[^|]+?) \| (?P<amount>-?\d+(?:\.\d+)?)(?: (?P<unit>[^|]+?))?(?: \| (?P<note>.+?))?\s*$")
MEASURED = re.compile(r"\b(weight|height|temperature|blood|sugar|pressure|heart rate|pulse|score|balance|mileage|odometer|level|body fat|waist)\b", re.I)  # the last one counts, not the sum
SPANS = ("today", "yesterday", "week", "last week", "month", "last month", "year", "ever")


@dataclass(frozen=True)
class Entry:
    at: datetime
    name: str
    amount: float
    unit: str = ""
    note: str = ""

    def line(self) -> str:
        return " | ".join(filter(None, [f"- {self.at:%Y-%m-%d %H:%M}", self.name, f"{self.amount:g} {self.unit}".strip(), self.note]))


def entries() -> list[Entry]:
    found = []
    for line in vault.read(vault.page(vault.COUNTS)).splitlines():
        if match := LINE.match(line.strip()):
            try:
                found.append(Entry(datetime.strptime(match["at"], "%Y-%m-%d %H:%M"), match["name"].strip().lower(), float(match["amount"]), match["unit"] or "", match["note"] or ""))
            except ValueError:
                continue
    return sorted(found, key=lambda e: e.at)


def names() -> str:
    """For hands.py: what is counted already."""
    count = Counter(e.name for e in entries() if e.at > datetime.now() - timedelta(days=120))
    units = {e.name: e.unit for e in entries()}
    return "ARCON keeps count of: " + ", ".join(f"{n} ({units[n]})" if units[n] else n for n, _ in count.most_common(12)) if count else ""


def span(name: str, now: datetime) -> tuple[date, date, str]:
    """(first day, last day, how to say it)"""
    today = now.date()
    monday, first = today - timedelta(days=today.weekday()), today.replace(day=1)
    before = first - timedelta(days=1)
    return {
        "yesterday": (today - timedelta(days=1), today - timedelta(days=1), "yesterday"), "week": (monday, today, "this week"), "last week": (monday - timedelta(days=7), monday - timedelta(days=1), "last week"),
        "month": (first, today, "this month"), "last month": (before.replace(day=1), before, "last month"), "year": (today.replace(month=1, day=1), today, "this year"), "ever": (date(2000, 1, 1), today, "so far"),
    }.get(name, (today, today, "today"))  # fmt: skip


MANY = {"foot": "feet", "inch": "inches", "calorie": "calories", "time": "times", "km": "km", "kg": "kg", "ml": "ml"}
ONE = {many: one for one, many in MANY.items()}


def single(unit: str) -> str:
    """ "glasses" and "glass" are one unit."""
    if unit in MANY or unit in ONE:
        return ONE.get(unit, unit)
    if re.search(r"(ss|sh|ch|x)es$", unit):
        return unit[:-2]
    return unit[:-3] + "y" if re.search(r"[^aeiou]ies$", unit) else unit[:-1] if re.search(r"[^s]s$", unit) else unit


def much(amount: float, unit: str) -> str:
    """ "3 glasses", "1 glass" """
    unit = single(unit)
    if unit and abs(amount) != 1 and re.fullmatch(r"[a-z-]+", unit):
        unit = MANY.get(unit) or (unit + "es" if re.search(r"(s|sh|ch|x)$", unit) else unit[:-1] + "ies" if re.search(r"[^aeiou]y$", unit) else unit + "s")
    return f"{calc.spoken(amount)} {unit}".strip()


pagefile.card("Counts", ("log", "undo", "correct"), "keeps count of things")


class Counts(Skill):
    SHAPE = shape(do=str, name=str, amount=float, unit=str, note=str, span=str)

    _logged = ("", 0.0)  # what was counted last, and when: two in one message are told as one

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Counts: {want['do']}")
        if re.fullmatch(r"\W*(for |just |right )?(today|now|this morning|tonight)\W*", want["note"], re.I):
            want["note"] = ""  # that is when, not what for
        if want["do"] == "undo" and not want["amount"] and re.search(r"\b(second|third|fourth|last|one of)\b", turns[-1][1], re.I):
            want["amount"] = 1  # "the second coffee was a tea" is one of them
        if want["do"] == "undo" and not want["name"]:
            want["name"] = self._meant(turns[-1][1])
        return await asyncio.to_thread(self._act, want), ""

    def _meant(self, words: str) -> str:
        """Which of the counted things the user speaks of, if one."""
        said = {single(w) for w in re.findall(r"[a-z-]+", words.lower())}
        fits = [n for n in dict.fromkeys(e.name for e in entries()) if said & {single(w) for w in n.split()}]
        return fits[0] if len(fits) == 1 else ""

    def _same(self, name: str, among: list[Entry]) -> str:
        """The name it has on the page: "waters" and "water" are one thing."""
        name = re.sub(r"\s+", " ", name.strip(" .").lower())
        known = dict.fromkeys(e.name for e in among)
        return next((k for k in known if k == name or single(k) == single(name)), name)

    def _append(self, entry: Entry):
        text = (vault.read(vault.page(vault.COUNTS)) or TITLE).rstrip()
        pagefile.write(vault.page(vault.COUNTS), text + ("\n" if LINE.match(text.splitlines()[-1]) else "\n\n") + entry.line() + "\n")

    def _change(self, old: Entry, new: Entry | None):
        """Put another entry in the place of one on the page, or none."""
        lines = vault.read(vault.page(vault.COUNTS)).splitlines()
        for n in range(len(lines) - 1, -1, -1):
            match = LINE.match(lines[n].strip())
            if match and match["name"].strip().lower() == old.name and match["at"] == f"{old.at:%Y-%m-%d %H:%M}" and float(match["amount"]) == old.amount and (match["note"] or "") == old.note:
                skills.before(f"it was: {lines[n][2:]}")
                lines[n : n + 1] = [new.line()] if new else []
                break
        pagefile.write(vault.page(vault.COUNTS), "\n".join(lines) + "\n")

    def _act(self, want: dict) -> str:
        do, now, all_ = want["do"], datetime.now(), entries()
        name = self._same(want["name"], all_) if want["name"] else ""
        if do == "log":
            if not name:
                raise ValueError("What should I count?")
            known = next((e for e in reversed(all_) if e.name == name), None)
            unit = single(want["unit"].strip(" .").lower()) or (known.unit if known else "")
            entry = Entry(now, name, want["amount"] or 1.0, unit, " ".join(want["note"].replace("|", " ").split()))
            self._append(entry)
            skills.before("count undo takes this entry out again")
            if MEASURED.search(name):
                old = f", {much(abs(round(entry.amount - known.amount, 2)), unit)} {'more' if entry.amount > known.amount else 'less'} than {day_words(known.at.date(), now).removeprefix('on ')}" if known and known.amount != entry.amount and known.unit == unit else ""
                return f"Noted: {much(entry.amount, unit)}{old}."
            total = sum(e.amount for e in [*all_, entry] if e.name == name and e.at.date() == now.date() and e.unit == unit)
            again = self._logged[0] == name and time.monotonic() - self._logged[1] < 4
            self._logged = (name, time.monotonic())
            return f"Together {much(total, unit)}." if again else f"Noted. {self._say(total, unit, name)} today."
        if do == "undo":
            mine = [e for e in all_ if not name or e.name == name]
            if want["note"] and (named := [e for e in mine if want["note"].lower() in e.note.lower()]):
                mine = named
            if not mine:
                return "There is nothing to take out."
            if 0 < want["amount"] < mine[-1].amount and not mine[-1].note and not MEASURED.search(mine[-1].name):
                self._change(mine[-1], replace(mine[-1], amount=round(mine[-1].amount - want["amount"], 2)))
                mine[-1] = replace(mine[-1], amount=want["amount"])
            else:
                self._change(mine[-1], None)
            left = sum(e.amount for e in all_ if e.name == mine[-1].name and e.at.date() == now.date() and e.unit == mine[-1].unit) - mine[-1].amount
            rest = f" That leaves {much(round(left, 2), mine[-1].unit)} today." if left > 0 and not MEASURED.search(mine[-1].name) else ""
            return f"Taken out: {mine[-1].name}, {much(mine[-1].amount, mine[-1].unit)}.{rest}"
        if do == "correct":
            mine = [e for e in all_ if e.name == name] if name else all_[-1:]
            if not mine:
                return f"I have nothing about {name} yet." if name else "There is nothing to correct."
            last, right = mine[-1], want["amount"]
            one = next((e for e in reversed(mine) if want["note"] and want["note"].lower() in e.note.lower() and e.at.date() == now.date()), None)
            if one:  # "no, lunch was 280"
                self._change(one, replace(one, amount=right))
                total = sum(e.amount for e in mine if e.at.date() == now.date() and e.unit == one.unit) - one.amount + right
                return f"Corrected: {much(right, one.unit)} for {one.note}. Together {much(round(total, 2), one.unit)} today."
            if MEASURED.search(last.name):
                self._change(last, replace(last, amount=right))
                return f"Corrected: {much(right, last.unit)}."
            todays = [e for e in mine if e.at.date() == now.date() and e.unit == last.unit]
            wrong = sum(e.amount for e in todays) - right
            if not todays or wrong < 0 and not last.note:  # one more of the same can be taken out again later
                self._append(Entry(now, last.name, round(-wrong, 2) if todays else right, last.unit))
                wrong = 0
            while todays and abs(wrong) > 1e-9:  # the newest entries give way first
                entry = todays.pop()
                left = entry.amount - wrong
                self._change(entry, replace(entry, amount=round(left, 2)) if left > 0 else None)
                wrong = 0 if left >= 0 else -left
            return f"Corrected. {self._say(right, last.unit, last.name)} today."
        if do == "list" or not name:
            if not all_:
                return "I don't keep count of anything yet. Say for example: I drank a glass of water."
            return f"I keep count of {', '.join(dict.fromkeys(e.name for e in reversed(all_)))}."
        mine = [e for e in all_ if e.name == name]
        if not mine:
            return f"I have nothing about {name} yet."
        if MEASURED.search(name) and want["span"] in ("", "today", "ever"):
            last = mine[-1]
            first = next((e for e in mine if e.at.date() >= now.date() - timedelta(days=31)), last)
            change = f" That's {much(abs(round(last.amount - first.amount, 2)), last.unit)} {'more' if last.amount > first.amount else 'less'} than {day_words(first.at.date(), now)}." if first is not last and first.amount != last.amount else ""
            return f"{much(last.amount, last.unit)}, {day_words(last.at.date(), now)} at {clock_words(last.at)}.{change}"
        begin, end, when = span(want["span"], now)
        fits = [e for e in mine if begin <= e.at.date() <= end and (not want["note"] or want["note"].lower() in e.note.lower())]
        if MEASURED.search(name) and fits:
            return f"{when[:1].upper()}{when[1:]} it went from {much(fits[0].amount, fits[0].unit)} to {much(fits[-1].amount, fits[-1].unit)}."
        if not fits:
            return f"None {when}. The last was {day_words(mine[-1].at.date(), now)}."
        by_unit: dict[str, float] = Counter()
        for e in fits:
            by_unit[e.unit] += e.amount
        say = f"{' and '.join(self._say(total, unit, name) for unit, total in by_unit.items())} {when}"
        days = (end - begin).days + 1
        if days > 2 and len(by_unit) == 1 and want["span"] != "ever" and len({e.at.date() for e in fits}) > 1:
            say += f", about {much(round(next(iter(by_unit.values())) / days, 1), next(iter(by_unit)))} a day"
        notes: dict[str, float] = Counter()
        for e in fits:
            if e.note:
                notes[e.note.lower()] += e.amount
        if len(notes) > 1:
            say += ". Most of it: " + ", ".join(f"{calc.spoken(a)} for {n}" for n, a in notes.most_common(3))
        return f"{say}."

    def _say(self, total: float, unit: str, name: str) -> str:
        return f"{much(total, unit)} of {name}" if unit and not re.search(r"spen|expens|cost|earn|income|sav|run|walk|ride|sleep|steps?", name) else f"{much(total, unit)} {name}" if not unit else f"{name[:1].upper()}{name[1:]}: {much(total, unit)}"
