"""Spotify Jam: starts one and shows the code to join, knows whether one is on, who is in it and what comes next.

Works in Spotify's window like spotify_window.py. Every song in the queue of a Jam links to the person who added it.
In that window the order can only be changed by dragging with the real mouse, and ARCON does not do that: `in_turn`
says which order is fair, but nothing here moves a song. What anybody changes takes up to five seconds to arrive.
"""

import asyncio
import re
import time
from typing import NamedTuple

from loguru import logger

import apps
from skills import REQUEST, Skill, Turns, bare, on_com, shape
from spotify_window import (
    BUTTON,
    LINK,
    TEXT,
    open_page,
    press,
    see,
    show_queue,
    uia,
)

GRID, ROW, VALUE = 50028, 50024, 30045
ROWS = 80  # Spotify shows no more of a queue


# -- Spotify's window ------------------------------------------------------------------------------


class Song(NamedTuple):
    title: str
    who: str  # the Spotify id of the person who added it


def _buttons() -> dict[str, object]:
    return {name: element for _, name, element in see(BUTTON)}


def _wait_for(name: str, seconds: float) -> object | None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := _buttons().get(name):
            return found
        time.sleep(0.15)
    return None


def on() -> bool:
    """Whether a Jam is running. Spotify then has a green bar with its name."""
    return bool(whose())


def whose() -> str:
    """The name of the host of the Jam that is on, or ""."""
    return next((m[1] for name in _buttons() if (m := re.fullmatch(r"(.+?)['\u2019]s? Jam", name))), "")


def panel(wait: float = 3) -> dict[str, object]:
    """Open the Jam's own part of the window: its buttons by name, or {} if there is no Jam."""
    now = _buttons()
    if back := now.get("Back to queue"):
        press(back)
    elif "In this Jam" not in now:
        if not on() or not show_queue(front=False):
            return {}
    return _buttons() if _wait_for("In this Jam", wait) else {}


def start() -> str:
    """ "started", "on" if there was one already, or "failed"."""
    if on():
        return "on"
    if not any(x.exe == "spotify" for x in apps.windows()):
        open_page("spotify:")
        if not _wait_for("Connect to a device", 20):
            return "failed"
        time.sleep(1.5)
    devices = _buttons().get("Connect to a device")
    if not devices:
        return "failed"
    if "Listen with friends anywhere" not in _buttons():
        _toggle(devices)
    listen = _wait_for("Listen with friends anywhere", 4)
    if not listen:
        return "failed"
    press(listen)
    end = time.monotonic() + 8
    while time.monotonic() < end:
        time.sleep(0.2)
        if on():
            return "started"
    return "failed"


def _toggle(button):
    _, core = uia()
    if switch := button.GetCurrentPattern(10015):
        switch.QueryInterface(core.IUIAutomationTogglePattern).Toggle()
    else:
        press(button)


def show_code(just_started: bool = False) -> bool:
    """Bring Spotify to the front with the QR code that lets others join."""
    # Spotify opens the invitation by itself when a Jam starts, a moment later.
    if not (just_started and _wait_for("Copy link", 5)):
        now = panel(5)
        if not now:
            return False
        if "Copy link" not in now:
            press(now["Invite"])
    shown = _wait_for("Copy link", 3) is not None
    window = next((x for x in apps.windows() if x.exe == "spotify"), None)
    if window:
        apps.focus(window.handle)
    return shown


def hosting() -> bool:
    return "End" in panel()


def people() -> list[str]:
    """The names of everybody in the Jam, the host first."""
    now = panel()
    if not now:
        return []
    press(now["In this Jam"])
    if not (back := _wait_for("Back to queue", 3)):
        return []
    time.sleep(0.4)
    names = everybody([(kind, name) for kind, name, _ in see(BUTTON, TEXT)])
    press(back)
    return names


