"""ARCON's rough book: where it jots down what it must not lose while it does several things.

- Sums: the steps and results, worked out by calc.py and never by a model. "Plus 5 percent" goes on from the last one,
  and "call that rent" gives a result a name.
- What to do next: "when the recording is done, open the folder", "stop the music in 30 minutes". ARCON comes back to it
  by itself when the moment is there.
- What to keep in mind for now: "keep in mind that I parked on level 3". Gone after a day; MEMORY.md is for longer.
- What was left of a request when the user said stop, so "did you forget anything?" has an answer.

The user sees all of it on the page "Rough book" in Obsidian.
"""

import asyncio
import contextlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from loguru import logger

import calc
import music
import pc
import runner
import skills
import vault
from reminders import at_fields, clock_words, day_words, length_words
from skills import REQUEST, Skill, Turns, bare, to_you
from verdict import last_question, last_request, verdict

STATE = vault.STATE / "rough.json"
KEPT = 24 * 3600  # seconds something is kept in mind
SUM_LASTS = 15 * 60  # seconds in which "times 3" goes on from the last result
LATE = 15 * 60  # something that was due while ARCON was off is still done within this time


@dataclass
class Entry:
    kind: str  # "after" something, "keep" in mind, a "sum", or what was "left" undone
    text: str  # what is on the page
    at: float = field(default_factory=time.time)
    do: str = ""  # for "after": the request to carry out
    after: str = ""  # for "after": what it waits for, one of EVENTS or "time" or "song"
    due: float = 0.0
    sure: bool = False  # for "after": the user has already said yes to it
    # For what moments.py waits for ("when:back", "when:web" ...):
    say: str = ""  # what to tell the user then, instead of doing something
    what: str = ""  # the app, or what has to be so
    level: int = 0  # of the battery
    again: bool = False  # every time, not only once


