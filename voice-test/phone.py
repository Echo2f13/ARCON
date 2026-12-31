"""The user's phone: whether something is for it, how it gets there, and its volume. What else it can do is in phone_does.py.

The app on the phone (phone/ next to this folder) asks the home server "is there anything for me?" and waits; the server answers
when there is. So nothing on the phone can be reached from outside. The PC's own ARCON has no phone and says so.

Which device is meant: the one they name, otherwise the one they speak to ("Hey ARCON" is the phone, "Okay ARCON" the PC, see
wake.py). A follow-up about the volume ("a bit more") stays with the last one. Files, projects and recordings are always the PC's.
"""

import asyncio
import re
import time
import uuid

from fastapi import APIRouter, Body
from loguru import logger

import elsewhere
import music
import reminder_words
import runner
import skills
from sounds import closest
from phone_does import NOT_ALLOWED, Does, Needs, PhoneAlerts, Phonecall
from phone_hands import SWITCHES
from runner import How, Result
from skills import NO, Skill, Turns, bare, shape

VOLUME = ("volume", "louder", "quieter", "mute", "unmute", "level")
KIND = r"(?:phone|mobile|smartphone|cell ?phone|android)"
# The PC's abilities that a phone has too, or that are about what is in front of the user.
KINDS = {"Apps", "Browse", "Music", "Computer", "Settings", "Messages", "Alerts", "Screen", "Windowing", "Dictation", "Reader", "Recorder"}
# Seeing, clicking and typing: from the phone it is about the PC they use from afar, unless they name the phone, ARCON has just
# opened something on it, or the PC is off (see _in_hand).
ON_THE_PC = {"Screen", "Windowing", "Dictation", "Claude"}
# Switches that no phone has.
ONLY_A_PC = re.compile(r"\b(?:touch ?pad|track ?pad|hidden|extensions?|endings?|task ?bar|caps|num|snap\w*|clipboard|storage sense|start\w*|narrator|magnifier|sticky|game mode|windows)\b", re.I)
# What only makes sense on the PC, wherever they say it.
THE_PCS = {"Computer": {"cancel"}, "Settings": {"empty_bin", "power_mode", "second_screen"}, "Screen": {"unwatch"}, "Reader": {"on", "skip", "again", "ask"}, "Recorder": {"stop", "pause", "resume", "status", "last", "where"}}
ANY = re.compile(rf"\b{KIND}\b", re.I)
NAMED = re.compile(rf"\b(?:my|the|this|your) {KIND}\b|\b(?:on|in|to) {KIND}\b", re.I)
# "Mute it, I'm on the phone" and "my phone is ringing, turn it down" are about a call, not about the phone's volume.
A_CALL = re.compile(
    rf"\b(?:i'?m|i am|we'?re|we are|(?:he|she|who|mom|dad)'?s|they'?re|is|are|am|was|be|been|get|getting|got|still|while|talk(?:ing)?|speak(?:ing)?)\b(?: (?:still|now|just|already|currently|talking|speaking|busy|here|to \w+|with \w+))* on (?:(?:the|a) )?{KIND}\b"
    rf"|\b(?:my|the|this) {KIND}(?:'?s| is| was| keeps| starts| started)? (?:ringing|rings|rang|buzzing)\b|\b(?:answer|pick up|get|take) (?:my|the|this) {KIND}\b|\b{KIND} (?:call|number)s?\b",
    re.I,
)
PC_NAMED = re.compile(r"\b(?:pc|computer|laptop|desktop)\b", re.I)
# "Search Amazon for a laptop" names a thing to buy, "open it on the laptop" names the device.
THE_PC = re.compile(r"\b(?:my|the|this|your|our) (?:gaming |work |home |other |windows )?(?:pc|computer|laptop|desktop)(?:'s)?\b|\b(?:on|to) (?:pc|computer|laptop|desktop)\b", re.I)
# "a bit more" can only be about what was turned last. "Turn the volume up" can not.
OF_ITS_OWN = re.compile(r"\b(?:volume|sound|music|song|spotify|everything)\b", re.I)
ITS_VOICE = re.compile(r"\bhear you\b|\bspeak up\b|\byou(?:'re| are) (?:too|so|very) (?:loud|quiet)\b", re.I)  # where ARCON speaks
OF_MUSIC = re.compile(r"\b(?:music|song|track|spotify|playlist|video)\b", re.I)
# "Call mom", but not "call me back", "call it a day" or "call Asha on WhatsApp at six"
CALL_THEM = re.compile(
    r"(?:call|dial) (?!(?:me|it|him|her|them|back|off|on|out|in|for|a|an|the|this|that|these|those|us|you|your\w*|everyone|somebody|someone|claude|arcon|up)\b)"
    r"(?P<name>(?:(?!\b(?:on|at|in|and|then|when|tomorrow|tonight|today|later|after|before|via|with|through|using|to|about|again|back|now|please|whatsapp)\b)[\w'+.-]+ ?){1,3})(?: (?:now|please))?", re.I)