def everybody(page: list[tuple[int, str]]) -> list[str]:
    """The names in the list "In this Jam"."""
    first = max((i for i, p in enumerate(page) if p == (TEXT, "In this Jam")), default=len(page))
    last = next((i for i, (_, n) in enumerate(page) if i > first and n.startswith("People in the Jam can")), len(page))
    found = []
    for kind, name in page[first:last]:
        if kind == BUTTON and name and not re.match(r"(remove|more options|back to|invite|close|end|leave|add|follow|unfollow|copy)\b", name, re.I):
            name = re.sub(r"\s+(Host|You|Guest)$", "", name)
            if name not in found:
                found.append(name)
    return found


def end() -> str:
    """ "ended", "left" if it was somebody else's, "off" if there was none, or "failed"."""
    now = panel()
    if not now:
        return "off"
    mine = "End" in now
    button = now.get("End") or now.get("Leave")
    if not button:
        return "failed"
    press(button)
    if sure := _wait_for("End Jam" if mine else "Leave Jam", 1.5):
        press(sure)
    stop = time.monotonic() + 5
    while time.monotonic() < stop:
        time.sleep(0.2)
        if not on():
            return "ended" if mine else "left"
    return "failed"


# -- the queue -------------------------------------------------------------------------------------


def queue(part: str = "Next in queue") -> list[Song]:
    """The songs people added, in order; or the song "Now playing"."""
    ask, _ = uia()
    window = next((x for x in apps.windows() if x.exe == "spotify"), None)
    if not window:
        return []
    is_ = ask.CreatePropertyCondition
    wanted = ask.CreateCacheRequest()
    for detail in (30005, 30003, VALUE):
        wanted.AddProperty(detail)
    try:
        grid = ask.ElementFromHandle(window.handle).FindFirst(4, ask.CreateAndCondition(is_(30003, GRID), is_(30005, part)))
        if not grid:
            return []
        found = grid.FindAllBuildCache(4, ask.CreateOrCondition(is_(30003, ROW), is_(30003, LINK)), wanted)
        songs: list[Song] = []
        for i in range(found.Length):
            item = found.GetElement(i)
            if item.CachedControlType == ROW:
                songs.append(Song(item.CachedName or "", ""))
            elif songs and (who := re.search(r"/user/([^/?]+)", str(item.GetCachedPropertyValue(VALUE) or ""))):
                songs[-1] = songs[-1]._replace(who=who[1])
        return songs
    except Exception as e:  # the list changed while it was read
        logger.debug(f"Jam: could not read the queue: {e!r}")
        return []


def upcoming() -> list[Song]:
    """What comes next, also for a guest: there Spotify has one list "Next up", without who added what."""
    return queue() or queue("Next up")


def arrived(title: str, wait: float = 8) -> str:
    """Whether a song just added is in the Jam: "yes", "no", "behind" if the queue is longer than Spotify shows, or
    "unknown". When the Jam hangs, Spotify takes a song and it never gets there."""
    end = time.monotonic() + wait
    while True:
        songs = queue()
        if any(s.title.lower().startswith(title.lower()) for s in songs + queue("Now playing")):
            return "yes"
        if len(songs) >= ROWS:
            return "behind"
        if time.monotonic() > end:
            return "no" if songs or queue("Next up") else "unknown"
        time.sleep(0.4)


def in_turn(who: list[str], last: str, people: list[str]) -> list[int]:
    """The order in which everybody gets their turn: places in the queue. `last` is whose song is on now, `people`
    the order of the people. Everybody's own songs stay in their order."""
    waiting: dict[str, list[int]] = {}
    for place, person in enumerate(who):
        waiting.setdefault(person, []).append(place)
    circle = [p for p in people if p in waiting or p == last] + [p for p in waiting if p not in people]
    turn = circle.index(last) + 1 if last in circle else 0
    order: list[int] = []
    while len(order) < len(who):
        person = circle[turn % len(circle)]
        if waiting.get(person):
            order.append(waiting[person].pop(0))
        turn += 1
    return order


