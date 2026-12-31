"""Alarms ring in the phone's own Clock app, so they ring without ARCON, the home server or a network.

ARCON says "set" only when the phone has shown that the Clock app has the alarm. It keeps a list of what it set, because Android
tells other apps only which alarm comes next. The Clock app takes new alarms from others, but lets nobody else delete one.
"""

import json
import re
import time
from datetime import datetime, timedelta

from loguru import logger

import vault

STATE = vault.STATE / "alarms.json"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ABOUT = re.compile(r"\balarms?\b|\bwak(?:e|ing)\b|\b(?:get|getting) (?:me )?up\b", re.I)
NOT_SET = "The alarm is not set."


class OldApp(Exception):
    """The app on the phone is older than version 15 and knows no alarms. ARCON rings itself then, as it did before."""


def _load() -> list[dict]:
    try:
        return json.loads(STATE.read_text("utf-8"))
    except (OSError, ValueError):
        return []


def kept(now: datetime) -> list[dict]:
    """What ARCON put into the Clock app and has not rung yet. The user may have changed it there since."""
    return [a for a in _load() if a["days"] or datetime.fromisoformat(a["at"]) > now]


async def put(moment: datetime, days: list[str], what: str, words: str) -> str:
    """Set it in the phone's Clock app. What to say, which is only "set" if it is."""
    import phone  # which needs the skills, and they need the reminders

    name = "" if what == "to wake up" else re.sub(r"^(?:to|about|that) ", "", what)
    order = {"hour": moment.hour, "minute": moment.minute, "at": int(moment.timestamp() * 1000), "name": name[:60],
             "days": [(DAYS.index(d) + 1) % 7 + 1 for d in days]}  # Android counts from Sunday, which is 1
    try:
        done = await phone.link.do("alarm", wait=12, **order)
    except phone.Gone as e:
        logger.warning(f"The alarm did not reach the phone: {e}")
        if str(e) == "unknown":
            raise OldApp from e
        if str(e) == "no answer":
            return "Your phone didn't answer, so I don't know whether the alarm is set. Please look in its Clock app."
        return f"{NOT_SET} I can't reach your phone right now. Please set it in its Clock app, or ask me again when it is connected."
    if done.get("none"):
        return f"{NOT_SET} Your phone's Clock app didn't take it."
    now = datetime.now()
    mine = {"at": moment.isoformat(), "days": days, "what": what, "words": words}
    try:
        STATE.write_text(json.dumps([a for a in kept(now) if (a["at"], a["days"]) != (mine["at"], days)] + [mine]), "utf-8")
    except OSError as e:
        logger.warning(f"Could not keep the list of alarms: {e!r}")
    logger.info(f"Alarm handed to the phone's Clock app: {words}, {'seen there' if done.get('sure') else 'not seen'}")
    if done.get("sure"):
        return f"Alarm set in your phone's Clock app, {words}."
    return f"I gave your phone's Clock app an alarm, {words}, but I can't see whether it took it, because something else comes first. Please have a look there."


async def show(why: str) -> str:
    """The Clock app's own list, where the user does what ARCON cannot."""
    import phone

    try:
        done = await phone.link.do("start", wait=8, action="android.intent.action.SHOW_ALARMS")
    except phone.Gone:
        done = {"none": True}
    return why + (" I couldn't open it on your phone, so please do that yourself." if done.get("none") else " I've opened it on your phone.")


def told(now: datetime) -> str:
    """What to say about the alarms there are."""
    from reminders import clock_words, day_words

    there = kept(now)
    if not there:
        return "I haven't set any alarm in your phone's Clock app. I can't see the ones you set there yourself."
    one = [a["words"] if a["days"] else f"{day_words((t := datetime.fromisoformat(a['at'])).date(), now)} at {clock_words(t)}" for a in there]
    return f"In your phone's Clock app I set: {'; '.join(one)}. If you changed something there, I can't see that."


# -- "tomorrow", said after midnight ----------------------------------------------------------------------------------

_asked = -1e9


def which_day(heard: str, now: datetime) -> str:
    """At a quarter to two at night, "tomorrow" is mostly the day that has begun already. The question to ask, or ""."""
    global _asked
    if now.hour >= 4 or not re.search(r"\btomorrow\b", heard, re.I) or re.search(r"\btoday\b|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", heard, re.I):
        return ""
    if time.monotonic() - _asked < 120:  # this is the answer
        return ""
    _asked = time.monotonic()
    return f"It's past midnight. Do you mean today, {now:%A}, or tomorrow, {now + timedelta(1):%A}?"


_said: dict[str, str] = {}  # on which day it was last said about a timer or the stopwatch


def with_me(what: str) -> str:
    """The first time each day: that this one runs in ARCON, so nobody looks for it in the Clock app."""
    today = f"{datetime.now():%Y-%m-%d}"
    if _said.get(what) == today:
        return ""
    _said[what] = today
    return " It runs here with me, not in the Clock app."