# What only a phone has, in plain words.
LIGHT = r"(?:flash(?: ?light)?|torch(?: ?light)?)"
OWN = [
    (rf"(?:(?:turn|switch|put) )?(?:on (?:the |my )?{LIGHT}|(?:the |my )?{LIGHT} on)", "torch_on"),
    (rf"(?:(?:turn|switch|put) )?(?:off (?:the |my )?{LIGHT}|(?:the |my )?{LIGHT} off)", "torch_off"),
    (rf"(?:put|set|switch|turn) (?:my |the |this )?{KIND} (?:on|to|into) silent(?: mode)?|(?:silent|silence) (?:my |the |this )?{KIND}|silent mode(?: on)?|(?:turn on|switch to|go) silent(?: mode)?", "silent"),
    (rf"(?:put|set|switch|turn) (?:my |the |this )?{KIND} (?:on|to|into) vibrat(?:e|ion)(?: mode)?|vibrat(?:e|ion) mode(?: on)?", "vibrate"),
    (rf"(?:find|ring|locate|where(?:'s| is)) (?:my|the) {KIND}|(?:make|let) (?:my|the) {KIND} ring|i (?:can't|cannot|can not) find my {KIND}", "find"),
    (r"(?:(?:please )?shazam (?:this|it|that)(?: (?:song|one|music|track))?(?: for me)?|(?:use|run|ask|let) shazam(?: (?:to |and )?(?:listen|find|recogni[sz]e|identify|tell|check|on|for).*)?|(?:start |auto )?shazam listen(?:ing)?|(?:what|which) song is (?:this|that|it)[, ]+(?:use |ask |with )?shazam)", "shazam"),
    (r"(?:take |make |grab )?(?:a )?screen ?shot(?: of this| now)?|screen ?shot (?:this|it)", "shot"),
    (rf"lock (?:my |the |this )?(?:{KIND}|screen)|lock it", "lock"),
    (r"go back(?: (?:one|a) (?:page|step|screen))?|back button", "back"),
    (r"(?:show |open )?(?:me )?(?:the |my )?(?:recent|open|running) apps|app switcher", "recents"),
    (r"(?:show|open|pull down)(?: me)? (?:the |my )?notification(?:s| (?:bar|shade|panel|centre|center))", "notices"),
    (r"(?:what(?:'s| is)|which (?:things|switches) are) (?:switched |turned )?on(?: right now)?", "switches"),
    (r"(?:take|open) (?:a )?selfie(?: camera)?|(?:open )?(?:the )?(?:selfie|front) camera", "selfie"),
    (r"(?:go (?:to )?(?:the |my )?home(?: ?screen)?|(?:show|open) (?:me )?(?:the |my )?home ?screen)", "home"),
]
OWN = [(re.compile(said, re.I), do) for said, do in OWN]
_ONE = "|".join(f"(?:{words})" for words in SWITCHES.values()) + r"|do not disturb|d\.? ?n\.? ?d\.?|don'?t disturb|not disturb"
FLIP = re.compile(
    rf"(?:turn|switch|put) (?P<a>on|off) (?:the |my )?(?P<n1>{_ONE})|(?:turn|switch|put) (?:the |my )?(?P<n2>{_ONE}) (?P<b>on|off)|(?P<c>enable|disable|activate|deactivate) (?:the |my )?(?P<n3>{_ONE})"
    rf"|(?:the |my )?(?P<n4>{_ONE}) (?P<d>on|off)|(?P<ask>is|are) (?:the |my )?(?P<n5>{_ONE}) (?:switched |turned )?(?:on|off|enabled|active)(?: right now| now)?", re.I)


