"""Decides whether what was heard is meant for ARCON, and for ARCON on this device.

"Hey ARCON" is the phone and "Okay ARCON" the PC: a call leaves the other device's name alone if that device is there to
answer. If it is not (the phone is off, or the PC), the one that hears it answers. Only "ARCON" is whoever hears it in a call.

Three ways to listen: "open" answers everything (as before), "name" answers when it hears its name and
for a short while after, and asleep it hears nothing but its name. While music comes out of the
speakers, or another program such as Discord or a game uses the microphone, "open" works like "name",
so ARCON answers neither the singer nor your friends.

No extra wake word program is needed: Whisper runs on this PC anyway. What is not meant for ARCON is
dropped at once: it is not shown, not kept, and never sent anywhere.
"""

import asyncio
import json
import re
import time
import winreg
from collections.abc import Callable
from pathlib import Path

from loguru import logger

from sounds import closest

import music
from skills import REQUEST, Skill, Turns, bare, on_com

STATE = Path(__file__).resolve().parent / "brain" / "state" / "attention.json"
FOLLOW = 25.0  # seconds after an answer in which the name is not needed
# How Whisper writes the name. "Argon" and "icon" are not here: people do say those.
NAME = r"(?:ar[ck]h?[aeio]ns?|arc on|ar con|r[- ]?con|our con(?= ?[,.!?]|$))"
CALL = r"(?:hey|hi|hello|he|ok|okay|yo|oh|so|and|um|uh|please|wake up|listen|good (?:morning|afternoon|evening|night))"
FIRST = re.compile(rf"\W*(?:{CALL}\W+){{0,3}}{NAME}\b\W*", re.I)
LAST = re.compile(rf"[\s,]+(?:{CALL}\W+)?{NAME}\W*$", re.I)
# What stands right before the name decides: "okay, hey ARCON" is the phone. Whisper also writes "he" and "hay" for "hey".
THE_PHONES = re.compile(rf"\b(?:hey|hay|he)\W{{0,3}}{NAME}\b", re.I)
THE_PCS = re.compile(rf"\b(?:ok|okay|o\W?k\W?)\W{{0,3}}{NAME}\b", re.I)


def called(text: str) -> str | None:
    """What was said to ARCON, or None if its name was not used to call it. "" if only its name."""
    parts = re.findall(r"[^.?!]+[.?!]*\s*", text) or [text]
    for i, part in enumerate(parts):
        if match := FIRST.match(part):
            # "ARCON is a project of mine" is about it, "ARCON, is it raining?" is for it.
            if re.match(r"[^,.!?]*[a-z] (is|was|has|had|will|does|did|isn't|wasn't|doesn't|won't|and i)\b(?! (it|the|there|this|that|my|i|we|you|he|she|they|any|anyone|today|tomorrow)\b)", part[match.start() : match.end()] + part[match.end() :], re.I) and not re.search(r"[,.!?]", part[match.start() : match.end()].strip()):
                continue
            hello = re.match(r"\W*good (morning|afternoon|evening|night)", part, re.I)
            rest = (part[match.end() :] + "".join(parts[i + 1 :])).strip()
            return (hello[0].strip() + ". " + rest).strip() if hello else rest[:1].upper() + rest[1:]
        if len(part.split()) > 1 and (match := LAST.search(part)):
            said = part[: match.start()].strip()
            if re.fullmatch(rf"{CALL}", said, re.I):
                return "".join(parts[i + 1 :]).strip()
            end = re.search(r"[.?!]", part[match.start() :])
            return (said + (end[0] if end else ".") + " " + "".join(parts[i + 1 :])).strip()
    return None


def called_which(text: str) -> str:
    """The device whose name was used to call ARCON: "phone", "pc", or "" for either. The last one counts."""
    if called(text) is None:
        return ""
    found = sorted([(m.start(), "phone") for m in THE_PHONES.finditer(text)] + [(m.start(), "pc") for m in THE_PCS.finditer(text)])
    return found[-1][1] if found else ""


async def music_out_loud() -> bool:
    """Whether a player is playing through speakers, not headphones."""
    if not any(music.playing(p) for p in await music.players()):
        return False
    return await on_com(_speakers)


def _speakers() -> bool:
    from pycaw.pycaw import AudioUtilities

    kind = AudioUtilities.GetSpeakers().properties.get("{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E} 0")
    return kind not in (3, 5)  # headphones, headset