class Book:
    def __init__(self):
        self.entries: list[Entry] = []
        self.values: dict[str, float] = {}
        self.last: tuple[float, float, str] | None = None  # when, the last result, its unit
        self._dirty = asyncio.Event()
        self.untold = True  # the brain has not seen what is kept in mind
        self.read()

    def read(self):
        """Also when another machine's entries came in."""
        try:
            kept = json.loads(STATE.read_text("utf-8"))
            self.entries, self.values = [Entry(**e) for e in kept["entries"]], kept["values"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self.untold = True

    def jot(self, entry: Entry) -> Entry:
        self.entries.append(entry)
        self.untold = self.untold or entry.kind == "keep"
        self.save()
        return entry

    def cross_out(self, entry: Entry):
        if entry in self.entries:
            self.entries.remove(entry)
            self.save()

    def settled(self, verb: str):
        """The user did this now, so it need not be done later: "mute it for two minutes ... unmute it"."""
        for entry in self.of("after"):
            if entry.after == "time" and re.match(rf"{verb}\b", entry.do or "", re.I):
                self.cross_out(entry)

    def of(self, kind: str) -> list[Entry]:
        return [e for e in self.entries if e.kind == kind and not (kind == "keep" and time.time() - e.at > KEPT)]

    def clear(self):
        self.entries, self.values, self.last = [], {}, None
        self.save()

    def save(self):
        old = time.time() - KEPT
        self.entries = [e for e in self.entries if e.kind == "after" or e.at > old][-80:]
        text = json.dumps({"entries": [asdict(e) for e in self.entries], "values": self.values}, ensure_ascii=False)
        STATE.write_text(text, "utf-8")
        if STATE.read_text("utf-8") != text:
            raise runner.NotWritten("of plans for later")
        self._dirty.set()

    @property
    def recent(self) -> float | None:
        """The last result, if it was a moment ago."""
        return self.last[1] if self.last and time.time() - self.last[0] < SUM_LASTS else None

    def page(self) -> str:
        clock = lambda e: f"{datetime.fromtimestamp(e.at):%H:%M}"
        parts = ["# Rough book", "", "ARCON's scratch paper. It keeps the last 24 hours, and ARCON writes this page anew all the time, so put your own notes on another page."]
        for title, lines in (
            ("Still to do", [f"- [ ] {e.text}" for e in self.of("after")]),
            ("Not done, because you said stop", [f"- {clock(e)} {e.text}" for e in self.of("left")]),
            ("Keep in mind for now", [f"- {clock(e)} {e.text}" for e in self.of("keep")]),
            ("Numbers with a name", [f"- {name}: {calc.spoken(value)}" for name, value in self.values.items()]),
            ("Sums", [f"- {clock(e)} {e.text}" for e in self.of("sum")]),
        ):
            if lines:
                parts += ["", f"## {title}", "", *lines]
        return "\n".join(parts) + "\n"

    def plans(self) -> str:
        """What is still to be done, for hands.py."""
        return "\n".join(f"{n}. {e.do or e.say} ({'at ' + time.strftime('%H:%M', time.localtime(e.due)) if e.after == 'time' else e.text.partition(':')[0]})" for n, e in enumerate(self.of("after"), 1))

    def for_brain(self) -> str:
        """What is kept in mind, once per call and after each change."""
        if not self.untold:
            return ""
        self.untold = False
        kept = [e.text for e in self.of("keep")]
        return f"In your rough book, things the user wants you to keep in mind for now: {'; '.join(kept)}." if kept else ""


book = Book()


# -- coming back to it -----------------------------------------------------------------------------

# What can be waited for: whether it is still going on, and once it is over, how it went: True, False, or None if that
# is not known. server.py fills this in.
EVENTS: dict[str, tuple[Callable[[], bool], Callable[[], bool | None]]] = {}
working: Callable[[], str] = lambda: ""  # what ARCON is doing in the background; server.py puts it here
NAMES = {"recording": "the recording", "research": "the report", "build": "the build", "test": "the tests", "lint": "the lint check", "download": "the download"}
NEEDS_SUCCESS = re.compile(r"\b(deploy|push|publish|commit|merge|release|build|tests?|server)\b", re.I)  # pointless after a failed build


async def ready():
    """Returns once the plans are up to date. server.py puts its own here."""


def mine(entry: Entry) -> bool:
    """Whether this machine has to look after a plan. server.py puts its own here: two machines may know the same plan."""
    return True


async def carry_out(command: str, why: str = "", sure: bool = False):
    """Do a request the user made for later. server.py puts its own here."""


async def timers() -> list[dict]:
    """The timers and alarms that are running. server.py puts its own here."""
    return []


async def begin_watching(what: str) -> tuple[str, str]:
    """Watch the window in front until something in it is done: (a name for EVENTS, what is in the way)."""
    return "", "I can't watch that."


async def happened(event: str, well: bool | None = True):
    """Something ended: do what was to come after it."""
    for entry in [e for e in book.of("after") if e.after == event and mine(e)]:
        book.cross_out(entry)
        if well or well is False and not NEEDS_SUCCESS.search(entry.do):
            logger.info(f"Rough book: {event} is over, now the next thing")
            await carry_out(entry.do, "The song is over." if event == "song" else "", entry.sure)
        else:
            await skills.speak_up(f"So I didn't do what was to come after it: {entry.do}.")


async def look_at_events():
    for event in {e.after for e in book.of("after") if mine(e)} & EVENTS.keys():
        going, how = EVENTS[event]
        if not await asyncio.to_thread(going):
            await asyncio.sleep(1.5)  # it is announced first
            await happened(event, how())
            if event.startswith("watch"):
                EVENTS.pop(event, None)


async def keep():
    """Runs as long as ARCON does: looks what is over, and writes the page."""
    with contextlib.suppress(TimeoutError):  # on the server: the PC may have done some of it
        await asyncio.wait_for(ready(), 60)
    song, written = None, ""
    lost = [e for e in book.of("after") if mine(e) and e.after != "time" and not e.after.startswith("when:")]  # what they waited for ended with the last run
    for entry in lost:
        book.cross_out(entry)
    if lost:
        await skills.speak_up(f"I was restarted, so I no longer wait to do this: {'; '.join(e.do for e in lost)}.")
    while True:
        try:
            for entry in [e for e in book.of("after") if e.after == "time" and e.due <= time.time() and mine(e)]:
                book.cross_out(entry)
                if time.time() - entry.due < LATE:
                    logger.info("Rough book: it is time for something")
                    await carry_out(entry.do, "It's time.", entry.sure)
                else:
                    await skills.speak_up(f"I was off when I should have done this: {entry.do}.")
            await look_at_events()
            if any(e.after == "song" for e in book.of("after")):
                now = await playing_now()
                if song and now != song:
                    song = None
                    await happened("song")
                else:
                    song = now or song
            else:
                song = None
            if book._dirty.is_set():
                book._dirty.clear()
                text = book.page()
                if text != written and (book.entries or book.values or vault.page(vault.ROUGH).exists()):
                    await asyncio.to_thread(vault.write, vault.page(vault.ROUGH), text)
                    written = text
        except Exception as e:
            logger.warning(f"Rough book: {e!r}")
        await asyncio.sleep(1 if song else 2)


async def playing_now() -> tuple[str, str] | None:
    for player in await music.players():
        if music.playing(player):
            return await music.song(player)
    return None


# -- requests --------------------------------------------------------------------------------------

ROUGH = r"(?:(?:your|the|my|arcon's) )?(?:rough ?(?:book|ground|pad|paper|work|notes?)|scratch ?(?:pad|book|paper)|scribble ?(?:pad|book))"
OVER = r"(?:(?:is|are|has|have|gets|'s|\u2019s) )?(?:been )?(?:done|finished|finishes|finish|ready|complete|completed|completes|over|ended|ends|stopped|stops|through|saved|loaded)"
WHAT = r"(?P<what>(?:the |this |that |my |your |it|they)?[\w' -]{0,40}?)"
THEN = r"(?:when|once|after|as soon as|the moment)"
LATER = (
    re.compile(rf"{THEN} {WHAT} ?{OVER},? (?:then |please |can you |could you |you can |just )*(?P<do>.+)", re.I),
    re.compile(rf"(?P<do>.+?),? {THEN} {WHAT} ?{OVER}", re.I),
    re.compile(r"after (?P<what>this|that|the) (?P<song>song|track)(?: (?:is over|ends|is done|finishes))?,? (?P<do>.+)|(?P<do2>.+?) after (?P<what2>this|that|the) (?P<song2>song|track)(?: (?:is over|ends|is done|finishes))?", re.I),
)
WHENEVER = re.compile(r"(?:when|once|as soon as|the moment|if) (?:i|we|he|she|they|it|my|the|mum|mom|dad)\b.+?, ?(?:then |please )*(?P<do>.+)", re.I)
SPELLED = "one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty forty-five fifty sixty ninety".split()
NUMBERS = dict(zip(SPELLED, (*range(1, 13), 15, 20, 30, 40, 45, 50, 60, 90)))
WORDY = "|".join(sorted((w.replace("-", "[ -]") for w in SPELLED), key=len, reverse=True))
LENGTH = rf"(?P<n>\d+(?:\.\d+)?|{WORDY}|half an|an?|a couple of|a few|the next)(?P<half> and a half)? (?P<size>seconds?|minutes?|mins?|hours?)(?P<half2> and a half)?(?: from now)?"
IN = (re.compile(rf"(?:in|after) {LENGTH},? (?:please |can you |then )*(?P<do>.+)", re.I), re.compile(rf"(?P<do>.+?) (?:in|after) {LENGTH}", re.I))
# "Record my screen for 10 seconds": it is started now, and what ends it is for later.
FOR = re.compile(rf"(?P<do>.+?) for {LENGTH}", re.I)
UNDO = (
    (re.compile(r"(?:start |begin |make )?(?:a )?(?:screen |voice |video |audio )?record(?:ing)?\b", re.I), "stop recording"),
    (re.compile(r"(?:play|put on)\b(?! (?:chess|games?|cards|football|cricket))", re.I), "pause the music"),
    (re.compile(r"(?:pause|stop) (?:the |this |my )?(?:music|song|spotify|playback)\b", re.I), "resume the music"),
    (re.compile(r"mute\b", re.I), "unmute"),
    (re.compile(r"(?:turn|switch) off (?:the |my )?(?P<what>wi-?fi|bluetooth)\b", re.I), "turn on {what}"),
)
CLOCK = rf"(?P<at>(?:tomorrow |tonight |today )?at (?:(?:\d{{1,2}}|{'|'.join(SPELLED[:12])})(?:[:.]\d\d)?(?: ?[ap]\.?m\.?)?|noon|midnight)(?: ?(?:o'clock))?(?: (?:tomorrow|tonight|today|in the (?:morning|afternoon|evening)|at night))?)"
AT = (re.compile(rf"{CLOCK},? (?:please |can you )*(?P<do>.+)", re.I), re.compile(rf"(?P<do>.+?) {CLOCK}", re.I))
ACTION = re.compile(r"(?:open|close|play|pause|stop|start|mute|unmute|turn|set|lock|run|take|record|show|skip|switch|shut|restart)\b", re.I)
PLAIN_ACTION = re.compile(r"(?:open|close|pause|mute|unmute|lock|shut ?down|restart)\b(?! (?:the )?(?:deal|door|shop|store|office))", re.I)
NOT_LATER = re.compile(r"(?:(?:make|take|write|create|add|leave) (?:a |me a |an? \w+ )?note|note|jot|write|add|put\b.+\b(?:list|notes?|queue)|keep|remember|remind|wake|set (?:an?|the|my) (?:alarm|timer|reminder)|tell me$|let me know$|notify me$|say something$|what|who|why|how|when|where|is|are|do|does|did|i|you|he|she|we|they|it)\b", re.I)
READ = re.compile(
    rf"(?:what(?:'s| is| do you have|'s written| have you written)|read(?: me| out)?|show(?: me)?|open|check|tell me what's|look (?:in|at|into))(?: down)?(?: (?:in|on|from))? {ROUGH}(?: (?:right )?now)?"
    r"|what are you (?:doing|working on|waiting for|up to)(?: right now| at the moment| now)?|what(?:'s| is) still (?:open|pending|left to do for you)|did you forget (?:anything|something)|what (?:else )?(?:do you|did you) still (?:have|need) to do|what did i (?:ask|tell) you to keep in mind|what are you keeping in mind|are you waiting for (?:anything|something)|what (?:did you plan|have you planned|do you have planned|are you going to do|will you do|is planned|did i ask you to do)(?: (?:for )?later)?|what(?:'s| is) (?:the plan|planned)(?: for later)?",
    re.I,
)
KEEP = re.compile(
    rf"(?:keep|bear|hold)(?: it| this| that)? in mind(?: for now| for today| for a (?:moment|minute|while))?[:,]? (?:that )?(?P<a>.{{3,}})|(?:write|put|jot|note|add)(?: this| that)?(?: down)? (?:in|on|into|to) {ROUGH}[:,]? (?:that )?(?P<b>.{{3,}})"
    rf"|(?:write|put|jot|note|add)(?: down)? (?P<c>.+?) (?:in|on|into|to) {ROUGH}|(?:hold|keep) (?:on to )?(?:that|this) thought[:,] (?P<d>.{{3,}})|for now,? (?:remember|keep in mind) (?:that )?(?P<e>.{{3,}})",
    re.I,
)
CLEAR = re.compile(rf"(?:clear|empty|wipe|erase|clean|reset|delete) (?:out |up |everything (?:in|on|from) )?{ROUGH}", re.I)
NAME = re.compile(r"(?:call|name) (?:that|it|this|the (?:result|number))(?: number| result)? (?:the |my )?(?P<name>[a-z][\w ]{1,24})|(?:save|keep|store|remember) (?:that|it|this|the (?:result|number))(?: number| result)? (?:as|under)(?: the name)? (?:the |my )?(?P<name2>[a-z][\w ]{1,24})", re.I)
DROP = re.compile(r"(?:cancel|forget|drop|skip|stop) (?:what you (?:wanted|were going|were about|have|had) to do(?: (?:next|later|then|after that))?|the follow-?up|all (?:the )?follow-?ups|your plans?|everything you are waiting for)|don't do (?:that|it) (?:any ?more|later|then|after all)", re.I)
TAKE_BACK = re.compile(r"(?:no,? )?(?:cancel|forget|undo|scratch) (?:that|it)|never ?mind(?: that| it)?|(?:no,? )?(?:don't|do not)(?: do (?:that|it))?|leave it", re.I)
SUMS = re.compile(
    r"\d.*(%|\b(?:percent|percentage|calculate|compute|times|multipl\w+|divide\w*|split|share|each|average|total|altogether|interest|per (?:day|week|month|year|hour|person|km|litre|liter)|a (?:day|week|month|year)|every (?:day|week|month|year)|square\w*|root|sum|add(?:ed)?|plus|minus|tip|discount|tax|gst|convert|kilomet\w+|miles?|how (?:much|many|long|old|far)|cost\w*|save|left|remain\w*|days?|weeks? (?:from|after|before))\b)"
    r"|\b(?:calculate|compute|percent|percentage|how much|how many)\b.*\d|\bhow many (?:days|weeks|months) (?:until|till|to|are left|since|between|are there)\b|\bwhat (?:date|day)\b.*\b(?:\d+ (?:days|weeks|months)|after|from now)\b",
    re.I | re.S,
)

THEN_ON = re.compile(r"\b(?:and|then|plus)\b.*\b(?:add|plus|minus|take (?:off|away)|tip|tax|gst|vat|percent|more|less|times|divide|split)\b", re.I)  # one sum in two steps
NO_SUM = re.compile(r"(?:set|turn|play|open|close|skip|raise|lower|remind|mute|record|show|search|put it|make it)\b", re.I)

STEPS = """\
You turn what a user says to a voice assistant into formulas for a calculator. You never work anything out yourself. Reply as JSON:
{"steps": [{"name": ..., "formula": ...}], "unit": ..., "say": ..., "rest": ...}
- steps: one or more, in order. A formula has numbers, + - * / ** ( ), and sqrt, round, floor, ceil, min, max, sum, average, median, log, log10, exp, factorial, sin, cos, tan (degrees), convert(5, "mile", "km"), date("2027-03-01") and today. It may use the names of earlier steps and of the known numbers. A date minus a date gives days; a date plus a number gives a date. Names are short words in lower case with underscores.
- unit: of the last step: "rupees", "km", "days", "percent", or "".
- say: one short spoken sentence with the answer, with the name of a step in curly brackets where its number belongs, like "Each of you pays {each} rupees." No number of your own in it.
- rest: anything else they ask for in the same message that is no sum, in their own words, else "".
Earlier messages can say what is meant: "And 20 percent?" after "What is 18 percent of 4,250?" is 4250 * 0.20.
Reply with {"steps": []} if it is not something to work out: a fact to look up, prices or numbers they do not give, a time, an amount in a story, a request for something else.
A month is 30 days unless they name it. Interest compounds once a year unless they say so. A lakh is 100000, a crore is 10000000.

Examples:
"The bill is 2,340, add a 10 percent tip and split it between 4 of us." -> {"steps": [{"name": "total", "formula": "2340 * 1.10"}, {"name": "each", "formula": "total / 4"}], "unit": "", "say": "With the tip it's {total}, so {each} each.", "rest": ""}
"If I save 3000 a month at 7 percent for 5 years, what do I have?" -> {"steps": [{"name": "rate", "formula": "0.07 / 12"}, {"name": "total", "formula": "3000 * ((1 + rate) ** 60 - 1) / rate"}], "unit": "", "say": "You would have {total} after 5 years.", "rest": ""}
"How many days until the first of March?" -> {"steps": [{"name": "days", "formula": "date(\\"2027-03-01\\") - today"}], "unit": "days", "say": "{days} days.", "rest": ""}
"What did 3 idiots earn at the box office?" -> {"steps": [], "unit": "", "say": "", "rest": ""}
"My flight has 2 stops and takes 14 hours." -> {"steps": [], "unit": "", "say": "", "rest": ""}
"""
STEPS_SHAPE = {
    "type": "object",
    "properties": {
        "steps": {"type": "array", "maxItems": 8, "items": {"type": "object", "properties": {"name": {"type": "string"}, "formula": {"type": "string"}}, "required": ["name", "formula"]}},
        "unit": {"type": "string"}, "say": {"type": "string"}, "rest": {"type": "string"},
    },
    "required": ["steps", "unit", "say", "rest"],
}  # fmt: skip


def seconds_of(match: re.Match) -> int:
    many = (NUMBERS | {"a": 1, "an": 1, "the next": 1, "half an": 0.5, "a couple of": 2, "a few": 3}).get(match["n"].lower().replace("forty five", "forty-five")) or float(match["n"])
    return round((many + bool(match["half"] or match["half2"]) / 2) * {"s": 1, "m": 60, "h": 3600}[match["size"][0].lower()])


def last_part(do: str) -> tuple[str, str] | None:
    """("open Chrome", "close Chrome") for "open Chrome and close it"."""
    cuts = [c for c in skills.NEXT.finditer(do) if ACTION.match(do[c.end() :])]
    if not cuts:
        return None
    first, last = do[: cuts[-1].start()], do[cuts[-1].end() :]
    if named := re.match(r"(?:(?P<play>play|put on|resume)|open|launch|start|run|turn on|switch on)\b (?:the |my )?(?P<what>.+)", bare(first), re.I):
        last = re.sub(r"\b(?:it|that|them)\b", "the music" if named["play"] else lambda m: named["what"], last, count=1, flags=re.I)
    return first, last


def aloud(entry: Entry) -> str:
    """A plan as ARCON says it. On the page it stands with the time it was asked."""
    if entry.after != "time" or not entry.due:
        return entry.text
    left, moment = entry.due - time.time(), datetime.fromtimestamp(entry.due)
    when = f"at {clock_words(moment)}" if left > 3600 else f"in {length_words(max(1, round(left / 60)) * 60 if left > 90 else max(1, round(left)))}"
    return f"{entry.do} {when}"


A_TIME = re.compile(r"\bat (?:\d{1,2}(?::\d\d)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b(?:\s?[ap]\.?m\b\.?)?", re.I)


class Rough(Skill):
    def __init__(self, knows: Callable[[str], bool] = lambda text: False):
        super().__init__()
        self._knows = knows  # whether another feature knows a request by heart
        self._new: Entry | None = None  # the plan just made, for "no, cancel that"
        self._new_at = 0.0

    # -- reading a request ------------------------------------------------------------------------

    def plain(self, text: str) -> dict | None:
        said = bare(text)
        if later := self.later(said):
            return later
        if READ.fullmatch(said):
            return {"do": "read"}
        if CLEAR.fullmatch(said):
            return {"do": "clear"}
        if DROP.fullmatch(said) and book.of("after"):
            return {"do": "drop"}
        if self._new and time.monotonic() - self._new_at < 25 and TAKE_BACK.fullmatch(said):
            return {"do": "drop", "one": True}
        if match := KEEP.fullmatch(said):
            return {"do": "keep", "text": next(filter(None, match.groups())), "open_end": True}
        if (match := NAME.fullmatch(said)) and book.recent is not None:
            return {"do": "name", "name": match["name"] or match["name2"]}
        if named := re.fullmatch(r"what(?:'s| is| was) (?:the |my )?(.+)", said, re.I):
            if named[1].lower() in book.values:
                return {"do": "value", "name": named[1].lower()}
            if re.fullmatch(r"(?:last |latest )?(?:result|sum|number again)", named[1], re.I) and book.recent is not None:
                return {"do": "value", "name": ""}
        if self._with_names(said) and not (THEN_ON.search(said) and calc.straight(re.split(r"\b(?:and|then)\b", said)[0])) and (found := calc.straight(self._with_names(said), book.recent is not None)):
            return {"do": "sum", "formula": found[0], "unit": found[1], "asked": said}
        return None

    def split(self, text: str) -> dict | None:
        # "Split 1200 between 5 and add a 10 percent tip" is one sum, for the model to write in steps.
        return None if THEN_ON.search(text) and len(re.findall(r"\d+", calc.digits(text))) > 2 and not self.later(bare(text)) else super().split(text)

    def _with_names(self, said: str) -> str:
        """The words with the numbers that have a name in place of it."""
        for name in sorted(book.values, key=len, reverse=True):
            said = re.sub(rf"\b(?:the |my )?{re.escape(name)}\b", repr(book.values[name]).removesuffix(".0"), said, flags=re.I)
        return said

    def later(self, said: str) -> dict | None:
        """ "When the recording is done, open the folder"; "stop the music in 30 minutes"."""
        for pattern in LATER:
            if not (match := pattern.fullmatch(said)):
                continue
            found = match.groupdict()
            do, what = (found.get("do") or found.get("do2") or "").strip(" ,."), (found.get("what") or "").strip()
            event = "song" if found.get("song") or found.get("song2") or re.search(r"\b(song|track)\b", what, re.I) else self._event(what)
            if event and self._wish(do):
                return {"do": "later", "after": event, "what": what, "command": do, "open_end": True}
        if (match := WHENEVER.fullmatch(said)) and self._sure_wish(match["do"].strip(" ,.")):
            return {"do": "unclear"}  # else it would be done right now
        for pattern in IN:
            if (match := pattern.fullmatch(said)) and self._sure_wish(do := match["do"].strip(" ,."), ACTION):
                if pattern is IN[1] and (parts := last_part(do)):  # "Play some music and stop it in 30 minutes"
                    return {"do": "later", "after": "time", "seconds": seconds_of(match), "command": parts[1], "rest": parts[0]}
                return {"do": "later", "after": "time", "seconds": seconds_of(match), "command": do}
        if (match := FOR.fullmatch(said)) and (end := next((e.format(**hit.groupdict()) for start, e in UNDO if (hit := start.match(match["do"]))), "")):
            return {"do": "later", "after": "time", "seconds": seconds_of(match) + (6 if "recording" in end else 0), "command": end, "rest": match["do"], "long": seconds_of(match)}
        for pattern in AT:
            if (match := pattern.fullmatch(said)) and self._sure_wish(do := match["do"].strip(" ,."), PLAIN_ACTION):
                words = lambda m: str(NUMBERS[m[0].lower()])
                return {"do": "later", "after": "time", "at": re.sub(rf"\b(?:{'|'.join(SPELLED[:12])})\b", words, match["at"], flags=re.I), "command": do}
        return None

    def _wish(self, do: str) -> bool:
        return bool(do) and not NOT_LATER.match(do) and bool(REQUEST.match(do) or self._knows(do))

    def _sure_wish(self, do: str, action: re.Pattern = re.compile("$^")) -> bool:
        """Whether this can only be a request. `action`: verbs that are enough, because it must not be done right now."""
        return bool(do) and not NOT_LATER.match(do) and (self._knows(do) or self._knows(skills.NEXT.split(do)[0]) or bool(action.match(do)))

    def _event(self, what: str) -> str:
        """What is meant by "the recording" or "that"."""
        what = what.lower()
        for event, words in (("recording", r"record|obs"), ("research", r"research|report"), ("download", r"download"), ("build", r"build|compil"), ("test", r"tests?\b"), ("lint", r"lint")):
            if re.search(rf"\b(?:{words})", what):
                return event
        if re.fullmatch(r"(?:it|that|this|you|they)(?: all)?", what):  # what ARCON is busy with, or what is on the screen
            return next((e for e in NAMES if e in EVENTS and EVENTS[e][0]()), "" if what.startswith("you") else "watch")
        if re.search(r"\b(upload|install\w*|update|render\w*|export|import|copy\w*|transfer|loading|training|script|command|conversion|scan|backup|progress|page|window|video|print\w*)\b", what):
            return "watch"
        return ""

    def _worth(self, heard: str) -> bool:
        return bool(SUMS.search(heard)) and not skills.LESSON.match(heard) and not NO_SUM.match(bare(heard))

    def same(self, want: dict):
        return want.get("do"), want.get("formula") or want.get("command") or want.get("text") or time.monotonic()

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        heard = turns[-1][1]
        if self.question:
            asked, (answer, _) = self.question, verdict(heard, last_question(turns), last_request(turns))
            if asked["do"] == "step" and answer == "yes":
                self.question = None
                return "", asked["text"], ""  # now it is a request like any other
            if answer:
                return await super().handle(turns, sure)
            self.question = None
        if self.plain(heard) or self.split(heard):
            return await super().handle(turns, sure)
        # Everything but a sum in a story is known by heart.
        return await self._reckon(turns) if self._worth(heard) else ("", heard, "")

    # -- doing it ---------------------------------------------------------------------------------

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        logger.info(f"Rough book: {do}")  # what is in it stays out of the log
        if do == "sum":
            try:
                if said := calc.times(want["formula"], want["unit"]):
                    book.jot(Entry("sum", f"{want['asked']}: `{want['formula']}` = {said}"))
                    return f"{said[0].upper()}{said[1:]}.", ""
                value = calc.work_out(want["formula"], {"last": book.recent} if book.recent is not None else None)
            except ValueError as e:
                return ("That can't be divided by zero." if "zero" in str(e) else "I can't work that out."), ""
            return f"{self._noted(want['asked'], want['formula'], value, want['unit'])}.", ""
        if do == "later":
            return await self._plan(want), ""
        if do == "unclear":
            return "I can't tell when that is. Give me a time, or something I can see on your screen.", ""
        if do == "read":
            self._heard = turns[-1][1]
            return self._read(), ""
        if do == "clear":
            left = book.plans()
            book.clear()
            return "Okay, all of that is dropped." if left else "Okay, my rough book is empty.", ""
        if do == "change":
            return await self._change(want), ""
        if do == "drop":
            waiting = book.of("after")
            chosen = [waiting[n - 1] for n in want.get("which") or [] if 0 < n <= len(waiting)] or [self._new if self._new in waiting else waiting[-1]] if waiting else []
            if len(waiting) > 1 and len(chosen) == 1 and "which" in want:  # the number can be wrong, their words are not
                said = {w[:5] for w in re.findall(r"[a-z]{4,}", turns[-1][1].lower())} - {"okay", "forge", "cance", "that", "when", "stop", "tell", "remin", "never", "minds", "more", "done", "dont", "plan"}
                fits = [sum(w in f"{e.text} {e.do} {e.say}".lower() for w in said) for e in waiting]
                if max(fits) > fits[waiting.index(chosen[0])]:
                    chosen = [waiting[fits.index(max(fits))]]
            for entry in chosen if want.get("one") or "which" in want else waiting:
                skills.before(f"it was planned: {entry.text}")
                book.cross_out(entry)
            self._new = None
            if "which" in want and not waiting:
                return "There is nothing planned.", ""
            if "which" in want and len(waiting) > len(chosen):  # so they hear which one it was
                return f"Okay, forgotten: {'; '.join(to_you(aloud(e)) for e in chosen)}.", ""
            return "Okay, I won't.", ""
        if do == "keep":
            text = want["text"].strip()
            book.jot(Entry("keep", text[0].upper() + text[1:]))
            return "Okay, I'll keep that in mind for today.", ""
        if do == "name":
            name = want["name"].strip().lower()
            book.values[name] = book.recent
            book.save()
            return f"Okay, {name} is {calc.spoken(book.recent, book.last[2])}.", ""
        value = book.values[want["name"]] if want["name"] else book.recent
        return f"{want['name'].capitalize() or 'It'} is {calc.spoken(value)}." if want["name"] else f"It was {calc.spoken(value, book.last[2])}.", ""

    def _noted(self, asked: str, formula: str, value, unit: str) -> str:
        """Write a sum down; returns the result as spoken."""
        say = calc.spoken(value, unit)
        if not isinstance(value, date):
            book.last = time.time(), float(value) if isinstance(value, float) else value, unit
        book.jot(Entry("sum", f"{asked}: `{formula}` = {say.removeprefix('about ')}"))
        return say[0].upper() + say[1:]

    async def _reckon(self, turns: Turns) -> tuple[str, str, str]:
        """A sum in a story: a model writes the formulas, and calc.py works them out."""
        heard = turns[-1][1]
        known = book.values | ({"last": book.recent} if book.recent is not None else {})
        prompt = f"{STEPS}\nToday is {datetime.now():%A %Y-%m-%d}." + (f" Known numbers: {', '.join(f'{re.sub(r"\W+", "_", k)} = {v}' for k, v in known.items())}." if known else "")
        read = await skills.read(prompt, STEPS_SHAPE, turns, 420)
        if not read["steps"]:
            return "", heard, ""
        names = {re.sub(r"\W+", "_", k): v for k, v in known.items()}
        lines = []
        try:
            for step in read["steps"]:
                name = re.sub(r"\W+", "_", step["name"].strip().lower()) or "result"
                names[name] = calc.work_out(step["formula"], names)
                lines.append((name, step["formula"], names[name]))
        except ValueError as e:
            logger.info(f"Rough book: could not work out a formula ({e})")
            return "", heard, ""
        name, formula, value = lines[-1]
        steps = "; ".join(f"{n} = `{f}` = {calc.spoken(v)}" for n, f, v in lines)
        if not isinstance(value, date):
            book.last = time.time(), value, read["unit"]
        book.jot(Entry("sum", f"{heard} {steps}"))
        logger.info("Rough book: worked it out")
        return self._sentence(read, names, value, heard), read["rest"].strip() if REQUEST.match(read["rest"].strip()) else "", ""

    def _sentence(self, read: dict, names: dict, value, heard: str) -> str:
        """The model's sentence with the real numbers in it, if it is safe to use."""
        say = read["say"].strip()
        holes = re.findall(r"\{(\w+)\}", say)
        said = set(re.findall(r"\d+(?:\.\d+)?", heard.replace(",", "")))
        loose = set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\{\w+\}", "", say).replace(",", "")))
        if holes and all(h in names for h in holes) and loose <= said and any(names[h] == value for h in holes):
            return re.sub(r"\{(\w+)\}", lambda m: calc.spoken(names[m[1]]), say)
        text = calc.spoken(value, read["unit"])
        return f"{text[0].upper()}{text[1:]}."

    async def _change(self, want: dict) -> str:
        """Another time or another thing for something that is planned: "turn it off in 30 minutes ... make that an hour"."""
        waiting = book.of("after")
        if not waiting:
            return "Nothing is planned that I could change."
        chosen = [waiting[n - 1] for n in want.get("which") or [] if 0 < n <= len(waiting)]
        old = chosen[0] if chosen else self._new if self._new in waiting else waiting[-1]
        new = {"do": "later", "exact": True, "command": want.get("command") or old.do, "say": want.get("say") or old.say, "after": want.get("after") or "", "what": want.get("what") or old.what, "level": want.get("level") or old.level, "every_time": old.again, "yes": old.sure}
        inside = f"{old.do or ''} {old.say or ''}"
        if want.get("time") and old.after != "time" and want.get("after") in (None, "", "time") and not want.get("command") and A_TIME.search(inside):
            # "When I open Steam, remind me to stop at ten ... make that eleven" is not about when to remind.
            hour, minute = map(int, want["time"].split(":")[:2])
            said_ = f"at {(hour - 1) % 12 + 1}{f':{minute:02}' if minute else ''} {'PM' if hour >= 12 else 'AM'}"
            new |= {name: A_TIME.sub(said_, new[name], count=1) for name in ("command", "say") if new[name]} | {"after": old.after.removeprefix("when:")}
        elif want.get("longer") and old.after == "time":
            new |= {"after": "time", "seconds": max(1, round(old.due + want["longer"] * 60 - time.time()))}
        elif want.get("minutes"):
            new |= {"after": "time", "seconds": max(1, round(float(want["minutes"]) * 60))}
        elif want.get("time"):
            new |= {"after": "time", "at": f"at {want['time']}"}
        elif not new["after"]:
            new["after"] = old.after.removeprefix("when:")
            if old.after == "time":
                new["seconds"] = max(1, round(old.due - time.time()))
        if new["after"] == "time" and not new["command"]:
            new["command"] = f"tell me: {new['say']}"
        before = book.of("after")
        said = await self._plan(new)
        if any(e not in before for e in book.of("after")):  # only when the new one is there
            book.cross_out(old)
        return said

    async def _plan(self, want: dict) -> str:
        after, command = want["after"], want["command"]
        if after == "timer":
            name = re.sub(r"\b(?:the|my|timer|alarm)\b", " ", (want.get("what") or "").lower()).strip()
            jobs = sorted((j for j in await timers() if j["state"].get("nextRunAtMs")), key=lambda j: j["state"]["nextRunAtMs"])
            alarm = re.search(r"\balarm\b", want.get("what") or "")
            fits = [j for j in jobs if name in j["name"].lower() and (j["name"].endswith("timer") != bool(alarm))]
            if not fits:
                return f"There is no {name + ' ' if name else ''}{'alarm' if alarm else 'timer'} running, so I wouldn't know when. Shall I set one? Tell me how long." if not alarm else "No alarm is set, so I wouldn't know when."
            called = f"the {fits[0]['name']}" if fits[0]["name"].endswith("timer") else "your alarm"
            entry = Entry("after", f"when {called} goes off: {command}", do=command, after="time", due=fits[0]["state"]["nextRunAtMs"] / 1000 + 3)
            self._new, self._new_at = book.jot(entry), time.monotonic()
            command = to_you(command.strip(" ."))
            return f"Okay, when {called} goes off I'll {command[:1].lower()}{command[1:]}."
        if after in moments.WHENS:
            return self._wait_for(want)
        leaves = (pc.Computer().plain(command) or {}).get("do") in ("shutdown", "restart", "sleep")
        if after not in ("time", "song", "watch") and (after not in EVENTS or not await asyncio.to_thread(EVENTS[after][0])):
            return f"I don't see {NAMES[after]} going on, so there is nothing to wait for."
        if leaves and not want.get("yes"):
            self.question = want  # asked now, because later nobody may be there to answer
            return f"You want me to {command[0].lower()}{command[1:]} then, without asking again. Is that right?"
        if after == "time":
            now = datetime.now()
            if "seconds" in want:
                if want["seconds"] > 300:
                    want["seconds"] = round(want["seconds"] / 60) * 60
                due = now.timestamp() + want["seconds"]
                when = f"in {length_words(want['seconds'])}"
            else:
                try:
                    moment = at_fields(want["at"], now)
                except ValueError as e:
                    return str(e) if str(e).endswith("?") else "I didn't catch the time."
                due, when = moment.timestamp(), f"{day_words(moment.date(), now)} at {clock_words(moment)}"
            entry = Entry("after", f"{when}, asked at {now:%H:%M}: {command}", do=command, after=after, due=due, sure=leaves)
        else:
            when = "after this song" if after == "song" else f"when {NAMES.get(after, want['what'])} {'are' if after == 'test' else 'is'} done"
            if after == "song":
                if not await playing_now():
                    return "No song is playing."
            elif after == "watch":
                after, problem = await begin_watching(want["what"])
                if problem:
                    return problem
            entry = Entry("after", f"{when}: {command}", do=command, after=after, sure=leaves)
        self._new, self._new_at = book.jot(entry), time.monotonic()
        if want.get("long"):
            return f"I'll {command} after {length_words(want['long'])}."
        if want.get("exact"):  # hands.py gives a short command, which can be said back
            command = to_you(command.strip(" ."))
            return f"Okay, {when} I'll {command[:1].lower()}{command[1:]}."
        return f"Okay, {when} I'll do that."

    def _wait_for(self, want: dict) -> str:
        """Something moments.py looks out for."""
        after, command, say = want["after"], want["command"].strip(" ."), (want.get("say") or "").strip(" .")
        what, level = (want.get("what") or "").strip(" ."), int(want.get("level") or 20)
        if after in ("opens", "closes"):
            found = moments.apps.find(what)[0]
            if not found:
                return f"There is no app called {what} on this PC." if what else "When which app opens?"
            what = found[0].name
        if after == "web" and not what:
            return "What should I look out for?"
        if after == "message":
            what = what or "somebody"
            if re.search(r"\b(wrote|writes|writing|messaged?|texted|texts)\b", say, re.I):
                say = ""  # that is told anyway
        if after in ("battery", "web") and re.match(r"(tell|notify|alert|warn|let) (me|you)\b(?! (?:to|about|how|what|which)\b)", command, re.I):
            command = ""  # "tell me the battery is at 30" when the battery is at 30
        say = re.sub(r"^(?:please )?(?:remind|tell) (?:me|you) (?:to |that )?(?=\w)", "", say, flags=re.I)  # "remind me to stop at ten" is brought up as "stop at ten"
        told, known = (set(re.findall(r"[a-z]{3,}|\d+", t.lower())) for t in (say, what))
        if after == "web" and len(told & known) * 3 >= len(told) * 2:
            say = ""  # the same as what is looked out for
        entry = Entry("after", "", do=command, after=f"when:{after}", say="" if command else f"{say[:1].upper()}{say[1:]}." if say else "", what=what, level=level, again=bool(want.get("every_time")))
        when = moments.words(entry)
        entry.text = f"{when}: {command or say or 'tell you'}"
        self._new, self._new_at = book.jot(entry), time.monotonic()
        if after == "web":
            return f"Okay. I'll look every quarter of an hour, and {'do it' if command else 'tell you'} when {what}."
        told = to_you(command or say)
        if after == "battery" and not command:
            told = ""  # "your battery is at 30 percent" says the same again
        return f"Okay, {when} I'll {told[:1].lower() + told[1:] if command else f'bring this up: {told}' if told else 'tell you'}."

    def _read(self) -> str:
        say = [now] if (now := working()) else []
        if plans := book.of("after"):
            say.append("I still have to do this: " + "; ".join(to_you(aloud(e)) for e in plans[:6]) + ".")
        import keeper  # what they left for later without a time

        if (items := keeper.ledger.open()) and not re.search(r"\b(?:book|sums?|paper)\b", self._heard, re.I):
            for i in items:
                i["told"] = True  # so "go on with it" knows what is meant
            keeper.ledger.listed = time.monotonic()
            say.append(keeper.words(items))
        if busy := [NAMES[e] for e, (going, _) in EVENTS.items() if e in NAMES and going()]:
            say.append(f"Going on right now: {', '.join(busy)}.")
        if left := book.of("left"):
            book.cross_out(left[-1])
            self.question = {"do": "step", "text": left[-1].text}
        if kept := book.of("keep"):
            say.append("I keep in mind: " + "; ".join(to_you(e.text) for e in kept[-4:]) + ".")
        if (sums := book.of("sum")) and not say and re.search(r"\b(book|sums?|paper)\b", self._heard, re.I):
            say.append(f"And {len(sums)} sum{'s' * (len(sums) != 1)}, the last one is {calc.spoken(book.recent, book.last[2])}." if book.recent is not None else f"And {len(sums)} older sum{'s' * (len(sums) != 1)}.")
        if left:
            say.append(f"You stopped me before I did this: {left[-1].text}. Should I do it now?")
        return " ".join(say) or "Nothing at the moment."


import moments  # noqa: E402 (it needs the book above)