class Keeper:
    """Knows whether a Jam is on, whose it is, and which order would be fair."""

    def __init__(self):
        self.people: list[str] = []  # in the order in which they first added something
        self.on = False
        self.host = ""
        self._gone = 0

    def plan(self, songs: list[Song], now: list[Song]) -> list[int]:
        last = now[0].who if now else ""
        for person in [last, *(s.who for s in songs)]:
            if person and person not in self.people:
                self.people.append(person)
        return in_turn([s.who for s in songs], last, self.people)

    def look(self) -> bool:
        """One look at Spotify. Whether a Jam is running."""
        was, self.on = self.on, on()
        if not self.on:
            self._gone += 1
            if was and self._gone < 2:
                self.on = True  # look again first, the window may only be drawn anew
                return True
            if was:
                logger.info("Jam: it is over")
            self.people = []
            return False
        self._gone = 0
        if (host := whose()) != self.host or not was:
            if host != self.host:
                self.people = []  # another Jam, other people
            self.host = host
            logger.info(f"Jam: it is on, {'as host' if 'End' in _buttons() else 'as guest or the panel is closed'}")
        return True


keeper = Keeper()


async def watch_jam():
    """Runs as long as ARCON does."""
    while True:
        running = False
        try:
            if any(x.exe == "spotify" for x in await asyncio.to_thread(apps.windows)):
                running = await on_com(keeper.look)
        except Exception as e:
            logger.warning(f"Jam: {e!r}")
        await asyncio.sleep(4 if running else 15)


# -- requests --------------------------------------------------------------------------------------

J = r"(?:(?:a|the|my|our|this|that|new|another|spotify(?:'s)?|group) )*(?:jam|jams|gem|jam session)(?: session)?(?: (?:on|in|with) spotify)?"
IT = r"(?:(?:the|my|our|this|that|spotify(?:'s)?) )*(?:jam|gem|queue|cue|group session|session)(?: session)?"
START = re.compile(rf"(?:ask|tell|get|make|have) spotify (?:to )?(?:start|turn on|open|begin|create|enable|launch|switch on|host) {J}|(?:start|turn on|begin|create|enable|launch|switch on|host|open|make|set up|put on|have) {J}(?: for (?:me|us))?|turn {J} on|(?:let['\u2019]?s|let us|we want to|i want to|can we) (?:(?:start|have|do|host|make|open) )?{J}|{J} on", re.I)
END = re.compile(rf"(?:ask |tell )?(?:spotify )?(?:to )?(?:end|stop|turn off|close|quit|leave|finish|disable|switch off|kill|cancel|exit) {J}|turn {J} off|{J} (?:off|is over)", re.I)
CODE = re.compile(rf"(?:show|open|give|bring up|display|get|pull up|put up)(?: me| us| them)?(?: up)? (?:the |a |that )?(?:{J} )?(?:qr|q r|cue ?r|queue ?r|join(?:ing)?|invite|invitation)(?: ?code| link| page)?(?: (?:for|of|to) (?:{J}|join {J}))?(?: again)?|(?:invite|add) (?:someone|somebody|people|friends|my friends|others|more people) (?:to|into) {J}|how (?:can|do) (?:they|people|others|my friends|we) join(?: {J})?", re.I)
STATE = re.compile(rf"(?:is|are) (?:there )?{IT}(?: still| already)? (?:on|off|running|active|started|open|going|over)(?: now| right now)?|is there {J}(?: (?:on|running|going))?(?: now| right now)?|are we (?:still )?in {J}|did {J} (?:start|end)", re.I)
PEOPLE = re.compile(rf"is (?:there )?(?:anyone|anybody|someone|somebody)(?: else)? in {IT}(?: (?:except|besides|but|other than) me| yet| right now| now)*|who(?:'s| has| all)? joined(?: {IT})?(?: so far| now)?|how many(?: people| persons| friends| guests| listeners| users| members| of us)?(?: are| have| is)?(?: there| joined| here)?(?: right now| now)? (?:in|on|joined) {IT}(?: right now| now)?|(?:who|who all)(?:'s| is| are| has| else is)? (?:in|on|joined|joining) {IT}(?: right now| now)?|(?:list|name|show me|tell me) (?:the |everyone |everybody |all )?(?:people |guests |who is |who's )?in {IT}", re.I)
TURNS = re.compile(r"(?:make it )?(?:one|1) song (?:each|per person|per head)(?:,? (?:in turns?|taking turns|one after the other))?|(?:(?:keep|put|make|sort|arrange|order|organi[sz]e|alternate|mix|shuffle) (?:the |our |everyone's |everybody's |all )*(?:songs|queue|cue|jam)(?: songs)? (?:in turns?|by person|person by person|one by one|one by one per person|alternat\w+|fairly|by turns|again)|alternate (?:the |our |everyone's |everybody's )*(?:songs|queue|cue|jam)(?: in (?:the )?(?:jam|queue|cue))?|(?:take|start taking) turns (?:in|with) (?:the )?(?:songs|queue|cue|jam))", re.I)
NO_TURNS = re.compile(r"(?:stop|don't|do not|quit|no more) (?:keep(?:ing)?|sort(?:ing)?|alternat(?:e|ing)|arrang(?:e|ing)|order(?:ing)?|organi[sz](?:e|ing)|chang(?:e|ing)|mov(?:e|ing)|touch(?:ing)?|reorder(?:ing)?) (?:the |our )*(?:order of the )?(?:songs|queue|cue|jam)(?: (?:order|songs))?(?: in (?:turn|turns|the jam|the queue))?|leave (?:the )?(?:queue|cue|songs) (?:alone|as (?:it is|they are))", re.I)


