"""Adds songs to Spotify's queue, and plays or queues the songs the user plays most.

Works in Spotify's own window like "play" in music.py: ARCON opens a page, compares the names on it in code,
and chooses "Add to queue" in a song's menu. Spotify's developer service is not used, because its rules
forbid voice control (see PHASES.md). What the user plays most comes from the lists Spotify makes for them.
"""

import asyncio
import datetime
import re

from loguru import logger

import apps
import jam
import music
from runner import How, Result
from skills import Skill, Turns, bare, on_com, shape
from spotify_window import FOR_YOU, add_list, add_song, open_page, play_list, show_queue
from verdict import content

LATELY, EVER = "On Repeat", "Your All-Time Top Songs"
ABOUT = {LATELY: "the songs you play most lately", EVER: "your most played songs of all time"}


async def quietly(job, *args):
    """Do something in Spotify's window, then give the user back the window they had."""
    front, window = apps.user32.GetForegroundWindow(), next((x for x in apps.windows() if x.exe == "spotify"), None)
    hidden = bool(window and apps.user32.IsIconic(window.handle))
    try:
        return await on_com(job, *args)
    finally:
        window = next((x for x in apps.windows() if x.exe == "spotify"), None)
        if hidden and window:
            apps.user32.ShowWindow(window.handle, 6)
        if front and (not window or front != window.handle):
            await asyncio.to_thread(apps.focus, front)


# -- what is meant ---------------------------------------------------------------------------------


def several(title: str, artist: str) -> list[tuple[str, str]]:
    """ "Yellow", "Coldplay and Hello by Adele" are two songs; "The Boxer", "Simon and Garfunkel" is one."""
    parts: list[str] = []
    for part in re.split(r",? and |, ", f"{title} by {artist}" if artist else title):
        if parts and (" by " not in part or " by " not in parts[-1]):
            parts[-1] += f" and {part}"  # belongs to the name before it
        else:
            parts.append(part)
    return [(t.strip(), a.strip()) for t, _, a in (p.partition(" by ") for p in parts)]


