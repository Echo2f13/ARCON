"""What ARCON does while the phone is locked: what is fine for whoever holds it, and nothing about the user.

A light, music, the volume, a timer, the weather, a question about the world: at once. Notes, messages, files, e-mails, the calendar,
the PC and everything ARCON remembers: only once the phone is unlocked; then it is done without being asked again. Also what
would hide a stolen phone needs that: airplane mode on, location or mobile data off.
"""

import re
from datetime import datetime, timedelta

from loguru import logger

import glance
import hands
import phone_hands
import reminder_words
import skills
from hands import Step
from lookup import ask_local
from phone_does import Needs
from tasks import Crew, look_up

ANYBODY = {"search", "weather", "calculate", "handy", "translate"}
# Of the tools about a device, what is harmless on the phone itself.
HERE = {
    "music": {"play", "pause", "resume", "next", "previous", "volume", "louder", "quieter", "mute", "unmute", "what", "level", "restart", "jump", "shuffle", "repeat"},
    "pc": {"battery", "brightness", "brighter", "dimmer", "bluetooth", "wifi", "heat", "uptime", "lock", "sleep"},
    "phone": {"torch_on", "torch_off", "silent", "vibrate", "sound_on", "dnd_on", "dnd_off", "find", "stop_ringing", "home", "camera", "selfie", "video", "shazam"},
    "settings": {"dark", "light", "screen_off", "screen_after", "switch"},
    "apps": {"open"},
    "browse": {"google", ""},
}
HIDES_IT = {("airplane mode", "on"), ("location", "off"), ("mobile data", "off")}
# A question about themselves is one about the user.
THEIRS = re.compile(r"\b(?:my|mine|me|i|i'm|i've|i'd|we|our|us|remember|earlier|yesterday|last time)\b", re.I)
SAY = "Unlock your phone for that, please."


def fine(tool: str, want: dict) -> bool:
    """Whether a step may be done for whoever holds the phone. That it is about the phone, and not the PC, is checked by the caller."""
    do = str(want.get("do") or "")
    if tool in ANYBODY or tool == "remind" and do == "add":
        return True
    if tool not in HERE or do not in HERE[tool]:
        return False
    if tool == "settings" and do == "switch":
        name = phone_hands.switch_named(want.get("name") or "")[0]
        return (name, want.get("switch")) not in HIDES_IT
    return True


def ability_fine(want: dict) -> bool:
    """The same for a plain request, which already has the form of an ability."""
    tool = {"Music": "music", "Computer": "pc", "Phone": "phone", "Settings": "settings", "Apps": "apps"}.get(want.get("ability", "Music"), "")
    return bool(tool) and fine(tool, want)


ANSWER = """\
You are ARCON, a voice assistant with the manner of a polite British butler. The phone you speak from is locked, so you do not know who is asking, and you know nothing about the owner.
Answer what is asked in one or two short spoken sentences, without lists or formatting. Never claim to have done, opened or changed anything.
If it needs anything about the owner of the phone, their things, plans, messages, or earlier talks, reply with the one word UNLOCK."""


async def talk(text: str) -> str:
    """An answer from general knowledge, or "" if that needs the phone unlocked."""
    if THEIRS.search(text) and not re.search(r"\b(?:tell|give|show|sing|read) me\b|\bcan i\b|\bhow do i\b|\bshould i\b", text, re.I):
        return ""
    try:
        said = await ask_local([{"role": "system", "content": ANSWER}, {"role": "user", "content": text}], 5, 110, None, only_talk=True)
    except Exception as e:
        logger.warning(f"No answer for the locked phone: {e!r}")
        return "I can't think that through just now. Please ask me again in a moment."
    said = " ".join(re.sub(r"[*_#`]", "", said).split())
    return "" if re.search(r"\bUNLOCK\b", said) else said


PUT = """\
You are ARCON, a voice assistant with the manner of a polite British butler. Answer the question in one or two short spoken sentences, only from the facts given.
No lists, no links, no formatting. If the facts do not answer it, say so."""


async def put(text: str, facts: str) -> str:
    """What was found on the web, said in a sentence."""
    try:
        said = await ask_local([{"role": "system", "content": PUT}, {"role": "user", "content": f"The facts:\n{facts[:6000]}\n\nThe question: {text}"}], 5, 130, None, only_talk=True)
        return " ".join(re.sub(r"[*_#`]", "", said).split())
    except Exception as e:
        logger.warning(f"Nobody could put the facts into words: {e!r}")
        return "I found something, but I can't put it into words just now."


WEATHER = re.compile(r"\b(?:weather|rain(?:ing|y)?|umbrella|sunny|forecast|how (?:hot|cold|warm) (?:is it|will it be))\b", re.I)
CITY = re.compile(r"\bin ((?:[A-Z][\w'-]+ ?)+)")
TIMER = re.compile(r"(?:(?:can you |could you |please )*(?:set|start|put on|make|give me|run) (?:me )?)?(?:an? |the )?(?:(?P<a>.*\d.*|.*\b(?:minutes?|hours?|seconds?)\b.*?)[- ]timer|timer (?:for |of |to )?(?P<b>.+?))(?: please)?", re.I)
CLOCK = re.compile(r"(?P<h>\d{1,2})(?:[:. ](?P<m>\d\d))?(?: ?o'?clock)? ?(?:(?P<half>[ap])\.? ?m\.?)?", re.I)
ALARM = re.compile(r"(?:can you |could you |please )*(?:(?:set|put|make) (?:me )?(?:an? |the |my )?alarm|wake me(?: up)?) (?:for|at) (?P<at>[^,]*?)(?P<day> tomorrow| today)?(?: morning| in the morning)?(?: please)?", re.I)