# "Sort the queue" can only mean this: Spotify has no other order for a queue.
SORT = re.compile(r"(?:sort|re-?order|organi[sz]e|arrange|order|alternate|mix)(?: out)? (?:(?:the|our|my|this|whole|spotify(?:'s)?|jam(?:'s)?|songs in the|songs in our) )*(?:queue|cue|jam)(?: queue| cue| songs)?(?: out)?(?: (?:in|on|for|of) (?:the |our |this |my )?(?:spotify )?(?:jam|spotify))?(?: again)?", re.I)
QUEUE = re.compile(r"(?:check|read|tell me|what(?:'s| is| songs are)(?: next)?(?: up)?|which songs are)(?: next)? (?:in |on )?(?:(?:the|our|my|this|spotify(?:'s)?) )*(?:jam(?:'s)? (?:queue|cue|list)|(?:queue|cue|list) (?:of|in|for) (?:the |our |this )?(?:spotify )?jam)|what(?:'s| is) next in (?:the|our|this) (?:spotify )?jam", re.I)


class Jam(Skill):
    WORDS = re.compile(r"\b(spotify|songs?|queue|music|friends?|people|join|qr|start|turn|end|stop|host|who|invite)\b.*\bjams?\b|\bjams?\b.*\b(spotify|songs?|queue|music|friends?|people|join\w*|qr|code|on|off|host|who|invite|running)\b", re.I | re.S)
    ASKS = """\
The user talks to a voice assistant about a Spotify Jam: a session in which several people listen together and add songs to one queue. Read what they want right now.

Reply as JSON: {"do": ..., "rest": ...}
- do: "start" to start a Jam; "end" to end or leave it; "code" to see the QR code or link to join; "state" if they ask whether a Jam is on; "people" if they ask who or how many are in it; "queue" if they want to know or check which songs are in its queue or come next; "turns" to sort the queue or have everybody's songs alternate, person by person; "no_turns" to stop that and leave the order alone; "none" for everything else: traffic jams, jam to eat, a band or a song called Jam, playing or adding a song, or only talking about Jams.
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"My friends are here, can you get a Spotify jam going?" -> {"do": "start", "rest": ""}
"I want us to jam together on Spotify and turn it up a bit." -> {"do": "start", "rest": "turn it up a bit"}
"Someone wants to join our jam, where's the code?" -> {"do": "code", "rest": ""}
"In the jam, mix the songs so that each of us gets a turn." -> {"do": "turns", "rest": ""}
"I'm in a Spotify jam, check the queue." -> {"do": "queue", "rest": ""}
"We're done with the jam, thanks." -> {"do": "end", "rest": ""}
"What is a Spotify jam?" -> {"do": "none", "rest": ""}
"There was a traffic jam and I played some music." -> {"do": "none", "rest": ""}
"Play Jam by Michael Jackson." -> {"do": "none", "rest": ""}
"""
    SHAPE = shape(do=("start", "end", "code", "state", "people", "queue", "turns", "no_turns", "none"), rest=str)

    def plain(self, text: str) -> dict | None:
        said = re.sub(r"\s+(?:please|now|for me)$", "", bare(text), flags=re.I)
        said = re.sub(r"^(?:(?:and|so|then|okay|ok|now|uh|um|also)\b[\s,]*)*(?:i(?:'d| would) like (?:you )?to|i want (?:you )?to|i need you to)?\s*", "", said, flags=re.I)
        for pattern, do in ((START, "start"), (END, "end"), (CODE, "code"), (STATE, "state"), (PEOPLE, "people"), (QUEUE, "queue"), (NO_TURNS, "no_turns"), (TURNS, "turns"), (SORT, "turns")):
            if pattern.fullmatch(said):
                return {"do": do}
        return None

    def check(self, want: dict, heard: str) -> dict:
        if not REQUEST.match(want.get("rest", "")):
            want["rest"] = ""  # "everyone to add songs" is why they want it, not another request
        return want

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Jam: {want['do']}")
        if "spotify" not in apps._apps:
            return "I can't find Spotify on this PC.", ""
        return await self._act(want), ""

    def _next(self) -> list[Song]:
        panel()  # the songs can only be read while the queue is shown
        return upcoming()

    async def _act(self, want: dict) -> str:
        do = want["do"]
        if do == "start":
            done = await on_com(start)
            if done == "failed":
                return "I couldn't start a Jam. Spotify needs Premium and a connection for that."
            shown = await on_com(show_code, done == "started")
            said = "The Jam is on." if done == "started" else "A Jam is already on."
            return f"{said} {'Scan the code in Spotify to join.' if shown else 'Press Invite in Spotify to see the code.'}"
        if do == "no_turns":
            return "Okay. I'm not changing the order of the songs."
        if do == "turns":
            return "I can't sort the queue right now. I don't use your mouse for it any more, and the new way isn't ready yet."
        if do == "end":
            return {
                "ended": "The Jam is over.",
                "left": "You left the Jam.",
                "off": "There is no Jam on.",
                "failed": "I couldn't end the Jam. Please do it in Spotify.",
            }[await on_com(end)]
        if not await on_com(on):
            if do == "code":
                self.question = {"do": "start"}
                return "There is no Jam on. Should I start one?"
            return "No, there is no Jam on."
        if do == "code":
            return "Here is the code." if await on_com(show_code) else "I can't show the code. Press Invite in Spotify."
        if do == "queue":
            songs = [re.split(r" [(\[]| - ", s.title)[0] for s in await on_com(self._next)]
            if not songs:
                return "I can't see any songs in the queue of the Jam."
            more = f", and {len(songs) - 3} more" if len(songs) > 3 else ""
            return f"Next {'is' if len(songs) == 1 else 'are'} {', '.join(songs[:3])}{more}."
        names = await on_com(people)
        if not names:
            return "Yes, the Jam is on." if do == "state" else "The Jam is on, but I can't see who is in it."
        if len(names) == 1:
            return f"{'Yes, the Jam is on. ' if do == 'state' else ''}Nobody has joined yet, it's only {names[0]}."
        few = f"{', '.join(names[:-1])} and {names[-1]}" if len(names) < 7 else f"{', '.join(names[:5])} and {len(names) - 5} others"
        return f"{'Yes, the Jam is on. ' if do == 'state' else ''}{len(names)} people are in it: {few}."