def others_listening() -> bool:
    """Whether another program uses the microphone now. Browsers do not count, as ARCON's page can be in one, and neither does its app."""

    def programs(path: str):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, i)
                if name == "NonPackaged":
                    yield from programs(f"{path}\\{name}")
                    continue
                try:
                    with winreg.OpenKey(key, name) as entry:
                        yield name.lower(), winreg.QueryValueEx(entry, "LastUsedTimeStop")[0]
                except OSError:
                    pass

    users = programs(r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone")
    return any(ended == 0 and not re.search(r"msedge|chrome|firefox|brave|opera|python|arcon\.exe", name) for name, ended in users)


def kept_mode() -> str:
    try:
        return json.loads(STATE.read_text("utf-8"))["mode"]
    except (OSError, ValueError, KeyError):
        return "open"


class Attention:
    """How ARCON listens in one call."""

    def __init__(self, tell: Callable[[str], None] = lambda state: None):
        self._tell = tell  # tells the page
        self.device = "pc"  # this call's
        self.elsewhere: Callable[[], bool] = lambda: False  # whether the other device is there, and hears its own name
        self._by_ear = False  # the phone thinks it heard its name, and that was not checked yet
        self._just_called = True  # the phone itself heard "Hey ARCON", whatever Whisper writes for it
        self.mode = kept_mode()
        self.asleep = False
        self.music = self.call = False
        self._until = time.monotonic() + FOLLOW  # pressing Talk counts as calling

    @property
    def state(self) -> str:
        return "asleep" if self.asleep else self.mode

    def set_mode(self, mode: str):
        self.mode, self.asleep = "name" if mode == "name" else "open", False
        self.answered()
        STATE.write_text(json.dumps({"mode": self.mode}), "utf-8")
        self._tell(self.state)

    def by_name(self, on: bool, called: bool = True):
        """The app's own setting, for this call only: it listens all day, a call from the phone does not."""
        self.mode, self.asleep = "name" if on else "open", False
        self._until = time.monotonic() + (FOLLOW if called else 0)
        self._tell(self.state)

    def sleep(self):
        self.asleep = True
        self._tell(self.state)

    def pressed(self, by_name: bool = False):
        """They called with the button, or the phone heard its name."""
        self._just_called, self._by_ear = True, by_name
        self.wake()

    def wake(self):
        if self.asleep:
            self.asleep = False
            self._tell(self.state)
        self.answered()

    def answered(self):
        """ARCON said something, so what comes next is probably for it."""
        self._until = time.monotonic() + FOLLOW

    async def look_around(self, every: float = 2.0):
        """Keep an eye on what else can be heard, for as long as the call lasts."""
        while True:
            try:
                self.music = await music_out_loud()
                self.call = await asyncio.to_thread(others_listening)
            except Exception as e:
                logger.debug(f"Could not look around: {e!r}")
            await asyncio.sleep(every)

    @property
    def crowded(self) -> bool:
        """Whether what is heard may well be for somebody else, or be music."""
        return self.asleep or self.mode == "name" or self.music or self.call

    @property
    def needs_name(self) -> bool:
        return self.asleep or self.crowded and time.monotonic() > self._until

    def mistaken(self, text: str, knows: Callable[[str], bool]) -> bool:
        """Whether the phone only thought that it heard its name: nothing in the first words is like it.

        The phone listens with a tiny model and is allowed to be wrong now and then. Here the sound was understood properly,
        from two seconds before the call on. In doubt it was a call.
        """
        by_ear, self._by_ear = self._by_ear, False
        words = re.findall(r"[a-z]+", text.lower())[:7]
        if not by_ear or len(words) < 4 or called(text) is not None or knows(text) or text.rstrip().endswith("?") or REQUEST.match(bare(text)):
            return False
        like = closest("arcon", words + [a + b for a, b in zip(words, words[1:])])
        if like[0][0] >= 0.6:
            return False
        logger.info("The phone woke up by mistake")
        return True

    def meant(self, text: str, knows: Callable[[str], bool]) -> str | None:
        """The request in what was heard, or None if it was not meant for ARCON."""
        request, which = called(text), called_which(text)
        sure, self._just_called = self._just_called and self.device == "phone", False
        if which and which != self.device and not sure and self.elsewhere():
            self._until = 0.0  # they have turned to the other one
            logger.info(f"Heard the name of the {'phone' if which == 'phone' else 'PC'}, which answers itself")
            return None
        if not self.needs_name:
            if request is not None:
                self.answered()
            return text if request != "" else ""  # only its name
        if request is None:
            if not self.asleep and not self.call and self.mode == "open" and knows(text):
                return text  # "next song" while music plays
            logger.info("Heard something that was not for ARCON")
            return None
        self.wake()
        return request


SLEEP = re.compile(
    r"(?:(?:you can |now )?(?:go (?:back )?to sleep|sleep now|take a nap)|(?:stop|quit|don't) listen(?:ing)?(?: to me| to us| for now)?|(?:that's|that is|that will be|that'll be) all(?: for(?: now| today| tonight)?)?|stand by|standby|leave me alone)(?: now| for now| for a while)?",
    re.I,
)
BYE = re.compile(
    r"(?:(?:that's all|that is all|that'll be all|i(?:'m| am) done|i(?:'ve| have)? (?:got to|gotta|have to|need to) go|got to go|gotta go|talk to you later|thanks?(?: you)?(?: so much| a lot)?|alright|okay|well|cool|great)[\s,.!]+(?:for (?:now|today)[\s,.!]+)?)*"
    r"(?:(?:good ?)?bye(?:[\s,-]*bye)*(?: for(?: now)?)?|bye now|see (?:you|ya)(?: (?:later|soon|tomorrow|around|then))?|talk to you (?:later|soon|tomorrow)|catch you later|(?:good ?night)|until next time"
    r"|(?:(?:you can |now )?(?:end|close|finish|stop|cut|leave|disconnect) (?:the |this |our )?(?:call|conversation|chat)|hang up|disconnect))(?:[\s,.!]+(?:arcon|then|now|buddy|man|friend|(?:good)?bye|good ?night|see (?:you|ya)(?: later| tomorrow| soon)?|talk to you later))*",
    re.I,
)
BY_NAME = re.compile(
    r"(?:only|just) (?:listen|answer|respond|react)(?: to me)? (?:when|if) (?:i|we) (?:say|call|use) (?:your name|you|arcon)|(?:wait for|listen for) your name|(?:turn on|start|enable|switch on|activate) (?:the )?(?:hands[- ]?free|wake ?word)(?: mode)?|hands[- ]?free(?: mode)? on|don't (?:answer|listen) unless i (?:say your name|call you)",
    re.I,
)
ALWAYS = re.compile(
    r"(?:always listen|listen (?:all the time|always|to everything)|keep listening)(?: to me)?|(?:turn off|stop|disable|switch off|deactivate) (?:the )?(?:hands[- ]?free|wake ?word)(?: mode)?|hands[- ]?free(?: mode)? off|you don't (?:have to|need to) wait for your name|(?:answer|listen) without your name",
    re.I,
)
# What stops ARCON in the middle of an answer, also without its name.
STOP = re.compile(
    r"\W*(?:(?:ok(?:ay)?|please|no|hey|alright|thanks?(?: you)?)\W+)*(?:stop(?: (?:it|that|talking|there|now))?|(?:be )?quiet|shush|shut up|hush|(?:that's )?enough|wait(?: a (?:second|minute|moment))?|hold on|pause|never ?mind|cancel(?: that)?|skip (?:it|that))(?:\W+(?:please|thanks?(?: you)?|arcon|now|stop))*\W*",
    re.I,
)
AWAKE = re.compile(r"(?:wake up|are you (?:there|awake|listening)|you there|can you hear me)", re.I)


SPEED = Path(__file__).resolve().parent / "brain" / "state" / "speed.json"


def speed() -> float:
    """How fast ARCON speaks; 1 is normal."""
    try:
        return float(json.loads(SPEED.read_text("utf-8")))
    except (OSError, ValueError, TypeError):
        return 1.0


class Listening(Skill):
    """ "Go to sleep", "only listen when I say your name", "wake up"."""

    def __init__(self, attention: Attention):
        super().__init__()
        self._attention = attention
        self.bye = False  # server.py should end the call

    def plain(self, text: str) -> dict | None:
        request = bare(text)
        for pattern, do in ((SLEEP, "sleep"), (BYE, "bye"), (BY_NAME, "name"), (ALWAYS, "open"), (AWAKE, "here")):
            if pattern.fullmatch(request):
                return {"do": do}
        return None

    def same(self, want: dict):
        return time.monotonic()  # saying it twice means it twice

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        if do == "sleep":
            self._attention.sleep()
            return "Okay. Say my name when you need me.", ""
        if do == "here":
            return "I'm here.", ""
        if do == "bye":
            self.bye = True
            return "Good night." if re.search(r"good ?night", turns[-1][1], re.I) else "Goodbye.", ""
        if do in ("slower", "faster", "normal_speed"):
            pace = 1.0 if do == "normal_speed" else round(min(max(speed() + (0.12 if do == "faster" else -0.12), 0.64), 1.48), 2)
            if pace == speed():
                return "I can't speak any " + do + "." if do != "normal_speed" else "This is my normal speed.", ""
            SPEED.write_text(json.dumps(pace), encoding="utf-8")
            return {"slower": "Okay, I'll speak slower.", "faster": "Okay, I'll speak faster.", "normal_speed": "Okay, back to normal."}[do], ""
        self._attention.set_mode(do)
        return ("Okay. From now on I only answer when you say my name." if do == "name" else "Okay, I'm listening all the time."), ""