def joined(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{'; '.join(names[:-1])}; and {names[-1]}"


def which(text: str) -> str:
    """The list that is meant: a year's, the one of all time, or the one of lately."""
    if re.search(r"\b(all[- ]time|ever|always|of my life)\b", text, re.I):
        return EVER
    year = datetime.date.today().year
    if said := re.search(r"\b(20\d\d)\b", text):
        return f"Your Top Songs {said[1]}"
    if re.search(r"\blast year\b", text, re.I):
        return f"Your Top Songs {year - 1}"
    return f"Your Top Songs {year}" if re.search(r"\bthis year\b", text, re.I) else LATELY


# -- requests --------------------------------------------------------------------------------------

# Speech recognition writes "cue", "Q" or "Qube" for "queue"; "cue" is also a project of the user, but no song goes there.
Q = r"(?:(?:the|my|our|a|this|spotify(?:'s)?|music|play) )*(?:queue|queues|cue|q|qube|que|kew|cube|kyu)(?: list)?"
SPOT = r"(?: (?:on|in|of|from) spotify)?"
ADD = re.compile(rf"(?:add|put|place|throw)(?: the (?:song|track))? (?P<title>.+?)(?: by (?P<artist>.+?))? (?:to|in|into|on|onto) {Q}{SPOT}", re.I)
QUEUE = re.compile(rf"(?:queue(?: up)?|cue up)(?: the (?:song|track))? (?P<title>.+?)(?: by (?P<artist>.+?))?(?: (?:next|after this(?: one| song)?))?{SPOT}", re.I)
NEXT_UP = re.compile(rf"play(?: the (?:song|track))? (?P<title>.+?)(?: by (?P<artist>.+?))? (?:next|after this(?: one| song)?){SPOT}", re.I)
SHOW = re.compile(
    rf"(?:what(?:'s| is| songs are| are)|show(?: me)?|read(?: me)?|tell me(?: what's)?|list)(?: next)?(?: (?:in|on))? {Q}{SPOT}"
    r"|what(?:'s| is| are| songs? (?:is|are|comes?)| comes?)(?: (?:coming|playing))?(?: up)? next(?: on spotify)?|(?:what(?:'s| is) )?the next song(?: on spotify)?(?: called)?|which song(?:'s| is| comes| plays) next|what(?:'s| is) coming up(?: on spotify)?|(?:what|which song)(?:'s| is| comes| plays| will play)(?: up)?(?: next)? after (?:this|that|it)(?: song| one| track)?",
    re.I,
)
TWO = re.compile(r"(?P<first>.+?),? and then (?:also )?(?P<second>.+)", re.I)
SOME_SONG = re.compile(r"(?:that|the|this|a|some)(?: \w+)? (?:song|track|one|music) (?:that )?(?:i|we)(?:'ve| have)? \w+(?: so much| a lot| lately| yesterday)?", re.I)
MOST = re.compile(r"(?:all )?(?:of )?(?:my |the )?most[- ](?:played|listened(?:[- ]to)?|heard)(?: (?:songs?|tracks?|music))?", re.I)
VAGUE = re.compile(r"(?:it|this|that|them|these|those|some|more|something|a|an|the|one|(?:this|that|a|the|some|another|more) (?:songs?|tracks?|one|music)|songs?|music)", re.I)
TOP = re.compile(
    r"\b(?:(?P<most>most[- ]+(?:played|listen(?:ed|ing)?|heard|streamed)(?:[- ]to)?)|(?P<top>top|favou?rite)) (?:\w+ )?(?P<what>songs?|tracks?|music|artists?|singers?|bands?|musicians?)\b"
    r"|\b(?:songs?|tracks?|music|(?P<who>artists?|singers?|bands?|who)) (?:do|did|have|that|which)? ?i(?:'ve)? (?:listen(?:ed)?(?: to)?|play(?:ed)?|hear(?:d)?|stream(?:ed)?) (?:to )?(?:the )?most\b",
    re.I,
)
WORLD = re.compile(r"\b(world|worldwide|global(ly)?|in history|youtube|radio|charts?|billboard|in india|people|by (?!me\b)\w+|movies?|(his|her|their|your) (most|top))\b", re.I)
REFERS = re.compile(r"\b(remind|reminder|don't|do not)\b", re.I)


def flat(text: str) -> str:
    """ "No, I would like to add. Most. Listen songs to the cue." is one sentence with pauses."""
    return " ".join(re.sub(r"[.,;!?\u2026]+(?=\s|$)", " ", text).split())


# The lists by their names. "Play it on repeat" is something else.
NAMED = re.compile(r"(?:(?:my|the|spotify(?:'s)?) )*(?:(?P<lately>on[- ]repeat)|(?:your |my )?all[- ]time top songs)(?: (?:play)?list)?", re.I)
PLAY_NAMED = re.compile(rf"(?:play|put on|start)(?= (?:.*\b(?:my|the|(?:play)?list|songs)\b)) (?P<name>{NAMED.pattern.replace('?P<lately>', '?:')}){SPOT}", re.I)


class Spotify(Skill):
    WORDS = re.compile(
        r"\b(queue|qube)\b|\b(cue|q)\b.*\b(songs?|tracks?|music|spotify|playlist)\b|\b(songs?|tracks?|music|spotify|playlist)\b.*\b(cue|q)\b"
        r"|\b(most|top)\b.*\b(songs?|tracks?|artists?|listen\w*)\b.*\b(i|my|me|add|spotify)\b|\b(i|my|me|add|spotify)\b.*\b(most|top)\b.*\b(songs?|tracks?|artists?|listen\w*)\b",
        re.I | re.S,
    )
    ASKS = """\
The user talks to a voice assistant that can use their Spotify: its queue, and the songs and artists they played most. Read what they want right now. Speech recognition may write "cue" or "Q" for "queue".

Reply as JSON: {"do": ..., "title": ..., "artist": ..., "rest": ...}
- do: "queue" to put one song in the queue; "queue_top" to put their most played songs in the queue; "play_top" to play their most played songs now; "top_songs" or "top_artists" if they only ask what they listen to most; "show" if they ask what is in the queue or comes next; "none" for everything else: playing something now, code or tests in a project called cue, a queue of people or in programming, charts of the whole world.
- title: for "queue" the song, else "". artist: its singer or band if they say so, else "".
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"After this one I'd like to hear Yellow by Coldplay, put it in the queue." -> {"do": "queue", "title": "Yellow", "artist": "Coldplay", "rest": ""}
"Could you fill up my queue with the songs I listen to most and lower the volume?" -> {"do": "queue_top", "title": "", "artist": "", "rest": "lower the volume"}
"Which singer have I been listening to most this year?" -> {"do": "top_artists", "title": "", "artist": "", "rest": ""}
"Run the tests in the queue." -> {"do": "none", "title": "", "artist": "", "rest": ""}
"What is a queue in programming?" -> {"do": "none", "title": "", "artist": "", "rest": ""}
"Make a playlist from the songs I listen to most." -> {"do": "none", "title": "", "artist": "", "rest": ""}
"The queue at the bank was long." -> {"do": "none", "title": "", "artist": "", "rest": ""}
"""
    SHAPE = shape(do=("queue", "queue_top", "play_top", "top_songs", "top_artists", "show", "none"), title=str, artist=str, rest=str)

    def plain(self, text: str) -> dict | None:
        said = bare(text)
        line = flat(said)
        if (top := TOP.search(line)) and (want := self._top(line, top)):
            return want
        if want := self._asks_most(said):
            return want
        if SHOW.fullmatch(said):
            return {"do": "show"}
        if match := PLAY_NAMED.fullmatch(said):
            return {"do": "play_top", "list": LATELY if NAMED.fullmatch(match["name"])["lately"] else EVER}
        said = re.sub(r"^(.+?), (?:the|that) (?:one by (.+?)|(.+?) (?:one|song|version)),?(?= (?:to|in|on) )", lambda m: f"{m[1]} by {m[2] or m[3]}", said, flags=re.I)  # "Blinding Lights, the Weeknd one, to the queue"
        for pattern in (ADD, QUEUE, NEXT_UP):
            match = pattern.fullmatch(re.sub(r",? but (?:not|don't|do not) (?:start |play |playing )*(?:it|them|that)?(?: yet| now)?$", "", said, flags=re.I))
            if match and SOME_SONG.fullmatch(match["title"]) and not match["artist"]:
                return {"do": "which"}
            if match and MOST.fullmatch(match["title"]):
                return {"do": "queue_top", "list": which(said)}
            if match and not VAGUE.fullmatch(match["title"]) and not re.search(r"\b(tests?|project|file|task|bug|playlist|album|and (then )?(tell|open|play|set|turn))\b", said, re.I):
                want = {"do": "queue", "title": match["title"], "artist": match["artist"] or ""}
                key = "artist" if want["artist"] else "title"
                if two := TWO.fullmatch(want[key]):  # "Hello by Adele and then Someone Like You"
                    want |= {key: two["first"], "rest": f"Add {two['second']} to the queue"}
                if not want["artist"] and (named := NAMED.fullmatch(want["title"])):
                    return {"do": "queue_top", "list": LATELY if named["lately"] else EVER}
                return want
        return None

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        if self.question and self.question["do"] == "named":  # "Which song?"
            name = bare(turns[-1][1]).strip(" .?!")
            if (kind := content(turns[-1][1])) == "again":
                return "Which song?", "", ""
            self.question = None
            if kind == "no":
                return "Okay, I won't.", "", ""
            if called := re.fullmatch(r"(?:it's |that's |i mean )?(?:the )?(?:one|song|track)(?: by (?P<by>.+?))? called (?P<name>.+)", name, re.I):
                name = called["name"] + (f" by {called['by']}" if called["by"] else "")
            if not kind and len(name.split()) < 12:
                turns = [*turns[:-1], ("user", f"Add {name} to the queue")]
        return await super().handle(turns, sure)

    def _asks_most(self, said: str) -> dict | None:
        """ "What did I listen to the most this year?" """
        asked = re.fullmatch(r"(?:what|which)(?: (?:songs?|music|artists?|singers?))? (?:did|do|have) i (?:listen(?:ed)?(?: to)?|play(?:ed)?|hear(?:d)?)(?: to)? (?:the )?most(?: on spotify)?(?P<when> .*)?", said, re.I)
        return asked and {"do": "top_artists" if re.search(r"\b(artist|singer)", said, re.I) else "top_songs", "list": which(said)}

    def _top(self, line: str, top: re.Match) -> dict | None:
        mine = bool(re.search(r"\b(my|i|i've|me)\b", line, re.I))
        if WORLD.search(line) and not re.search(r"\bmy\b", line, re.I) or REFERS.search(line):
            return None
        artists = bool(re.match(r"artist|singer|band|musician|who", top["what"] or top["who"] or "", re.I))
        want = {"list": which(line), "open_end": True}
        adds = re.search(rf"\b(?:add|queue|cue up|put)\b|\bto {Q}$", line, re.I) and not re.search(r"\bplaylist\b", line, re.I)
        known = mine or bool(top["most"])  # "play the top songs" can be the charts
        if adds and known and not artists:
            return want | {"do": "queue_top"}
        if re.search(r"\b(?:play|shuffle|put on|listen to|hear|start)\b(?! (?:the )?most\b)", line, re.I) and known and not artists and not re.match(r"(what|which|who)\b", line, re.I):
            return want | {"do": "play_top"}
        asks = re.match(r"(what|which|who|show|tell|list|name|read|give)\b", line, re.I)
        if line.lower() == top[0].lower() and top["most"] and not artists:  # only "Most played song."
            return want | {"do": "play_top"}
        return want | {"do": "top_artists" if artists else "top_songs"} if asks and mine else None

    def check(self, want: dict, heard: str) -> dict:
        if re.search(r"\b(create|make|build|save|new)\b.{0,30}\bplaylist\b", heard, re.I):
            want["do"] = "none"  # only the queue can be filled
        if want["do"] == "queue" and (named := NAMED.fullmatch(want.get("title", "").strip())) and not want.get("artist"):
            want |= {"do": "queue_top", "list": LATELY if named["lately"] else EVER}
        if want["do"] == "queue" and (not want.get("title", "").strip() or VAGUE.fullmatch(want["title"].strip())):
            want["do"] = "none"
        if want["do"] == "queue_top" and re.search(r"\b(?:only|just|first|top|but) (?:the )?(?:first )?(?:\d+|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|a few|half)\b", heard, re.I):
            want["part"] = True
        if want["do"] in ("queue_top", "play_top"):
            want.setdefault("list", which(heard))
        return want

    def same(self, want: dict):
        return want["do"], want.get("title"), want.get("list")

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Spotify: {want}")
        if "spotify" not in apps._apps:
            return "I can't find Spotify on this PC.", ""
        came = await self._act(want)
        return came if isinstance(came, Result) else (came, "")

    async def _act(self, want: dict) -> str:
        do = want["do"]
        if do == "which":
            self.question = {"do": "named"}
            return "Which song? Tell me its name."
        if do == "show":
            return "Here is your queue." if await on_com(show_queue) else "I can't find the queue. Is Spotify open?"
        if do == "top_artists":
            return "I can't see your top artists, only Spotify's lists with your most played songs."
        if do == "top_songs":
            await asyncio.to_thread(open_page, FOR_YOU)
            return f"I'm showing you Spotify's page with your lists. {LATELY} has the songs you play most lately."
        if do == "queue":
            return await self._queue(want["title"], want.get("artist", ""))
        if want.get("part"):
            self.question = {k: v for k, v in want.items() if k != "part"}
            return "I can only add the whole list, not a part of it. Should I?"
        name = want["list"]
        about = ABOUT.get(name, f"your most played songs of {name[-4:]}")
        done = await (self._play(name) if do == "play_top" else quietly(add_list, name))
        if done == "missing":
            if name == LATELY:
                return f"I can't find your list {LATELY} on Spotify."
            self.question = want | {"list": LATELY}
            return f"I can't find a list with {about}. Should I take {LATELY}, {ABOUT[LATELY]}?"
        if done == "unsure":
            return Result("I'm not sure it worked, Spotify didn't take it as usual.", how=How.CANNOT_TELL)
        if do == "play_top":
            return f"Playing {name}, {about}."
        return f"Added {name} to the queue, {about}.{await self._quiet()}"

    async def _queue(self, title: str, artist: str) -> str:
        songs = several(title, artist)
        if len(songs) == 1 and " and " in artist:  # "Adele and Not Like Us" are a singer and another song
            singer, _, other = artist.partition(" and ")
            first = await quietly(add_song, title, singer)
            if set(apps.words(other).split()) & set(apps.words(first[1]).split()):
                songs, results = [(title, artist)], [first]  # "Simon and Garfunkel" are one
            else:
                songs, results = [(title, singer), (other, "")], [first, await quietly(add_song, other, "")]
        else:
            two = len(songs) == 1 and " and " in title and not artist  # may be one song or two
            results = [await quietly(add_song, *song, 0.9 if two else 0.5) for song in songs]
        if len(songs) == 1 and results[0][0] == "missing" and not artist and " and " in title:  # "Yellow and Hello"
            songs = [(t, "") for t in re.split(r",? and |, ", title)]
            results = [await quietly(add_song, *song) for song in songs]
        added = [name for done, name in results if done == "added"]
        said = f"Added {joined(added)}, to the queue." if added else ""
        if added and (host := await on_com(jam.whose)):
            there = {name: await on_com(jam.arrived, name.split(", by ")[0]) for name in added}
            lost = [name for name in added if there[name] == "no"]
            if lost:
                added = [name for name in added if name not in lost]
                said = f"Added {joined(added)}, to the queue. " if added else ""
                said += f"Spotify took {joined(lost)}, but I can't see {'it' if len(lost) == 1 else 'them'} in {host}'s Jam. It may have lost its connection."
            elif "behind" in there.values():
                said += f" The queue of {host}'s Jam is long, so {'it comes' if len(added) == 1 else 'they come'} after at least {jam.ROWS} other songs."
        if missing := [" by ".join(filter(None, song)) for song, (done, _) in zip(songs, results) if done == "missing"]:
            said += f" I can't find {' or '.join(missing)} on Spotify."
        if unsure := [name for done, name in results if done == "unsure"]:
            said += f" I'm not sure about {joined(unsure)}, Spotify didn't take it as usual."
        return said.strip() + (await self._quiet() if added else "")

    async def _quiet(self) -> str:
        """What to add if no music is playing: a queue alone does not start."""
        return "" if any(music.is_spotify(p) and music.playing(p) for p in await music.players()) else " Say play when you want to hear it."

    async def _play(self, name: str) -> str:
        for other in await music.players():  # nothing may go on under the new music
            if music.playing(other) and not music.is_spotify(other):
                await other.try_pause_async()
        return await quietly(play_list, name)