def flipped(said: str) -> dict | None:
    """ "Turn on Bluetooth", "location off", "is mobile data on?"."""
    if not (m := FLIP.fullmatch(said)):
        return None
    name = next(m[f"n{i}"] for i in range(1, 6) if m[f"n{i}"])
    if re.fullmatch(r"d\W?n\W?d\W?|(?:do not|don'?t|not) disturb", name, re.I):
        name = "do not disturb"
    how = "ask" if m["ask"] else "on" if (m["a"] or m["b"] or m["c"] or m["d"]).lower() in ("on", "enable", "activate") else "off"
    return {"do": "switch", "name": name, "switch": how}


# What is planned for later and happens on a device.
LATER = re.compile(
    r"\W*(?:please |then )?(?:open|launch|play|put on|pause|resume|skip|mute|unmute|silence|stop (?:the |my )?(?:music|song|video|playback)"
    r"|(?:turn|set|put|bring|make|lower|raise|reduce|increase|switch)\b.*\b(?:volume|sound|music|brightness|it|louder|quieter|brighter|dimmer|bluetooth|wi-?fi))\b", re.I)
GONE = "I can't reach your phone right now. It has to be on, with Hey ARCON switched on in the app."


def meant(heard: str) -> str:
    """What was heard without a phone that only comes up because of a call."""
    return A_CALL.sub("a call", heard)


class Gone(Exception):
    """The phone is not there, or does not answer."""


class Link:
    """The phone's open question, and the order that answers it."""

    played = -1e9  # when ARCON last had it play something, by the clock
    LONGEST = 540  # seconds until the answer is "nothing"; the app asks again at once

    def __init__(self):
        self._news = asyncio.Condition()
        self._one = asyncio.Lock()
        self._asking = 0  # counts the questions; only the newest one gets orders
        self._open = 0
        self._seen = -1e9
        self._order: dict | None = None
        self._answer: asyncio.Future | None = None

    @property
    def on(self) -> bool:
        return self._open > 0 or time.monotonic() - self._seen < 5

    async def next(self) -> dict:
        async with self._news:
            self._asking += 1
            mine = self._asking
            self._open += 1
            self._news.notify_all()  # the question before this one lost its line
            try:
                async with asyncio.timeout(self.LONGEST):
                    await self._news.wait_for(lambda: self._order or mine != self._asking)
            except TimeoutError:
                return {}
            finally:
                self._open -= 1
                self._seen = time.monotonic()
            return self._order if mine == self._asking and self._order else {"rest": 30}

    def done(self, answer: dict):
        if self._order and answer.get("id") == self._order["id"] and self._answer and not self._answer.done():
            self._order = None  # or the phone's next question would get it again
            self._answer.set_result(answer)

    async def do(self, what: str, wait: float = 4, **order) -> dict:
        """Let the phone do something: what it says about it. wait: how many seconds that may take."""
        async with self._one:
            for _ in range(20):  # the app was opened just now, or is asking again
                if self.on:
                    break
                await asyncio.sleep(0.1)
            else:
                raise Gone("not connected")
            self._answer = asyncio.get_running_loop().create_future()
            async with self._news:
                self._order = {"id": uuid.uuid4().hex, "what": what} | order
                self._news.notify_all()
            try:
                answer = await asyncio.wait_for(self._answer, wait)
            except TimeoutError:
                raise Gone("no answer") from None
            finally:
                self._order = None
        if answer.get("error"):
            logger.warning(f"The phone could not do {what}: {answer['error']}")  # with what stays out of the log
            raise Gone(answer["error"])
        return answer


