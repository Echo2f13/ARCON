"""New messages, told by ARCON itself in a talk or while the user wears earphones: only from the apps they chose, and only who wrote.

"Announce my WhatsApp messages" chooses an app. At the next pause ARCON says "WhatsApp: a message from Divya. Shall I read it?", and
reads it only after a yes. Codes, banks, payments and password programs are never announced and never read aloud, chosen or not.
What is in a message stays on the user's machines; what was announced is kept only as a number, until ARCON restarts.
"""

import asyncio
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from loguru import logger

import vault

STATE = Path(os.environ.get("ARCON_ANNOUNCE") or vault.STATE / "announce.json")
EVERY = 4  # seconds between two looks
SECRET_APP = re.compile(r"\b(\w*bank\w*|hdfc|icici|sbi|yono|axis|kotak|idfc|paytm|phonepe|gpay|google pay|bhim|upi|super\.?money|cred|paypal|wallet|zerodha|groww|upstox|authenticator|authy|bitwarden|1password|lastpass|keepass\w*|password\w*|digilocker|health\w*|clinic|hospital)\b", re.I)
SECRET_TEXT = re.compile(
    r"\b(otp|one[- ]time|verification|verify|security code|passcode|password|log[- ]?in code|sign[- ]?in code|2fa|cvv|pin)\b|\bcode\b\D{0,25}\d{3,8}\b|\b\d{4,8}\b\D{0,25}\bcode\b|\bG-\d{5,6}\b"
    r"|\ba/?c\b.{0,20}\d|\b(?:debited|credited|withdrawn)\b|\b(?:rs\.?|inr|\u20b9)\s?[\d,]+.{0,30}\b(?:spent|paid|sent|received|due|debit|credit)|\b(?:account|card) (?:ending|no|number)\b",
    re.I,
)
SHALL = re.compile(r"(?P<app>[^:.?!]{2,40}): (?:a|\d+) (?:new )?messages?(?:, from| from) (?P<name>[^?]+?)\. Shall I read (?:it|them)\?\s*$")
YES = re.compile(r"\W*(?:yes|yeah|yep|sure|please|please do|(?:yes|sure|okay),? please|go ahead|read (?:it|them)(?: out)?|yes,? read (?:it|them)(?: out)?(?: please)?|okay|ok|what does (?:it|he|she) say)\W*", re.I)
NO = re.compile(r"\W*(?:no|nope|no thanks?|no thank you|not now|later|leave it|don't|skip (?:it|them))\W*", re.I)

ears = False  # whether they wear earphones, as far as Windows knows


def secret(app: str, title: str, text: str) -> bool:
    return bool(SECRET_APP.search(app) or SECRET_APP.search(title) or SECRET_TEXT.search(f"{title} {text}"))


def chosen() -> list[str]:
    try:
        return json.loads(STATE.read_text("utf-8"))["apps"]
    except (OSError, ValueError, KeyError):
        return []


def choose(names: list[str]):
    STATE.write_text(json.dumps({"apps": names}, ensure_ascii=False), "utf-8")


def on(app: str) -> str:
    """ "Announce my WhatsApp messages." """
    if SECRET_APP.search(app):
        return f"I don't announce anything from {app}. That stays private."
    if app.lower() not in map(str.lower, chosen()):
        choose([*chosen(), app])
    return f"Okay. When we talk or you wear earphones, I'll say who writes to you on {app}, and ask before I read it."


def off(app: str) -> str:
    left = [a for a in chosen() if app and a.lower() != app.lower()]
    if len(left) == len(chosen()):
        return f"I don't announce {app or 'any messages'} anyway."
    choose(left)
    return f"Okay, nothing from {app} any more." if app else "Okay, I won't announce messages any more."


def which() -> str:
    names = chosen()
    return f"I announce new messages from {' and '.join([', '.join(names[:-1]), names[-1]] if len(names) > 1 else names)}." if names else "None so far. Say, for example: announce my WhatsApp messages."


def sentence(app: str, names: list[str]) -> str:
    """Who wrote, never what."""
    people = list(dict.fromkeys(names))
    if len(names) == 1:
        return f"{app}: a message from {people[0]}. Shall I read it?"
    listed = people[0] if len(people) == 1 else f"{', '.join(people[:3][:-1])} and {people[:3][-1]}" if len(people) < 4 else f"{people[0]}, {people[1]} and {len(people) - 2} others"
    return f"{app}: {len(names)} messages from {listed}. Shall I read them?"


def answer(turns: list[tuple[str, str]]) -> dict | None:
    """What to do after "Shall I read it?": {"read": name, "app": ...}, {"read": ""} for a no, or None if this is about something else."""
    if len(turns) < 2 or turns[-2][0] != "assistant" or not (asked := SHALL.search(turns[-2][1])):
        return None
    if NO.fullmatch(turns[-1][1]):
        return {"read": "", "app": ""}
    if not YES.fullmatch(turns[-1][1]):
        return None
    return {"read": asked["app"].strip().rsplit("\n", 1)[-1] if re.search(r" and |,", asked["name"]) else asked["name"].strip(), "app": asked["app"].strip()}


class Watch:
    def __init__(self):
        self._seen: set[int] | None = None

    def news(self, alerts: list, now: datetime | None = None) -> list[str]:
        """What to say about the ones that are new since the last look."""
        ids = {a.id for a in alerts}
        first, new = self._seen is None, [a for a in alerts if a.id not in (self._seen or set())]
        self._seen = (self._seen or set()) | ids
        if len(self._seen) > 4000:
            self._seen = ids
        if first:
            return []
        apps, recent = {a.lower(): a for a in chosen()}, (now or datetime.now()) - timedelta(minutes=2)
        by_app: dict[str, list[str]] = {}
        for a in sorted(new, key=lambda a: a.at):
            name = next((shown for low, shown in apps.items() if low in a.app.lower()), "")
            if name and a.at > recent and a.title and not secret(a.app, a.title, a.text):
                by_app.setdefault(name, []).append(re.sub(r"\s*\(\d+ (?:new )?messages?\)|[?.!:]", "", a.title).strip()[:40] or "somebody")
        return [sentence(app, names) for app, names in by_app.items()]

    async def keep(self, everything, earphones, tell):
        """Runs on the PC. Without a chosen app it looks at nothing."""
        global ears
        looks = 0
        while True:
            await asyncio.sleep(EVERY)
            if not chosen():
                self._seen = None
                continue
            try:
                if looks % 5 == 0:
                    ears = await earphones()
                looks += 1
                for text in self.news(await asyncio.to_thread(everything)):
                    await tell(text)
            except Exception as e:
                logger.debug(f"Could not look for new messages: {type(e).__name__}")
                await asyncio.sleep(30)


watch = Watch()