def by_heart(text: str, now: datetime) -> Step | None:
    """The weather, a timer and an alarm: what a locked phone is asked most. It works while the cloud model says no."""
    said = " ".join(text.split()).strip(" .!?")
    if re.search(r"\b(?:and|then|also)\b(?! a half\b| a quarter\b)", said, re.I) and not re.search(r"\d+ (?:minutes?|hours?) and \d+ (?:minutes?|seconds?)", said):
        return None
    if m := TIMER.fullmatch(said):
        seconds = reminder_words.seconds_in(reminder_words.digits(m["a"] or m["b"]))
        return Step("remind", {"do": "add", "kind": "timer", "minutes": seconds / 60, "what": ""}, text) if seconds else None
    if m := ALARM.fullmatch(said):
        if not (at := CLOCK.fullmatch(reminder_words.digits(m["at"]).strip())) or int(at["h"]) > 23 or int(at["m"] or 0) > 59:
            return None
        hour, half, tomorrow = int(at["h"]), (at["half"] or "").lower(), (m["day"] or "").strip().lower() == "tomorrow"
        if half and not 0 < hour < 13:
            return None
        if half:
            hour = hour % 12 + 12 * (half == "p")
        when = now.replace(hour=hour, minute=int(at["m"] or 0), second=0, microsecond=0)
        if not half and 0 < hour < 12 and not tomorrow and "morning" not in said.lower() and not said.lower().startswith("wake") and when <= now < when + timedelta(hours=12):
            when += timedelta(hours=12)  # "an alarm for 5", said at two in the afternoon
        if tomorrow or when <= now:
            when += timedelta(days=1)
        return Step("remind", {"do": "add", "kind": "alarm", "what": "", "date": f"{when:%Y-%m-%d}", "time": f"{when:%H:%M}"}, text)
    if WEATHER.search(said) and len(said.split()) < 13:
        city = CITY.search(said)
        return Step("weather", {"city": city[1].strip()} if city else {}, text)
    return None


EMERGENCY = re.compile(r"\b(?:call|dial|ring|phone)\b.{0,20}\b(?:112|911|999|100|101|102|108|the (?:police|ambulance|fire (?:brigade|department|service))|an ambulance|emergency|police)\b", re.I)
WHO = re.compile(r"\b(?:who|whose|what)\b.{0,30}\b(?:owns?|owner|phone is this|user|belongs?)\b", re.I)


class Locked:
    """What has been said since the phone was locked. The talk before that is the user's, and is not used."""

    def __init__(self):
        self.on = False
        self.turns: list[tuple[str, str]] = []
        self.heard: set[str] = set()  # everything said while it was locked: the memory does not learn from it

    def set(self, on: bool):
        if on != self.on:
            self.on, self.turns = on, []

    async def answer(self, text: str, crew: Crew, home: str) -> tuple[str, str]:
        """(what to say, what has to wait until the phone is unlocked)."""
        self.heard.add(text)
        self.turns = [*self.turns[-6:], ("user", text)]
        say, waits = await self._answer(text, crew, home)
        if waits:
            say = f"{say} {SAY}".strip()
        self.turns.append(("assistant", say))
        return say, waits

    async def _answer(self, text: str, crew: Crew, home: str) -> tuple[str, str]:
        phone = crew.phone
        if EMERGENCY.search(text):
            return "Tap Emergency on the lock screen. That works without unlocking the phone.", ""
        if WHO.search(text):
            return "", text
        if want := phone.plain(text):
            if not ability_fine(want):
                return "", text
            with skills.seeing_before() as was:
                try:
                    say, _ = await phone.act(want, self.turns)
                except Needs:
                    return "", text
            hands.journal.add(f"{want.get('ability', 'Music').lower()} {want['do']}: {say} (on the phone)" + (f" [before: {'; '.join(was)}]" if was else ""), text)
            return ("", text) if phone.question else (say or "Done.", "")
        at_a_glance = glance.Glance(lambda: home)
        if (want := at_a_glance.plain(text)) and not glance.elsewhere(self.turns):
            return await at_a_glance.answer(want), ""
        known = by_heart(text, datetime.now())
        try:
            steps = [known] if known else await hands.plan(self.turns, hands.about_now([], [], home, device="phone", strange=True), patience=6)
        except Exception as e:
            logger.warning(f"No plan for the locked phone: {e!r}")
            steps = [Step("talk", {}, text)]
        said, waits = [], []
        for step in steps:
            wish = step.wish or text
            if step.tool in ("talk", "ask"):
                say = await talk(step.want.get("about") or (text if len(steps) == 1 else wish))
            elif not fine(step.tool, step.want):
                say = ""
            elif step.tool in ("search", "weather"):
                say = await put(wish, await look_up(step, home))
            elif step.tool in HERE and not phone.takes(*hands.form(step), text, step.wish):
                say = ""  # it is about the PC
            else:
                done = await crew.use(step, self.turns, [])
                say = "" if done.private or done.asks else done.say or done.note and await put(wish, done.note)
            if say:
                said.append(say)
            else:
                waits.append(wish)
        crew.dropped()  # no question stays open for whoever speaks next
        return " ".join(said), text if waits and not said else ". ".join(waits)