link = Link()
router = APIRouter(prefix="/api/phone")


@router.post("/next")
async def next_order() -> dict:
    return await link.next()


@router.post("/done")
async def order_done(answer: dict = Body()) -> dict:
    link.done(answer)
    return {}  # the app expects an object


def _pc_plays() -> bool:
    """Whether music or a video is playing on the PC."""
    if elsewhere.ON_PC:
        return False  # only asked for calls from the phone, which the server takes
    import far

    return any(player["playing"] for player in far.pc.now["players"])


def _without(said: str) -> list[str]:
    """What is asked of the phone, said as if it were the only device: "turn my phone down" is "turn it down"."""
    ways = [
        re.sub(rf",? ?\b(?:on|of|for|from) (?:my|the|this|your) {KIND}\b", "", said, flags=re.I),
        re.sub(rf"\b(?:my|the|this|your) {KIND}(?:'s)? (?=(?:volume|sound|music|battery|brightness|storage|memory)\b)", "", said, flags=re.I),
        re.sub(rf"\b(?:my|the|this|your) {KIND}(?:'s)? (?=(?:{_ONE})\b)", "", said, flags=re.I),
        re.sub(rf"\bdoes (?:my|the|this|your) {KIND} (?=have\b)", "do i ", said, flags=re.I),
        re.sub(rf"\b((?:turn|bring|crank) )(up|down) (?:my|the|this|your) {KIND}\b", r"\1it \2", said, flags=re.I),
        re.sub(rf"\b(?:my|the|this|your) {KIND}\b", "it", said, flags=re.I),
        re.sub(rf"\b(?:my|the|this|your) {KIND}\b", "the volume", said, flags=re.I),
    ]
    return [" ".join(way.split()) for way in ways if way != said]


def _volume(said: str) -> dict | None:
    want = music.plain(said)
    return want if want and want["do"] in VOLUME else None


def device(text: str) -> str:
    """The device they name: "phone", "pc", or "" for none or both."""
    text = meant(text)
    phone, pc = bool(NAMED.search(text)), bool(THE_PC.search(text))
    return "" if phone == pc else "phone" if phone else "pc"


# What is said to a phone most. When recognition expects these words, 46 of 48 soft commands were right, without them 42.
SAID = ["turn on the flash", "turn off the flash", "Bluetooth", "Wi-Fi", "do not disturb", "location", "mobile data", "hotspot", "brightness", "screenshot"]
MOSTLY = ["WhatsApp", "Instagram", "YouTube", "Spotify", "Shazam", "Chrome", "Google Maps", "Gmail", "Notes", "Telegram"]


async def _loud_as(change: dict) -> bool | None:
    level = (await link.do("sound"))["level"]
    return True if abs(level - change["now"]) <= 7 else False if change["was"] is not None and abs(level - change["was"]) <= 7 else None


async def _as_loud_as_before(change: dict) -> bool:
    if await _loud_as(change) is not True:
        return False
    await link.do("sound", do="volume", level=change["was"])
    return True


runner.card(
    ability="Phone", does=tuple(f"Music {do}" for do in ("volume", "louder", "quieter", "mute", "unmute")), can="sets how loud the phone plays", limits="not the ringing of calls",
    where="phone", risk="undo", within=15, look=_loud_as, undo=_as_loud_as_before,
)  # fmt: skip


class Phone(Does, Skill):
    """Everything on the phone. Takes over from the PC's abilities when the phone is meant."""

    WORDS = re.compile(r"\b(?:open|launch|start|play|put on|pause|stop|resume|next|skip|previous|flash ?light|torch|silent|vibrate|call|dial|ring|battery)\b", re.I)
    ASKS = """\
The user talks to a voice assistant on their phone. Read what they want it to do on the phone right now.

Reply as JSON: {"do": ..., "name": ..., "artist": ..., "rest": ...}
- do: "open" an app or website; "play" music; "pause", "resume", "next" or "previous" for the music; "torch_on", "torch_off"; "silent", "vibrate", "sound_on" for how it rings; "call" somebody; "battery"; "none" for everything else, also for questions and stories.
- name: for open the app, for play the song, album or playlist, for call the person, else "".
- artist: for play, if they name one, else "".
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"Could you get Instagram going?" -> {"do": "open", "name": "Instagram", "artist": "", "rest": ""}
"Put on something by Arijit Singh and tell me the time." -> {"do": "play", "name": "", "artist": "Arijit Singh", "rest": "tell me the time"}
"I need some light here, use the flashlight." -> {"do": "torch_on", "name": "", "artist": "", "rest": ""}
"The shop opens at nine." -> {"do": "none", "name": "", "artist": "", "rest": ""}
"My phone rang all day." -> {"do": "none", "name": "", "artist": "", "rest": ""}
"""
    SHAPE = shape(do=("open", "play", "pause", "resume", "next", "previous", "torch_on", "torch_off", "silent", "vibrate", "sound_on", "call", "battery", "none"), name=str, artist=str, rest=str)

    def __init__(self):
        super().__init__()
        self.here = False  # whether they speak to the phone
        self.locked = False  # whether the phone they speak to is locked
        self._shown = -1e9  # when ARCON last opened something on the phone
        self.did = self.instead_of = ""
        self.line = link
        self.others: dict[str, Skill] = {}  # the PC's abilities in this call, by name
        self.texts, self.notes = Phonecall(), PhoneAlerts()
        self._at, self._since = -1e9, time.time()
        self._reads: list[tuple[str, Skill]] = []  # understand plain words the way the PC does

    async def ask(self, what: str, wait: float = 4, **order) -> dict:
        done = await link.do(what, wait, **order)
        if done.get("need"):
            raise Needs(done["need"])
        if done.get("error") == "unknown":
            raise ValueError("Your phone needs the newest version of my app for that.")
        if what in ("start", "play", "touch"):
            self._shown = time.monotonic()
        return done

    def words(self, most: int = 10) -> list[str]:
        """What speech recognition should expect on the phone: the apps ARCON opened lately, those most people open, and the switches."""
        if not self.here:
            return []
        usual = [name for name in map(self._called, MOSTLY) if name]
        return [*list(dict.fromkeys([*Does.lately, *usual]))[:most], *SAID]

    @staticmethod
    def _called(name: str) -> str:
        found, sure = Phone.app(name, exactly=True)
        return Does._names[found[0]] if found and sure else ""

    async def get_ready(self):
        """At the beginning of a call: which apps are there?"""
        try:
            if link.on:
                await self.list_apps()
        except (Gone, Needs) as e:
            logger.info(f"The phone did not say which apps it has: {e}")

    # -- for which device ----------------------------------------------------------------------------------------

    @staticmethod
    def named(heard: str) -> bool:
        """Whether they name the phone, and only that."""
        return bool(NAMED.search(meant(heard))) and not PC_NAMED.search(heard)

    def takes(self, kind: str, want: dict, heard: str, wish: str = "") -> bool:
        """Whether a step of hands.py is for the phone. kind: the ability; wish: the part of the message that the step is from."""
        if kind == "Phone":
            return True
        if kind == "Music" and want.get("do") in VOLUME:
            return self.means(want, heard)
        if kind not in KINDS or want.get("do") in THE_PCS.get(kind, ()) or want.get("own"):
            return False
        if want.get("device"):
            return want["device"] == "phone"
        if kind == "Screen" and want.get("do") in ("copy", "password"):  # into the clipboard of the device they hold
            return self.named(heard) or self.here and not PC_NAMED.search(heard)
        if kind == "Settings" and want.get("do") == "switch" and ONLY_A_PC.search(want.get("name") or ""):
            return self.named(heard)
        if kind in ON_THE_PC:
            if self.named(heard):
                return True
            if kind == "Claude" or not self.here or PC_NAMED.search(heard) or want.get("app") and not self.app(want["app"])[0]:
                self._shown = -1e9  # now it is about the PC
                return False
            return kind == "Screen" and want.get("do") == "shot" or self._in_hand()
        for thing in (want.get("words"), want.get("text"), want.get("question") if kind != "Screen" else ""):  # what they search for or write names no device
            if thing:
                heard, wish = (re.sub(re.escape(thing), " ", said, flags=re.I) for said in (heard, wish))
        which = device(wish)
        if not which and re.search(r"\bhere\b", wish, re.I):  # "open YouTube on my PC and Maps here"
            return self.here
        if which := which or device(heard):
            return which == "phone"
        if kind == "Messages" and want.get("do") == "change":
            return self.texts.newer()
        return self.here and not (kind == "Music" and want.get("do") != "play" and self._at_the_pc())

    def for_later(self, want: dict) -> dict:
        """What ARCON will do by itself later happens on the device they planned it on, so the plan has to say which."""
        def with_device(command: str) -> str:
            return f"{command.rstrip(' .')} on my phone" if LATER.match(command) and not device(command) else command

        if not self.here:
            return want
        if want.get("command"):
            want = want | {"command": with_device(want["command"])}
        if want.get("steps") and want.get("time"):  # one that is started by words runs where they say them
            want = want | {"steps": [with_device(s) for s in want["steps"]]}
        return want

    def keeps(self, kind: str, heard: str) -> bool:
        """Whether the PC's ability should not even read a message, because it is for the phone."""
        if kind in ON_THE_PC:
            return self.here and (self.named(heard) or kind != "Claude" and not PC_NAMED.search(heard) and self._in_hand())
        return self.here and kind in KINDS and device(heard) != "pc" and not (kind == "Music" and self._at_the_pc())

    def _in_hand(self) -> bool:
        """Whether "press Search" is about the phone in their hand: ARCON opened something there just now, or the PC is off."""
        if time.monotonic() - self._shown < 180:
            return True
        if elsewhere.ON_PC:
            return False
        import far

        return not far.pc.on

    @staticmethod
    def _at_the_pc() -> bool:
        """They lie on the sofa with the phone, and the music comes from the PC."""
        return time.time() - link.played > 3 * 3600 and _pc_plays()

    def means(self, want: dict, heard: str) -> bool:
        """Whether a volume request is for the phone."""
        if want.get("do") not in VOLUME:
            return False
        if want.get("app") and (not self.here or device(heard) == "pc" or _pc_plays()):
            return False  # a phone has one volume for all its apps
        if want.get("device"):  # "my phone down and the laptop up" are two steps, and each says its own
            return want["device"] == "phone"
        heard = meant(heard)
        phone, pc = bool(NAMED.search(heard)), bool(PC_NAMED.search(heard))
        if phone != pc:
            return phone
        if ITS_VOICE.search(heard):
            return self.here
        if not OF_ITS_OWN.search(heard):
            from hands import journal

            last, at = journal.turned_at()
            if time.time() - at < 300 and last == "phone's volume" and time.monotonic() - self._at < 300:
                return True
            if self.here and time.time() - at < 300 and last == "volume" and at > self._since:
                return False
        if not self.here:
            return False
        if _pc_plays():
            from hands import journal

            if OF_MUSIC.search(heard) or not OF_ITS_OWN.search(heard) and journal.lately("music play|spotify|play|put on"):
                return False  # they lie on the sofa with the phone, and the music comes from the PC
        return True

    # -- understanding -------------------------------------------------------------------------------------------

    def _read(self, said: str) -> dict | None:
        """A plain request, said as if the phone were the only device."""
        if want := next(({"ability": "Phone", "do": do} for pattern, do in OWN if pattern.fullmatch(said)), None):
            return self._own(want)
        if want := flipped(said):
            return {"ability": "Settings"} | want
        if not self._reads:
            import browse
            import settings
            import obs
            import pc
            import reader
            import screen
            import windowing

            self._reads = [("Browse", browse.Browse()), ("Music", music.Music()), ("Computer", pc.Computer()), ("Reader", reader.Reader()), ("Screen", screen.Screen()), ("Settings", settings.Settings()), ("Recorder", obs.Recorder()), ("Windowing", windowing.Windowing())]
        for kind, skill in self._reads:
            if (want := skill.plain(said)) and want.get("do") not in THE_PCS.get(kind, ()):
                return {"ability": kind} | want
        if names := self._names_in(said):
            return {"ability": "Apps", "do": "open", "names": names}
        return None

    def _names_in(self, said: str) -> list[str]:
        """The apps in "open Spotify and Maps", if all of them are known."""
        import apps

        match = apps.SIMPLE.fullmatch(said.strip().rstrip(".!?"))
        if not match or re.match(r"close|quit|exit|shut", match["do"], re.I):
            return []
        known = lambda name: self.app(name, exactly=True)[1] or bool(self.site(name) or apps.exact(name))  # what only the PC has is said plainly
        whole = match["names"]
        parts = [whole] if known(whole) else re.split(r",\s*(?:and\s+)?|\s+and\s+", whole)
        return parts if all(known(p) and len(p.split()) < 5 for p in parts) else []

    def plain(self, text: str) -> dict | None:
        said = meant(re.sub(r"\W+$", "", bare(text)))
        if re.search(r"\bper ?cent\b", said, re.I):  # "zero percent" is 0
            said = reminder_words.digits(said)
        if want := next(({"ability": "Phone", "do": do} for pattern, do in OWN if pattern.fullmatch(said)), None):
            return self._own(want) if self.here or want["do"] in ("torch_on", "torch_off", "silent", "vibrate", "find") else None
        if self.here and (m := CALL_THEM.fullmatch(said)) and len(m["name"].split()) < 4:
            return {"ability": "Phone", "do": "call", "name": m["name"].strip()}  # it only opens the dialer
        if self.here and (want := flipped(said)):  # "mobile data" is no name for the phone
            return {"ability": "Settings"} | want
        if NAMED.search(said):
            if not PC_NAMED.search(said):
                for way in _without(said):
                    if want := _volume(way):
                        return want
                for way in _without(said):
                    if want := self._read(way):
                        return want
            return None
        if want := _volume(said):
            return want if self.means(want, said) else None
        if not self.here or THE_PC.search(said):
            return None
        want = self._read(said)
        return want if want and self.takes(want["ability"], want, said) else None

    def whole(self, text: str) -> bool:
        """Whether this is a command that nothing can follow, like "turn off Wi-Fi": it need not wait for more words."""
        want = self.plain(text) if self.here and text.strip() else None
        return bool(want) and want.get("do") not in ("open", "play", "search", "call", "none") and not want.get("rest") and not want.get("open_end")

    @staticmethod
    def _own(want: dict) -> dict:
        """Two of them are called differently in the PC's abilities."""
        return {"shot": {"ability": "Screen", "do": "shot"}, "lock": {"ability": "Computer", "do": "lock"}}.get(want["do"], want)

    def _worth(self, heard: str) -> bool:
        return (self.here or self.named(heard)) and not THE_PC.search(heard) and super()._worth(meant(heard))

    def check(self, want: dict, heard: str) -> dict:
        """What the model at home read, in the words of the abilities."""
        if want.get("ability") or want["do"] in ("none", *VOLUME):
            return want
        do, name, rest = want["do"], want.get("name", "").strip(" ."), want.get("rest", "")
        if do in ("open", "call") and (not name or name.lower() not in heard.lower()):
            return {"do": "none"}
        if do == "open":
            return {"ability": "Apps", "do": do, "names": [name], "rest": rest}
        if do == "play":
            return {"ability": "Music", "do": do, "kind": "any", "title": name, "artist": want.get("artist", ""), "rest": rest}
        if do == "battery":
            return {"ability": "Computer", "do": do, "rest": rest}
        return {"ability": "Music" if do in ("pause", "resume", "next", "previous") else "Phone", "do": do, "name": name, "rest": rest}

    def same(self, want: dict):
        return time.monotonic() if want.get("ability") == "Music" and want["do"] != "play" else super().same(want)  # "next" twice is two songs

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        if self.question and (among := self.question.get("among")):  # "Which one?"
            want, self.question = self.question, None
            heard = bare(turns[-1][1])
            if m := re.fullmatch(r"(?:the )?(first|second|third|fourth|last|one|two|three|four)(?: one)?\W*", heard, re.I):
                n = {"first": 0, "one": 0, "second": 1, "two": 1, "third": 2, "three": 2, "fourth": 3, "four": 3, "last": -1}[m[1].lower()]
                name = among[n] if n < len(among) else ""
            else:
                near = closest(heard, among)[:1]
                name = next((x for x in among if heard and heard.lower() in x.lower()), near[0][1] if near and near[0][0] >= 0.7 else "")
            if name:
                say, note = await self._do({k: v for k, v in want.items() if k != "among"} | {"button": name}, turns)
                return say, "", note
            if NO.match(heard):
                return "Okay.", "", ""
        return await super().handle(turns, sure)

    async def _out(self, want: dict, turns: Turns, rest: str) -> tuple[str, str, str]:
        try:
            return await super()._out(want, turns, rest)
        except ValueError as e:  # it has to ask something back
            return str(e), rest, ""

    # -- doing it ------------------------------------------------------------------------------------------------

    async def act(self, want: dict, turns: Turns) -> tuple[str, str]:
        self.question = None
        self._last, self._last_say = ("", None), ""
        return await self._run(want, turns)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        self.did, kind = want["do"], want.get("ability", "Music")
        self.instead_of = kind
        try:
            if kind == "Music" and want["do"] in VOLUME:
                return await self._loudness(want)
            logger.info(f"Phone: {kind} {want['do']}")
            done = await getattr(self, f"_{'windowing' if kind == 'Dictation' else kind.lower()}")(want, turns)
        except Needs as e:
            return NOT_ALLOWED.get(str(e), NOT_ALLOWED["quiet"]), ""
        except Gone as e:
            logger.info(f"The phone did not take {kind} {want['do']}: {e}")
            return Result(GONE, how=How.CANNOT_TELL if str(e) == "no answer" else How.NOT_DONE)
        return done if isinstance(done, tuple) else (done, "")

    async def _loudness(self, want: dict) -> Result:
        do = want["do"]
        wanted, size = int(want.get("level", -1)), int(want.get("size") or 10)
        level = wanted
        if do == "volume" and level < 0:
            do = "level"
        order = {"do": "volume", "level": min(level, 100)} if do == "volume" else {"do": "step", "by": size if do == "louder" else -size} if do in ("louder", "quieter") else {"do": do}
        now = await link.do("sound", **order)
        self._at = time.monotonic()
        level, was = now["level"], now["was"]
        if do != "level":
            skills.before(f"the phone's volume was {was}")
            runner.about_to("phone volume", was, level)
        if do == "mute":
            return Result("Your phone's sound is off. Calls still ring.")
        if do == "level":
            return Result(f"The volume on your phone is at {level} percent{', and muted' if now['muted'] else ''}.")
        if do in ("louder", "quieter") and level == was:
            return Result("Your phone is as loud as it gets." if do == "louder" else "Your phone is silent already.")
        if do == "volume" and abs(level - min(wanted, 100)) > 7:  # phones have about 15 steps
            return Result(f"I couldn't set your phone's volume to {wanted} percent. It is at {level}.", how=How.NOT_DONE)
        return Result(f"{'Volume' if self.here else 'Your phone is'} at {level} percent.")
