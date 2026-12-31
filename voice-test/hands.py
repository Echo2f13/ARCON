"""ARCON's hands: turns what the user says into exact steps.

A plain request ("open Spotify") is known by heart and takes no time. For everything else the cloud model reads the
message together with what was said and done before, and answers only with steps from the list below (about 0.6 s). It
cannot talk, so it cannot claim that something was done. ARCON's own code does the steps, one after the other, and says
what really happened.

The model gets what was said in the call, what ARCON did, the user's reminders and what ARCON remembers about them. Notes,
files, code, the clipboard and the screen are read later, by the abilities themselves on the user's own machines.
"""

import asyncio
import json
import os
import re
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import httpx
from loguru import logger

import announce
import calc
import hearing
import fixed
import interpret
import lookup
import trial
import outside
import phone
import reminder_words
import runner
from lookup import CLOUD, web
from sounds import closest

PATIENCE = 5.5  # seconds until the old way of reading is used; nobody waits longer than 6 for a decision
HERE_AFTER, CLOUD_UNTIL = 2.5, 4.5  # seconds after which the PC's small model is asked too, and until when the cloud's answer is better
HERE_SOON, CLOUD_SOON = 0.8, 3.0  # the same while the cloud is known to be slow
SLOW_FOR = 180  # seconds for which that is remembered
AGAIN = 1.5  # the free service sometimes stalls: after this the question is sent a second time


@dataclass
class Step:
    """One thing to do."""

    tool: str
    want: dict = field(default_factory=dict)
    wish: str = ""  # what they asked for with it, in clear words
    instead: str = ""  # what to search the web for, if there is no such file

    def __str__(self) -> str:
        return f"{self.tool}({', '.join(f'{k}={v!r}' for k, v in self.want.items())})"


# -- what was done lately --------------------------------------------------------------------------


class Journal:
    """What ARCON did lately, and how things were before, so that "go back to what it was" can be done."""

    def __init__(self):
        self._lines: deque[tuple[float, str]] = deque(maxlen=16)
        self._behind: deque[tuple[float, str]] = deque(maxlen=12)  # what tasks in the background did: never "that" or "the last thing"
        self._starts: deque[float] = deque(maxlen=6)  # when the user's last requests came
        self._kind = ""  # of the newest line, if it begins with the user's own words: "lists add"
        self._just: dict[str, int] = {}  # and before the last change alone
        self._normal: dict[str, tuple[int, float, bool]] = {}  # brightness and volume before the user began to change them, when it changed last, and whether they named a number

    def add(self, what: str, asked: str = "", kind: str = "", behind: bool = False):
        """asked: the user's words, if they are not in it. kind: the step, if it is not at the beginning."""
        if what and behind:
            self._behind.append((time.time(), f"(a task in the background) {' '.join(what.split())[:300]}"))
        elif what:
            self._kind = kind
            self._lines.append((time.time(), " ".join(what.split())[:300]))
            for name, was in re.findall(r"the (brightness|volume|phone's volume|phone's brightness) was (\d+)", what):
                first, at, named = self._normal.get(name, (0, 0, False))
                number = bool(re.search(r"\d|\b(?:ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|half|full|max\w*)\b", asked or what.partition(": ")[0], re.I)) or bool(BACK.search(asked or what.partition(": ")[0]))  # after "put it back" the next change counts anew
                # "Darker ... even darker" is one change. "Set it to 30 ... make that 50" are two, and what it was is 30.
                self._just[name] = int(was)
                self._normal[name] = (first if time.time() - at < 600 and not number and not named else int(was), time.time(), number)

    def unheard(self, heard: str) -> list[tuple[str, str]]:
        """(request, answer) of what was done while the user went on talking, if this message begins with it."""
        found = []
        for at, what in self._lines:
            if time.time() - at < 45 and (m := re.match(r"(.+?): (.+?) \(done; the user did not hear the answer\)", what)) and heard.lower().startswith(m[1].lower().rstrip(" .")):
                found.append((m[1], m[2]))
        return found

    def last_line(self) -> str:
        """What was done last and what came of it, if that was a moment ago."""
        at, what = self._lines[-1] if self._lines else (0, "")
        if self._kind:
            what = f"{self._kind}: {what.partition(': ')[2]}"
        return what if time.time() - at < 300 else ""

    def fresh(self, seconds: float = 30) -> bool:
        """Whether something was done just now."""
        return bool(self._lines) and time.time() - self._lines[-1][0] < seconds

    def last(self) -> str:
        """The step done last, if that was a moment ago: "record stop"."""
        at, what = self._lines[-1] if self._lines else (0, "")
        return (self._kind or what.partition(":")[0]) if time.time() - at < 600 else ""

    def together(self) -> list[str]:
        """What was done for the newest request: the lines of the last few seconds before the newest one."""
        end = self._lines[-1][0] if self._lines else 0
        since = max((start for start in self._starts if start <= end), default=end - 4)
        return [what for at, what in self._lines if at >= since]

    def just_now(self) -> bool:
        """Whether the newest line came of the message before this one, and they have not talked about anything else since."""
        return self.fresh(90) and sum(start > self._lines[-1][0] for start in self._starts) <= 1

    def begin(self):
        """A new message of the user."""
        self._starts.append(time.time())

    def reading(self) -> bool:
        """Whether the last thing was reading something aloud to them."""
        return bool(self._lines) and time.time() - self._lines[-1][0] < 900 and bool(re.match(r"read_aloud\b|read (?:this|that|it|the|me)\b|(?:go|carry) on\b|skip\b|continue\b", self._lines[-1][1], re.I)) and any(re.match(r"read_aloud\b|read (?:this|that|it|the|me)\b", what, re.I) for _, what in self._lines)

    def kept_last(self, seconds: float = 600) -> str:
        """The ability that last wrote something down, whatever was asked in between ("write", "notes", ...), or ""."""
        kept = [(at, what.split()[0]) for at, what in self._lines if re.match(r"(?:write|notes|lists|remind|calendar|document|plan) ", what)]
        return kept[-1][1] if kept and time.time() - kept[-1][0] < seconds else ""

    def lately(self, tool: str, seconds: float = 600) -> bool:
        """Whether this ability did something in the last minutes."""
        return any(time.time() - at < seconds and re.match(rf"{tool}\b", what) for at, what in self._lines)

    def did_lately(self, title: str) -> bool:
        """Whether this song was played or queued in the last minutes."""
        return any(time.time() - at < 240 and re.match(r"(?:music play|spotify queue|play|queue|add)\b", what, re.I) and title.lower() in what.lower() for at, what in self._lines)

    def one_program(self) -> str:
        """Whose sound the last step was about, if that was one program and a moment ago."""
        at, what = self._lines[-1] if self._lines else (0, "")
        found = re.match(r"music (?:level|louder|quieter|volume|mute|unmute): (?!The |Volume|Sound|Muted|Everything|Your )([A-Z][\w .+-]*?) (?:is|at|has|muted)\b", what)
        return found[1] if found and time.time() - at < 90 else ""

    def normal(self, name: str, heard: str = "") -> int | None:
        """How it was before the first of several changes: "even darker ... okay, back to normal".

        "No, that's too much, go back to what it was" is only about the last one.
        """
        first, at, _ = self._normal.pop(name, (0, 0, False))
        if re.search(r"\btoo (?:much|loud|quiet|dark|bright|low|high|far)\b|^\W*no\b", heard, re.I) and not re.search(r"\bnormal\b", heard, re.I):
            first = self._just.get(name, first)
        return first if time.time() - at < 1800 else None

    def turned_at(self) -> tuple[str, float]:
        """What was turned up or down last, and when: volume, brightness or "phone's volume"."""
        at, name = max(((at, name) for name, (_, at, _) in self._normal.items()), default=(0, ""))
        return name, at

    def turned(self) -> str:
        name, at = self.turned_at()
        return name if time.time() - at < 1800 else ""

    def text(self) -> str:
        lately = sorted((at, what) for at, what in [*self._lines, *self._behind] if time.time() - at < 6 * 3600)
        return "\n".join(f"{datetime.fromtimestamp(at):%H:%M:%S} {what}" for at, what in lately)


journal = Journal()

# -- the steps -------------------------------------------------------------------------------------

TEXT, NUMBER, YES = {"type": "string"}, {"type": "number"}, {"type": "boolean"}
TEXTS = {"type": "array", "items": TEXT}


WISH = TEXT | {"description": "the part of the newest message that this step is for, as they meant it, in plain English, with misheard words put right and every name and time worked out"}


def one_of(*names: str) -> dict:
    return {"type": "string", "enum": list(names)}


def tool(name: str, for_: str, needs: tuple[str, ...] = (), /, **fields) -> dict:
    fields = {"wish": WISH} | fields
    return {
        "type": "function",
        "function": {"name": name, "description": for_, "parameters": {"type": "object", "properties": fields, "required": ["wish", *(needs or [k for k in fields if k == "do"])]}},
    }


def about(kind: dict, text: str) -> dict:
    return kind | {"description": text}


TOOLS = [
    tool(
        "talk",
        "Only talk: greetings, feelings, stories, jokes, opinions, explanations, general knowledge, the time or date anywhere, "
        "questions about you or about what was said or done before. Also to answer a question that comes along with other steps.",
        about=about(TEXT, "only if other steps are called too: the part of the message that needs an answer, in the user's words"),
    ),
    tool(
        "search",
        "Look something up on the web: news, sport, prices, events, opening times, people in office, new products, places, and any fact that may have changed or that you "
        "are not sure of. One call per separate question.",
        ("query",),
        query=about(TEXT, "a full search query that makes sense on its own, with the names from the conversation; write no dates the user did not mean"),
    ),
    tool("weather", "The weather now, by the hour and for the next 7 days in a city, with sunrise, sunset, wind, UV and air quality. Also for umbrella, jacket, trek, run or picnic questions.", ("city",), city=about(TEXT, "the city; the user's own if none is meant; empty if unknown")),
    tool(
        "remind",
        "Reminders, alarms and timers, one call for each. Use the numbers of the list you are given to change or remove one. list: also for "
        "\"when do I get up\" and \"how long is left\"; \"what do I have on Monday\" is for calendar. snooze: what just went off comes once more, \"snooze it\", \"five more minutes\", \"remind me again in ten\" (minutes). pause, resume: hold a timer and let it go on.",
        ("do",),
        do=one_of("add", "change", "remove", "list", "snooze", "pause", "resume"),
        which=about({"type": "array", "items": {"type": "integer"}}, "for change, remove, pause, resume and list: the numbers of the reminders that are meant, and no others; for list those they ask about (\"when is that\", \"how long on the eggs\" is only the eggs timer), or empty for all"),
        kind=about(one_of("reminder", "timer", "alarm"), "timer: counts down a length; alarm: wakes them up"),
        what=about(TEXT, 'what for, as "to call mom" or "that the race starts"; for a timer only its name, like "pasta", or empty'),
        minutes=about(NUMBER, "from now, for timers and \"in ten minutes\"; with do=change and a timer: the new length from now"),
        later=about(NUMBER, "only for change: move it by this many minutes, negative is earlier"),
        date=about(TEXT, "YYYY-MM-DD, from the calendar you are given"),
        time=about(TEXT, 'HH:MM, 24 hours. Without "am" or "pm" take the next sensible one: 7 to 21 o\'clock unless they wake up or say night. morning 09:00, afternoon 15:00, evening 18:00, night 20:00. Empty if they named no time and it matters.'),
        repeat=about(one_of("no", "daily", "weekly", "monthly", "yearly", "every"), "no, unless they ask for it to come again; every: each so many minutes, with every_minutes"),
        days=about({"type": "array", "items": one_of("mon", "tue", "wed", "thu", "fri", "sat", "sun")}, "for weekly: on which days; weekdays are mon to fri"),
        every_minutes=NUMBER,
        until=about(TEXT, "the last moment of a repeating one, YYYY-MM-DD HH:MM"),
        skip=about(TEXTS, "dates YYYY-MM-DD on which a repeating one stays silent"),
    ),
    tool(
        "music",
        "Music, and the sound of the PC or the phone. play: also for artists, albums, playlists, or without a title for just some music. louder, quieter: also for \"it's too loud\" and \"a bit more\". level: only tell how loud it is, or one program. what: which song this is, also one that plays in the room, on TV or on the radio.",
        do=one_of("play", "pause", "resume", "next", "previous", "volume", "louder", "quieter", "mute", "unmute", "what", "earlier", "level", "restart", "jump", "shuffle", "repeat"),
        seconds=about(NUMBER, "only for jump, within the song, podcast or video: how many seconds on, negative is back: \"go back 15 seconds\" is -15"),
        to_second=about(NUMBER, "only for jump: to this second of it, \"go to minute two\" is 120"),
        mode=about(one_of("on", "off", "song", "list"), "for shuffle: on or off. For repeat: song (this one, \"put it on repeat\"), list (all of it) or off"),
        minutes=about(NUMBER, "only for earlier, \"what song was that a minute ago\": how long ago, 0 for the one before this"),
        kind=about(one_of("any", "song", "artist", "album", "playlist", "liked", "podcast", "radio"), "podcast: the newest episode of the one in title; radio: a station, or a kind of music as radio, in title"),
        title=TEXT,
        artist=TEXT,
        on=one_of("spotify", "youtube"),
        level=about({"type": "integer"}, "for volume: 0 to 100"),
        by=about({"type": "integer"}, "for louder and quieter: how much, 5 for a bit, 10 normally, 25 for a lot"),
        music_only=about(YES, "only the music player, not the whole PC"),
        device=about(one_of("phone", "pc"), "only if they name the device, \"on my phone\", \"the laptop\""),
        app=about(TEXT, "for volume, louder, quieter, mute and unmute: only the sound of this program, \"mute Chrome\", \"turn the game down\""),
        others=about(YES, "all programs except that app: \"mute everything but Spotify\""),
    ),
    tool(
        "spotify",
        "Spotify's queue and the user's own favourites. One call for each song. You know songs and artists yourself: never search for one first. play_top, queue_top: the songs they play most.",
        do=one_of("queue", "show_queue", "queue_top", "play_top"),
        title=TEXT,
        artist=TEXT,
        list=one_of("lately", "ever"),
    ),
    tool("jam", "A Spotify Jam, where friends listen together.", do=one_of("start", "end", "code", "state", "people", "queue")),
    tool(
        "apps",
        "Apps, programs, games and websites, on the PC or the phone. open also switches to one that is open already. end: close it completely, also in the background. close_all: every window but the ones named. "
        "windows: which are open, or which one is in front.",
        do=one_of("open", "close", "end", "close_all", "windows"),
        names=about(TEXTS, "their right names, like Notepad, WhatsApp or github.com; for close_all the ones to keep"),
    ),
    tool(
        "browse",
        "Open a website's own search in the browser, only when they want to see results there: \"search YouTube for lofi\". Also again with better words when they correct it: \"no, the live one\". Directions: google maps with \"A to B\".",
        ("site", "words"),
        first=about(YES, "they want the first result or video itself opened, not the list"),
        site=one_of("google", "google images", "google maps", "youtube", "amazon", "flipkart", "wikipedia", "github", "stack overflow", "reddit", "linkedin", "netflix", "gmail", "bing", "npm", "pypi"),
        words=TEXT,
    ),
    tool(
        "pc",
        "The PC or the phone itself. report: a health check. slow: why it is slow, hot or loud. address: its network address. cancel: stop a shutdown that is coming. "
        "shutdown, restart and sleep only if they clearly ask for that.",
        do=one_of("battery", "memory", "disk", "slow", "report", "specs", "heat", "internet", "address", "uptime", "brightness", "brighter", "dimmer", "bluetooth", "wifi", "lock", "sleep", "restart", "shutdown", "cancel"),
        level=about({"type": "integer"}, "for brightness: 0 to 100"),
        switch=about(one_of("on", "off", "ask"), "for bluetooth and wifi"),
    ),
    tool(
        "settings",
        "Settings of Windows or the phone. output_device: play the sound through other headphones, speakers or the TV; without a name it tells where it comes out; how loud it is, is music. stay_awake: do not go to sleep, for some minutes or until told. "
        "empty_bin: empty the Recycle Bin. switch: turn anything of Windows on or off, or ask whether it is on: do not disturb, night light, airplane mode, hotspot, energy saver, location, camera, notifications, touchpad, live captions, game mode, "
        "hidden files, an app starting with Windows, and so on; on the phone also location (\"get the GPS going\"), mobile data, dark mode, reading mode, auto-rotate, battery saver, NFC; only Bluetooth and Wi-Fi are for pc. power_mode: best performance, balanced or efficiency. second_screen: extend, duplicate, only this one, only the second. "
        "screen_after: after how many minutes the screen goes dark, 0 for never. page: open a page of the Settings app, only if they want to see it.",
        do=one_of("dark", "light", "output_device", "mic_off", "mic_on", "screen_off", "stay_awake", "may_sleep", "empty_bin", "switch", "power_mode", "second_screen", "screen_after", "page"),
        name=about(TEXT, "for output_device the device; for switch what to switch, like do not disturb; for power_mode and second_screen which one; for page its name"),
        switch=about(one_of("on", "off", "ask"), "for switch"),
        change=about(YES, "for page: they want something switched or changed there, not only to see it"),
        minutes=NUMBER,
    ),
    tool(
        "record",
        "Record the screen or the user's voice with OBS.",
        do=one_of("screen", "voice", "stop", "pause", "resume", "status", "last", "where"),
        voice=about(YES, "with their microphone"),
    ),
    tool(
        "lists",
        "The user's lists: shopping, to-do, or any name. add makes the list if it is new. done: they bought or did it. clear: empty or delete the whole list. "
        "undo: take the last change to lists or notes back. For several lists, one call each.",
        do=one_of("add", "done", "remove", "read", "clear", "has", "lists", "open", "undo"),
        list=about(TEXT, "its name, like shopping, to-do or Goa trip"),
        items=about(TEXTS, "each thing with its amount, in good spelling; name what they only describe (\"the thing you put on toast\" is butter)"),
        keep=about(TEXTS, "for clear: what stays on it"),
    ),
    tool(
        "notes",
        "The user's notes. write: \"note that ...\". find: a question about their own notes and vault, or about something they noted; it answers the question itself. "
        "last: read the newest one. delete_last. where: where notes and lists are kept.",
        do=one_of("write", "find", "last", "delete_last", "where", "open"),
        text=about(TEXT, "for write: the note as a full sentence with full dates; for find: the whole question"),
        answer=about(YES, "for write: note down what ARCON has just said, \"put that in my notes\"; leave text empty"),
    ),
    tool(
        "files",
        "Open a file or folder on the PC, or say where it is, and nothing more. If the answer they want is written in the file, it is document. recent: only the newest file in Downloads; what else is there, by age, kind or size, is tidy_files list. place: open Downloads, Documents, Desktop, Pictures, Music or Videos. "
        "projects: which programming projects there are.",
        do=one_of("open", "find", "recent", "screenshot", "place", "projects"),
        name=about(TEXT, "the name they use"),
        kind=one_of("", "project", "folder", "pdf", "word", "document", "spreadsheet", "slides", "image", "video", "audio"),
        how=about(one_of("", "vscode", "terminal", "explorer"), "for projects"),
        open=about(YES, "for recent: open it, not only name it"),
    ),
    tool(
        "tidy_files",
        "Change files and folders on the PC: make a folder, move, copy, rename, delete (into the Recycle Bin), zip, unzip. tidy: sort a folder's files into folders by kind. size: how big a folder is. list: which files of a kind, name or age are in a folder, changing nothing. "
        "undo: take the last change to files back. It asks before it moves or deletes, so never ask yourself.",
        do=one_of("new_folder", "move", "copy", "rename", "delete", "zip", "unzip", "tidy", "size", "list", "undo"),
        names=about(TEXTS, "the names of the files or folders they mean, without the ending. With which=all what is in their names, like invoice for \"all my invoices\"; empty only if they mean every file there"),
        keep=about(TEXTS, "what stays as it is: \"all but the song\""),
        which=about(one_of("named", "all", "newest", "selected"), "all: every file of that kind or age in the folder; selected: what they selected in File Explorer"),
        kind=about(one_of("", "folder", "pdf", "word", "document", "spreadsheet", "slides", "image", "video", "audio", "archive", "installer"), "only these"),
        older_days=about(NUMBER, "only files older than this many days"),
        to=about(TEXT, "the folder they should go to, like Documents or Documents/Invoices"),
        new_name=about(TEXT, "for rename, zip and new_folder"),
        **{"from": about(TEXT, "the folder they are in, like Downloads, if they say so")},
    ),
    tool(
        "window",
        "The window in front of them: type text into it, click on something in it (button, link, icon, box, the third result, whatever they call it), save, undo typing, tabs, zoom, scroll (page_down, page_up, top, bottom), and where windows are: left, right, "
        "maximize, minimize. desktop: show the desktop. type: exactly these words. compose: write something new for them there, like a polite reply. rewrite: change what was just typed there, like \"make it shorter\". read_back: tell what was typed or written there, \"what did you write\". dictate: type everything they say from now on. "
        "send: send what is typed, only if they say so. \"Chrome on the right\" is right with that app. Opening and closing programs and windows is for apps; close_tab only for a tab.",
        do=one_of(
            "type", "compose", "rewrite", "read_back", "dictate", "send", "click", "save", "undo", "redo", "copy", "cut", "paste", "select_all", "find", "print", "enter", "escape", "new_tab", "close_tab", "reopen_tab", "next_tab", "previous_tab",
            "back", "forward", "refresh", "zoom_in", "zoom_out", "zoom_normal", "full_screen", "page_down", "page_up", "top", "bottom", "left", "right", "top_half", "bottom_half", "center", "maximize", "minimize",
            "restore", "other_screen", "on_top", "not_on_top", "desktop", "keys",
        ),
        app=about(TEXT, "the program whose window is meant, if they name one; empty for the one in front"),
        text=about(TEXT, "for type: the words; for compose and rewrite: what to write or change, with all they said about it"),
        instead=about(YES, "for type: it replaces all the text that is in the window now, \"remove what is there and type ...\""),
        button=about(TEXT, "for click: what to click, with all they said about it: \"Continue\", \"the blue button at the bottom\", \"third link\", \"search box\". For type: the box to type into, if they name one"),
        how=about(one_of("double", "right"), "for click, only if they say double-click or right-click"),
        keys=about(TEXT, "for keys: like ctrl+shift+n"),
        times=about({"type": "integer"}, "how often"),
    ),
    tool(
        "think",
        "A question that has to be worked out, where a quick answer is often wrong: a word problem with several steps, when to leave or arrive, time zones and spans, logic and puzzles, which of two offers is better, a decision with pros and cons, a plan or strategy, \"think hard\", \"ask the council\". "
        "A bare sum is calculate. Facts and prices are search. An opinion on small things is talk.",
        ("question",),
        question=about(TEXT, "the whole question with every number, name and condition from the conversation that matters"),
        kind=about(one_of("work_out", "decide", "plan"), "work_out has one right answer; decide is a choice; plan is how to go about something"),
    ),
    tool(
        "job_applications",
        "Their job applications, which ARCON keeps track of by itself from their Companies page and their e-mails. news: did anybody answer, what is new. status: how it stands with one company, when they applied there. count: how many. list: which ones. silent: who has not answered for long. "
        "next: which tests and interviews are coming. applied: they tell that they applied somewhere. change: they tell what a company answered. check: look into the mailbox now. follow_up: draft a note to a company that is silent. openings: jobs and walk-ins on their shortlist that they could still apply to. New jobs on the web are search.",
        do=one_of("news", "status", "count", "list", "silent", "next", "applied", "change", "check", "follow_up", "openings"),
        company=TEXT,
        role=TEXT,
        place=TEXT,
        via=about(TEXT, "how they applied, like Naukri; for openings \"walk-in\", if they want those"),
        stage=about(one_of("applied", "test", "next", "interview", "offer", "rejected", "more"), "for change what happened, for count and list only those; next is shortlisted, more is that the company needs something"),
        when=about(TEXT, "for change: YYYY-MM-DD HH:MM of the interview or the last day for the test; for applied the day"),
        days=about({"type": "integer"}, "only the last so many days; for silent how long"),
        note=about(TEXT, "for change: what comes, like \"a video call with HR\"; for follow_up what they want in it"),
    ),
    tool(
        "interview_practice",
        "A practice interview by voice: you ask questions, listen, give points and say what would be better. start: practise, a mock interview, \"quiz me on RAG\", \"ask me HR questions\". revise: what they should revise or repeat today. progress: how their practice goes. Not for real interviews, those are job_applications or calendar; not to explain something.",
        do=one_of("start", "revise", "progress"),
        about=about(TEXT, "the subject, if they name one: HR, projects, generative AI, machine learning, coding, or a narrow one like \"embeddings\""),
        role=about(TEXT, "the kind of job, if they name one, like \"AI engineer\""),
        number=about({"type": "integer"}, "how many questions, if they say so"),
    ),
    tool(
        "my_words",
        "Names and words that ARCON hears wrong. learn: listen for this word from now on, also if they spell it. swap: \"when I say haki you hear hockey\". forget: a learned word. list: which words it learned. Only if they talk about hearing, writing or learning a word; other things to remember are for remember.",
        do=one_of("learn", "swap", "forget", "list"),
        word=about(TEXT, "the right word, as they say or spell it"),
        heard=about(TEXT, "for swap: what ARCON hears instead"),
    ),
    tool("self_check", "Try all parts of ARCON itself: its brain, hearing, the connection to PC, server and phone, web search, notes. \"Run a self-check\", \"are all your systems working\", \"what isn't working with you\". Not for the PC's health, that is pc, and not for the home server alone.", do=one_of("check")),
    tool("week", "How the user's last seven days were: applications, answers, practice, website visits, finished tasks. \"How was my week\", \"weekly summary\".", do=one_of("review")),
    tool(
        "home_server",
        "Their home server (Proxmox, at home) and their own website, their portfolio. status: how the server is. backups: the last good backup and whether one is due. site: whether the website is up. visits: who and how many visited the website. mine: the last visitor was the user themself, so don't count that device. A git project named server is repos.",
        do=one_of("status", "backups", "site", "visits", "mine", "not_mine"),
        days=about({"type": "integer"}, "for visits: 0 today, 1 yesterday, 7 this week, 30 this month"),
        date=about(TEXT, "for visits on one other day: YYYY-MM-DD"),
        detail=about(TEXT, "for visits: \"yes\" if they want to know more, like which pages or where from"),
    ),
    tool(
        "news_for_me",
        "What ARCON wants to tell the user by itself. news: whether there is anything new for them, what they missed, a report. off and on: whether ARCON speaks up about one kind of thing by itself. what: which things it speaks up about. News from the world is news; the PC's and phone's notifications are notifications.",
        do=one_of("news", "off", "on", "what"),
        kind=one_of("visitors", "server", "applications", "battery", "breaks", "disk", "welcome", "claude", "tasks", "weather", "week"),
    ),
    tool(
        "claude",
        "Claude, the AI app on their PC that writes programs for them (speech recognition may write Cloud). open: one of its projects or chats; only \"open Claude\" is for apps. "
        "prompt: write a prompt into it, in the project they name or the one that is open; it is read back to them and sent only after their yes. \"Tell Claude to ...\", \"ask Claude ...\", \"open the portfolio project in Claude and give it this prompt: ...\" are one prompt step. "
        "send: send what is in the box. answer: what did Claude say. status: is it still working. watch: tell them when it is done. sessions: which projects and chats there are.",
        do=one_of("open", "prompt", "send", "answer", "status", "watch", "sessions"),
        project=about(TEXT, "the project or chat, if they name one"),
        new=about(YES, "only if they want a new session or chat"),
        text=about(TEXT, "for prompt: everything Claude is to be told, complete and in their own words, as an instruction to Claude, without \"tell Claude to\""),
    ),
    tool(
        "jobs",
        "Work on the user's programming projects on the PC: run the tests, lint or build, start or stop the dev server. progress, why: how it goes, what went wrong. "
        "port: what uses one; free: stop what uses it. download: say when it is done.",
        do=one_of("test", "lint", "build", "dev", "stop", "running", "progress", "why", "port", "free", "download"),
        project=TEXT,
        show=about(YES, "show it in a terminal"),
        port={"type": "integer"},
    ),
    tool(
        "repos",
        "Look at the user's git projects and GitHub. changes: what is not committed or pushed anywhere. log: what they did. build: how the last one on GitHub went; watch: say when it is done.",
        do=one_of("changes", "updates", "status", "log", "build", "watch", "prs", "reviews", "issues", "notifications", "web"),
        project=TEXT,
        when=one_of("", "today", "yesterday", "week", "last week", "month", "last month"),
    ),
    tool("research", "A long written report with sources, only if they ask for research or a report. It takes minutes, in the background.", do=one_of("start", "status", "cancel", "open", "tell"), topic=about(TEXT, "with everything they said that matters for it")),
    tool("read_aloud", "Read the page, article or selected text in front of them aloud, word for word. on: go on after a stop. ask: a question about the text that you have been reading to them, or \"sum it up\".", do=one_of("read", "selected", "on", "skip", "again", "ask"), part=TEXT, question=about(TEXT, "for ask: the whole question")),
    tool(
        "screen",
        "Look at the window in front of them, or at what they selected or copied, and answer a question about it. change: rewrite or translate the copied text, and copy the result. "
        "copy: copy your last answer. back: the old copied text again. shot: a screenshot. watch: say when something on the screen is done. "
        "camera: look at the user or a thing in front of the PC's camera, \"what am I holding?\", \"how do I look?\". password: make a strong password and put it into the clipboard.",
        do=one_of("screen", "selected", "copied", "change", "copy", "back", "shot", "watch", "unwatch", "camera", "password"),
        length=about({"type": "integer"}, "for password, only if they say how long"),
        question=about(TEXT, "the whole question or wish, complete"),
    ),
    tool("day", "The daily briefing: weather, calendar, reminders, to-do list and news together. every_day: brief them each day at a time. stop: no more daily briefing.", do=one_of("brief", "every_day", "stop"), when=one_of("today", "tomorrow"), time=about(TEXT, "HH:MM")),
    tool(
        "calendar",
        "The user's calendar: appointments, meetings, trips, birthdays, anything that takes place at a time. add: \"I have a dentist appointment on Tuesday at 4\". \"Remind me to ...\" is for remind, not for this. "
        "list: what they have planned on some days, their reminders included. free: whether they have time. For change and cancel use the numbers of the calendar you are given. "
        "\"No stand-up this Wednesday\" is cancel with only.",
        do=one_of("add", "change", "cancel", "list", "next", "free"),
        which=about({"type": "array", "items": {"type": "integer"}}, "for change and cancel"),
        name=about(TEXT, "short, like Dentist or Lunch with Rahul"),
        date=about(TEXT, "YYYY-MM-DD; for list and free the first day"),
        last_date=about(TEXT, "YYYY-MM-DD, if it is more than one day"),
        time=about(TEXT, "HH:MM, the beginning; empty for whole days; for list and free of a part of the day: afternoon is 12:00 to 18:00, evening 18:00 to 22:00"),
        end=about(TEXT, "HH:MM, if they say until when"),
        minutes=about(NUMBER, "how long it takes, if they say so"),
        place=TEXT,
        repeat=one_of("no", "daily", "weekly", "monthly", "yearly"),
        days=about({"type": "array", "items": one_of("mon", "tue", "wed", "thu", "fri", "sat", "sun")}, "for weekly"),
        until=about(TEXT, "the last day of a repeating one, YYYY-MM-DD, only if they say when it ends"),
        only=about(TEXT, "for change and cancel of a repeating one, when only one day of it is meant: that day, YYYY-MM-DD"),
        remind=about({"type": "integer"}, "minutes before, if they say when to be reminded of it; -1 for never"),
    ),
    tool(
        "places",
        "Maps. near: the closest pharmacy, ATM, cafe or anything else around a place or the user's home. way: how far it is, how long it takes, and when to leave to be there by a time. where: where a place is. "
        "save: remember where the user's home or office is. For ratings and opening times use search.",
        do=one_of("near", "way", "where", "save"),
        what=about(TEXT, "for near: the kind of place or its name; for save: home, office or their name for it"),
        place=about(TEXT, "for near: around where, empty for their home; for way: where to; for where and save: the place or address"),
        start=about(TEXT, "for way: where they start, empty for their home"),
        how=one_of("drive", "walk", "cycle"),
        by=about(TEXT, "for way: when they have to be there, YYYY-MM-DD HH:MM"),
    ),
    tool(
        "money",
        "What money and shares are worth right now. convert: from one currency to another. coin: a cryptocurrency. share: a share, fund or stock index. Prices in shops, gold and petrol are for search. It gives no advice.",
        do=one_of("convert", "coin", "share"),
        amount=NUMBER,
        to=about(TEXT, "currency code like INR"),
        name=about(TEXT, "of the coin, company or index"),
        symbol=about(TEXT, "for share: its symbol at Yahoo Finance, like RELIANCE.NS, AAPL or ^NSEI"),
        **{"from": about(TEXT, "currency code like USD")},
    ),
    tool(
        "news",
        "Read out headlines. headlines: the news in general, or about a subject. others: the next ones. more: tell more about one of those just read. A question about one event is for search.",
        do=one_of("headlines", "others", "more"),
        topic=about(TEXT, "empty for all news"),
        which=about({"type": "integer"}, "for more: 1 to 4, the one they mean of the last four"),
        about=about(TEXT, "for more: what it is about"),
    ),
    tool(
        "earlier_talks",
        "What the user and you said in earlier calls, on other days or longer ago today: \"what did we talk about yesterday\", \"what was that restaurant you told me about last week\", \"when did I last ask about the visa\". "
        "Not for what stands in the conversation you are given, that is talk; not for what they did on the PC, their notes or facts about themselves. forget: delete what was said on a day or about something.",
        do=one_of("ask", "forget"),
        question=about(TEXT, "the whole question"),
        words=about(TEXT, "the words that will stand in it, with a few similar ones: \"restaurant, dinner, biryani\". Empty if they want to know everything you talked about"),
        first=about(TEXT, "YYYY-MM-DD, the first day, if they say when"),
        last=about(TEXT, "YYYY-MM-DD, the last day"),
    ),
    tool(
        "count",
        "Keep count of things in the user's life: water, coffee, money spent, weight, push-ups, sleep. log: \"I drank two glasses of water\", \"I spent 250 on lunch\", \"I weigh 72.5\", if they want it counted or it is counted already; one call for each thing with an amount of its own, so \"250 on lunch and 40 on the bus\" are two. "
        "correct: what was counted is wrong; amount is then how much it really is today: \"make that two\", \"no, it was 300\"; with a note it is only that one: \"no, lunch was 280\". undo: take the last entry of that name out, \"that coffee was a tea\". how_many: how much it was. list: what is counted.",
        do=one_of("log", "correct", "undo", "how_many", "list"),
        name=about(TEXT, "one short name that stays the same, like water, coffee, spending or weight"),
        amount=NUMBER,
        unit=about(TEXT, "like glass, rupees, kilos or minutes; empty if there is none"),
        note=about(TEXT, "what for, like lunch"),
        span=about(one_of("today", "yesterday", "week", "last week", "month", "last month", "year", "ever"), "for how_many"),
    ),
    tool(
        "message",
        "Write a WhatsApp message to somebody and open it, ready to be sent; the user presses send. You cannot send it, and \"call mom\" is phone. save_number: remember somebody's phone number.",
        do=one_of("draft", "change", "save_number"),
        how=about(TEXT, "for change, when the last draft should be different: \"shorter\", \"add that I'm sorry\", \"no, to Ravi\""),
        to=about(TEXT, "the person"),
        text=about(TEXT, "the message itself, as the user would write it to that person: \"tell Priya I'm running late\" is \"Hey, I'm running late\". Without a name begin with \"Hello\", never with \"Dear,\"; empty for \"send it\""),
        language=about(TEXT, "if it should be in another language than English: \"text mom happy birthday in Telugu\" is one step here"),
        number=TEXT,
    ),
    tool(
        "phone",
        "What only the user's phone can do. call: \"call mom\", \"dial 112\": it puts the number into the phone app, and the user presses call. torch: the flashlight. silent, vibrate, sound_on: how it rings. dnd: do not disturb. "
        "find: let it ring because they can't find it. home: its home screen. back: its back button. recents: the apps that were open. notices: pull down its notifications. switches: which things are switched on there. shazam: let the Shazam app listen, only if they say Shazam and mean a song that plays (\"Shazam this\"); \"open Shazam\" is apps. camera, selfie, video: open the camera to take one. The sound of music is music, its apps are apps, its battery and brightness pc.",
        do=one_of("call", "torch_on", "torch_off", "silent", "vibrate", "sound_on", "dnd_on", "dnd_off", "find", "stop_ringing", "home", "back", "recents", "notices", "switches", "shazam", "camera", "selfie", "video"),
        name=about(TEXT, "for call: the person as the user says it, or the number"),
    ),
    tool(
        "translate",
        "Say something in another language, spoken with a voice of that language: \"how do I say good morning in Japanese\", \"tell my grandma in Telugu that I'm coming on Sunday\". again: say the last one again, or slowly. "
        "For the copied or selected text use screen.",
        do=one_of("say", "again"),
        text=about(TEXT, "what is to be said, in English, as they would say it to that person"),
        to=about(TEXT, "the language"),
        slowly=YES,
    ),
    tool(
        "handy",
        "Exact or random small things. coin, dice, number (a random one from low to high), choose (one of their options at random, only if they say random, surprise me or toss; \"which one should I take\" wants your opinion, that is talk). stopwatch_start (also to go on), stopwatch_read, stopwatch_lap, stopwatch_stop, stopwatch_reset. "
        "days: how many days until or since a date, or which weekday a date is; for feast days whose date changes every year search first.",
        do=one_of("coin", "dice", "number", "choose", "days", "stopwatch_start", "stopwatch_read", "stopwatch_lap", "stopwatch_stop", "stopwatch_reset"),
        count=about(NUMBER, "how many coins or dice"),
        low=NUMBER,
        high=about(NUMBER, "the biggest number, or the sides of the dice"),
        options=TEXTS,
        date=about(TEXT, "YYYY-MM-DD"),
        to_date=about(TEXT, "YYYY-MM-DD, only for the days between two dates"),
        what=about(TEXT, "what is on that date, like Christmas"),
    ),
    tool(
        "document",
        "Answers from inside a file on the PC: a contract, agreement, invoice, bill, report, sheet, slides, scan, picture, a paper, letter or notice they call by a name (\"what's in the locked paper\"), or a recording: \"what was said in my last recording\". It finds the file by itself. write_out: all of its words as a page in the notes, like a transcript. summary: \"what does the rental agreement say\", \"summarise this PDF\". ask: a question about it, also a further one about the file of the last answer (\"and can I have a dog?\"): \"until when does it run\", \"how much did I spend on food in the budget sheet\". Opening and finding files is files; the user's notes are notes; a window that is no file is screen.",
        do=one_of("summary", "ask", "write_out"),
        question=about(TEXT, "the whole question"),
        name=about(TEXT, "always, if this message has words for the file: \"rental agreement\", \"budget sheet\", \"April invoice\", \"last recording\". Empty only for a further question about the same file or for \"this\""),
        other=about(TEXT, "a second file, to compare them"),
        kind=one_of("", "pdf", "word", "document", "spreadsheet", "slides", "image"),
        this=about(YES, "they mean the file that is selected or open in front of them"),
    ),
    tool(
        "video",
        "What is said in a YouTube video, from its subtitles. summary: \"summarise this video\", \"what is it about\". ask: a question about it, \"what does he say about batteries\", \"where do they show the price\". Playing and pausing videos is music; finding one is browse.",
        do=one_of("summary", "ask"),
        question=TEXT,
        name=about(TEXT, "the video's name, only if they name one; empty for the one they are watching"),
    ),
    tool(
        "notifications",
        "The notifications on the PC or the phone: messages people sent (WhatsApp, Slack, mail and so on) and what programs reported. read: what is in them, \"do I have any messages\", \"what did Priya write\". who: only if they ask how many there are. clear: remove them. \"Tell me when Priya writes\" is later. announce: from now on say who writes in this app, during a talk or with earphones; silence: no longer; announced: which apps. GitHub's are in repos.",
        do=one_of("read", "who", "clear", "announce", "silence", "announced"),
        name=about(TEXT, "only from this person or program"),
        minutes=about(NUMBER, "only from the last minutes"),
    ),
    tool(
        "write",
        "Write a text of their own that is kept: a letter, a thank-you note to somebody, application, essay, story, poem, speech, plan, post, or a document as Word file or PDF. new: a new one. change: \"make it shorter\", \"more formal\", \"add a paragraph about ...\", for the text written last. earlier: the version before was better. "
        "continue: a story or text goes on, \"and then what happened\". explain: a question about what you wrote, like what the script does. read: read it aloud, \"what did you write\". copy: into the clipboard. save: the same text also as a file. open: show it. \"Write a poem into my notes\" is write, with format note. For words that go into the window in front of them use window; to note down something they say use notes; a joke or a short story told in the talk is talk.",
        do=one_of("new", "change", "continue", "explain", "earlier", "read", "copy", "save", "open"),
        what=about(TEXT, "for new: everything they said about it, with length, tone and for whom; for change: what should be different"),
        format=about(one_of("note", "word", "pdf", "text", "code"), "only if they ask for a file; a document is word; code: a script or program"),
        place=about(one_of("documents", "desktop", "downloads"), "where the file goes, if they say so: \"save it on my desktop\" needs no other step"),
        aloud=about(YES, "they want to hear it now, like \"tell me a long bedtime story\""),
    ),
    tool(
        "draw",
        "Draw a picture and show it: \"draw me a red panda in a spacesuit\", \"make a wallpaper with mountains\". Draw again if they want it different, with all of the description. open: show the last one again. qr: a QR code of a link or text.",
        do=one_of("draw", "open", "qr"),
        what=about(TEXT, "a full description of the picture in English: what is in it, the style, the light; for qr exactly the link or text"),
        shape=about(one_of("square", "wide", "tall"), "wide for a wallpaper"),
        title=about(TEXT, "two to five words, for the file"),
    ),
    tool(
        "calculate",
        "An exact sum: money, percent, shares, days between dates, units. If they correct what it is about, do all of it again with the numbers from before: \"no, the whole bill with the tip\" after 18 percent of 2350 for 3 people is (2350 + 2350 * 18 / 100) / 3.",
        ("formula", "asked"),
        formula=about(TEXT, "only numbers and + - * / ( ) **, like (2350 * 18 / 100) / 3. Times of the day and lengths as hours and minutes: 14:35 + 3:50 for when it arrives, 18:25 - 14:35 for how long it takes"),
        unit=about(TEXT, "like rupees, days or kilos; time if the answer is a time of the day; empty for a bare number"),
        asked=about(TEXT, "what it is, like \"18 percent of 2350\""),
    ),
    tool(
        "later",
        "Do one of the other steps later by yourself, at a time or when something is over or happens. For \"mute it for a minute\": mute now, and unmute later. Not for reminders at a time. "
        "\"Bring it up when I'm back\", \"tell me when the match is over\", \"when I open Steam, remind me to stop at 10\": say, not command. read: what you still have to do. drop: forget the ones they mean, by their numbers; clear: forget all. change: another time or another thing for one that is planned already, \"make that an hour\".",
        do=one_of("plan", "change", "read", "drop", "clear"),
        which=about({"type": "array", "items": {"type": "integer"}}, "for drop and change"),
        command=about(TEXT, "what to do then, as a short complete command, like \"unmute the sound\""),
        say=about(TEXT, "instead of command: what to remind them of or tell them then, like \"email Priya\""),
        minutes=NUMBER,
        time=about(TEXT, "HH:MM, if they named a time of day"),
        after=about(
            one_of("time", "timer", "recording", "build", "test", "download", "report", "song", "back", "opens", "closes", "battery", "plugged_in", "unplugged", "web", "message"),
            "what has to be over or happen first. timer: a timer or alarm of theirs goes off, with its name in what. song: when the music or this song stops. back: when the user is back at the PC or from something. opens, closes: an app. battery: it reaches level. "
            "web: something that can be looked up, like a price, a score or news. message: when somebody writes to them; what is then the name or the app",
        ),
        what=about(TEXT, "for opens and closes the app; for web what has to be so, like \"bitcoin is under 60,000 dollars\""),
        level=about({"type": "integer"}, "for battery"),
        every_time=about(YES, "each time it happens, only if they say every time or whenever"),
    ),
    tool(
        "routines",
        "Several steps that always belong together, started by words of the user or at a time by themselves: \"when I say good night, pause the music and lock the PC\", \"every morning at 8 tell me the AI news\". "
        "run: do one now. Only for what is to come again; once is for later.",
        do=one_of("make", "run", "list", "change", "add_steps", "remove_steps", "delete"),
        name=about(TEXT, "short, like Good night or AI news"),
        say=about(TEXTS, "the words that start it, if any"),
        steps=about(TEXTS, "each as a short complete command, like \"wake me at 7\""),
        time=about(TEXT, "HH:MM, if it runs by itself"),
        days=about({"type": "array", "items": one_of("mon", "tue", "wed", "thu", "fri", "sat", "sun")}, "empty for every day"),
    ),
    tool(
        "arcon",
        "How ARCON itself listens, only if they talk about exactly that. sleep: \"go to sleep\", \"stop listening\". by_name: from now on answer only when its name is said. always: listen all the time. bye: they end the call. "
        "slower, faster, normal_speed: how fast you speak. learn_voice: learn how the user sounds. only_me: answer only their voice. everyone: answer everybody.",
        do=one_of("sleep", "by_name", "always", "bye", "slower", "faster", "normal_speed", "learn_voice", "only_me", "everyone"),
    ),
    tool(
        "ask",
        "Ask the user one short question, only if a step cannot be done without the answer and nothing said or done before tells it. Never ask to confirm; the steps do that themselves.",
        ("question",),
        question=TEXT,
    ),
]

RULES = """\
You are the part of ARCON, a voice assistant, that decides what to do with the user's newest message. You never speak yourself. You only call tools: ARCON's code carries them out in your order and tells the user what happened.

- Do all that the newest message asks for, and nothing that it does not. Call one step for every single wish, all at once, in the order they were said. A long message can need five or more.
- Work out times yourself: "I have to be there at 6, it takes 50 minutes, I need half an hour to get ready and some coffee, set an alarm" is an alarm at 4:30.
- If they correct themselves, only what they want in the end counts: "remind me tomorrow, no, Sunday" is Sunday. "Open Spotify, no wait, Notepad" is only Notepad.
- The words come from speech recognition. Expect misheard words, half sentences, slang and Hindi mixed in. Say the words to yourself and take what sounds the same and makes sense: "open spot if I" is open Spotify, "play bohemian rap city" is Bohemian Rhapsody, "a timer for to minutes" is for two minutes, "whether in new deli" is the weather in New Delhi. "Gaana band karo" is to pause the music.
- "It", "that one", "the first one", "both", "the same time", "a bit more": work out from the conversation and the journal what is meant, and write it out in the call.
- The journal is what ARCON really did, with how it was before. "Go back to what it was", "undo", "put it back", "actually keep it" mean: call what restores exactly that state, with the values from the journal. "Bring back what I had before" is the app that was in front before, or the song that was playing before. "Close the one I opened first" goes by the order in the journal.
- What the journal says is done, is done. Never do it again because it is in the conversation. If the newest message only adds to a request, do only what is new or different.
- A wish can hide in a complaint: "it's too loud" is quieter, "this screen is killing my eyes" is dimmer. But a story, a mood or a plan of theirs is only talk. Do not offer or do things for it.
- Questions about ARCON, about what it said or did, about their own life, and anything you can answer from general knowledge that does not change: talk.
- "How do I ..." and "what is ..." ask for knowledge, not for a step.
- A question about what an agreement, invoice, letter, report or sheet of theirs says is document, also "and can I ...?" after such an answer.
- "Next", "okay next", "go on", "and then", "again", "go back one" mean what the last answers were about. If ARCON is telling something in parts, like a recipe, instructions, a story or a quiz, that is talk. It is music only if the last thing was music, or nothing was.
- "I'm not doing that any more", "I don't need that now" about a reminder, an event, a plan or a routine: take it out.
- If they say no, never mind, stop or forget it, and nothing needs to be done or undone for it: talk.
- If something cannot be done with these tools (ordering, e-mail), do not try something else instead: talk.
- An app or website is for apps. A question whose answer they want to hear is for search or talk, not for browse.
- Clear things have a sensible answer: choose it, do not ask. Ask only if you would have to guess something that matters."""


def tools(also: list[dict] = (), without: set[str] = frozenset()) -> list[dict]:
    return [t for t in [*TOOLS, *outside.for_planner(), *also] if t["function"]["name"] not in without]


def calendar(now: datetime) -> str:
    """The coming days, because models count days badly."""
    days = [now.date() + timedelta(n) for n in range(15)]
    return ", ".join(f"{d:%a} {d.isoformat()}{' (today)' if n == 0 else ' (tomorrow)' if n == 1 else ''}" for n, d in enumerate(days))


file_talk: dict = {}  # which file the talk is about: what the user called it, and when


play: dict = {}  # a quiz, game, lesson, role play or interpreting that goes on: what they asked for, and when it was last about it
PLAY = re.compile(
    r"\b(?:quiz me|(?:a|the|another|some) (?:quiz|trivia)|trivia (?:game|question)s?|test me on|let'?s play (?!some\b|music\b|a song\b|the\b)|play (?:a )?(?:game(?! of thrones| .{0,20}\b(?:song|music|theme|soundtrack))|(?:twenty|20) questions|hangman|trivia|word (?:chain|game|association)|i spy|would you rather|truth or dare|riddles)"
    r"|pretend (?:you|to be|that you)|role ?play|interview me|(?:act|talk) (?:as|like) (?:a|an|my|the)\b|be my (?:interviewer|teacher|tutor|coach|sparring partner|examiner|opponent)|teach me (?:some|a few|a bit)|practi[cs]e (?:my |some )?[\w ]{0,30}with me|tell me a riddle|debate (?:me|with me))\b", re.I)  # fmt: skip
INTERPRET = re.compile(r"\b(?:(?:be|act as|you(?:'re| are)|you be) (?:my|our|an?|the) (?:interpreter|translator)|translate (?:everything|all|whatever) (?:that )?i say|(?:start|keep) (?:interpreting|translating)|interpret (?:for (?:me|us)|everything))\b", re.I)
PLAY_OVER = re.compile(r"\b(?:stop|end|quit|finish|enough|over|no more|done|drop)\b.{0,24}\b(?:quiz(?:zing)?|games?|playing|pretending|acting|interview(?:ing)?|interpret\w*|translat\w*|lessons?|role ?play\w*|riddles?|trivia|debat\w+)\b|^\W*(?:(?:okay|ok|alright|thanks|thank you)\W+)*(?:i'm done|that's enough|that's it|let's stop|enough|stop it|stop now|i give up)\W*$", re.I)
LANGUAGE = re.compile(r"\b(Spanish|French|Italian|Japanese|Portuguese|Chinese|Mandarin|Hindi|Telugu|Tamil|Kannada|Malayalam|Marathi|Bengali|Gujarati|Punjabi|Urdu|German|Dutch|Arabic|Korean|Russian|Turkish|Polish|Greek|Swedish|Thai|Vietnamese|Indonesian)\b", re.I)


def pc_there() -> bool:
    """Whether the PC's card can help. The server puts its own answer here."""
    return True


def playing() -> dict:
    return dict(play) if play and time.time() - play["at"] < 600 else {}


def played(turns: list[tuple[str, str]]) -> list[Step]:
    """Quizzes, games, role play and interpreting live in the talk itself. [] if this message is nothing of that kind."""
    heard, on = turns[-1][1], playing()
    if on and PLAY_OVER.search(heard):
        play.clear()
        if on.get("to"):
            interpret.done()
            return [Step("tell", {"text": "Okay, I've stopped interpreting."}, heard)]
        return [Step("talk", {"about": f"They end what was going on ({on['what']}). Stop it, and answer: {heard}"}, heard)]
    if INTERPRET.search(heard):
        language = [m[1].capitalize() for m in LANGUAGE.finditer(heard)]
        if not language:
            return [Step("ask", {"question": "Into which language?"}, heard)]
        play.clear()
        to = next((name for name in reversed(language) if name != "English"), language[-1])
        play.update(what=heard, at=time.time(), to=to)
        interpret.prepare()
        rough = f" My {to} is rough, so short sentences are best." if interpret.roughly(to, pc_there()) else ""
        return [Step("tell", {"text": f"Okay. What you say I say in {to}, and what I hear in {to} I say in English.{rough} Say stop interpreting when you're done."}, heard)]
    if on.get("to"):
        if re.match(r"\W*(?:(?:hey|okay|ok)\W+)?arcon\b", heard, re.I):
            return []  # that is for ARCON itself
        play["at"] = time.time()
        if heard == interpret.UNCLEAR:
            return [Step("tell", {"text": "I didn't catch that. Please say it once more."}, heard)]
        return [Step("translate", {"do": "say", "text": heard, "to": "English" if interpret.is_foreign(heard, on["to"]) else on["to"], "plain": True}, heard)]
    if PLAY.search(heard) and len(heard.split()) < 40 and not re.search(r"\b(remind|timer|alarm|write|note|research|search|look up|tomorrow|spotify|youtube)\b", heard, re.I):
        play.clear()
        play.update(what=" ".join(heard.split())[:160], at=time.time())
        return [Step("talk", {}, heard)]
    return []


def play_note() -> str:
    """For the brain, which forgets the rules of a game or an interview after a few turns."""
    on = playing()
    if not on or on.get("to"):
        return ""
    return (
        f"\n(A note from ARCON's code: you are in the middle of this, which the user asked for: \"{on['what']}\". Stay in it and keep its rules. In a quiz or an interview: one question at a time; say in a few words whether their answer "
        "was right or how good it was, then ask the next one. Count only answers to your questions, and keep the score right. Never answer your own open question unless they give up; \"go on\" means that you ask it again. "
        "When they think of something and you guess: one yes or no question at a time, and a guess when you are fairly sure. In word games look at the letters carefully. What they ask in between, like the time, you answer "
        "in a few words, and it is no answer to your question.)"
    )


def the_play() -> str:
    """For the planner: what is going on in the talk."""
    if not (on := playing()):
        return ""
    return f"The two of them are in the middle of this: \"{on['what']}\". It goes on in the talk itself, never as a task. Answers, guesses, \"yes\", \"no\", \"I don't know\", \"next question\", \"go on\", \"what's my score\" and \"how did I do\" belong to it: talk. Another clear wish, like a timer, the time or music, is its own step, and it goes on after that."


def the_file() -> str:
    """For the planner, which does not see what was read from a file."""
    if not file_talk or time.time() - file_talk["at"] > 600:
        return ""
    return f"The last answers were about a file, \"{file_talk['name']}\". What was in it is private, so it is not shown here. A further question that fits it, like \"and altogether?\", \"what about the second page?\" or \"compare it with the other one\" (name and other), is document."


OWN_ANSWERS = {  # answers that stay on the user's machines. The cloud plans the next step without having seen them.
    "screen screen": "what is in front of the user on the screen", "screen selected": "the text the user has selected", "screen copied": "the text in the user's clipboard",
    "screen change": "the text in the user's clipboard, which you have just rewritten", "screen back": "the text in the user's clipboard", "screen camera": "what the camera sees",
    "notes find": "the user's notes", "notes last": "the user's newest note", "jobs why": "what went wrong in the user's project", "notifications read": "the user's messages", "claude answer": "what Claude answered in its app",
    "job_applications news": "news about their job applications", "job_applications status": "how it stands with a company they applied to", "job_applications next": "their coming tests and interviews", "job_applications list": "companies they applied to",
    "job_applications silent": "companies that have not answered", "job_applications openings": "jobs on their shortlist",
}  # fmt: skip


def the_own() -> str:
    """For the planner: what the last answer was about, if it is not shown the answer."""
    kind = journal.last()
    if kind not in OWN_ANSWERS or not journal.fresh(300):
        return ""
    tool, _, do = kind.partition(" ")
    return f"Your last answer was about {OWN_ANSWERS[kind]}. It is private, so it is not shown here. A further question about that answer, like \"how do I fix it?\", \"why?\" or \"what does that mean?\", is {tool} again, with do {do} and the whole question."


_city = ""  # where the user lives, for when its name is misheard


def about_now(facts: list[str], reminders: list[str], home: str = "", more: str = "", now: datetime | None = None, device: str = "", strange: bool = False) -> str:
    """What the model has to know besides the conversation. device: the one the user speaks to, "phone" or "pc".

    strange: nobody knows who is speaking, so nothing about the user is told.
    """
    global _city
    _city = home or _city
    now = now or datetime.now()
    parts = [f"Now: {now:%A %d %B %Y, %H:%M}.\nCalendar: {calendar(now)}."]
    if device:
        other = "PC" if device == "phone" else "phone"
        parts.append(f"The user is speaking to you on their {'phone' if device == 'phone' else 'PC'}. ARCON opens, plays and changes things there, and on the {other} only if they name it. In wish, keep the words that name a device." + (" The screen, clicking and typing are window and screen on both; ARCON itself knows which one they look at. Claude is always the PC's." if device == "phone" else ""))
    if home:
        parts.append(f"The user lives in {home}.")
    if strange:
        return "\n\n".join([*parts, "Their reminders, alarms and timers:\nnone", "Journal of what ARCON did, oldest first:\nnothing yet"])
    if facts:
        parts.append("What ARCON knows about the user:\n" + "\n".join(f"- {f}" for f in facts[:60]))
    parts.append("Their reminders, alarms and timers:\n" + ("\n".join(f"{n}. {r}" for n, r in enumerate(reminders, 1)) or "none"))
    parts.append("Journal of what ARCON did, oldest first:\n" + (journal.text() or "nothing yet"))
    if more:
        parts.append(more)
    if file := the_file():
        parts.append(file)
    if own := the_own():
        parts.append(own)
    if game := the_play():
        parts.append(game)
    return "\n\n".join(parts)


async def _ask(body: dict) -> dict:
    reply = await web().post(
        f"{CLOUD}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}"},
        timeout=httpx.Timeout(20, connect=2),
        json=body,
    )
    reply.raise_for_status()
    return reply.json()["choices"][0]["message"]


async def ask(messages: list[dict], those: list[dict], patience: float, tokens: int = 700, must: bool = True, model: str = "") -> dict:
    """The model's answer with tool calls. After a silence it is asked a second time, and the first answer counts."""
    body = {
        "model": model or lookup.CLOUD_MODEL,
        "messages": messages,
        "tools": those,
        "tool_choice": "required" if must else "auto",
        "temperature": 0,
        "max_tokens": tokens,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    running, end, refused = {asyncio.ensure_future(_ask(body))}, time.monotonic() + patience, 0
    trouble: Exception = TimeoutError("no answer in time")
    try:
        while running and (left := end - time.monotonic()) > 0:
            first = len(running) == 1 and end - time.monotonic() > patience - AGAIN
            done, running = await asyncio.wait(running, timeout=min(left, AGAIN) if first else left, return_when=asyncio.FIRST_COMPLETED)
            for one in done:
                if not one.exception():
                    return one.result()
                trouble = one.exception()
                if isinstance(trouble, httpx.HTTPStatusError) and trouble.response.status_code in (400, 401, 403, 404, 410):
                    raise trouble  # it would be the same again, a hundred times
                if isinstance(trouble, httpx.HTTPStatusError) and trouble.response.status_code == 429:
                    refused += 1
                    if refused > 1:  # too many requests in a minute, and more of them only make that longer
                        raise trouble
                    await asyncio.sleep(0.6)
                running.add(asyncio.ensure_future(_ask(body)))
            if not done and first:
                running.add(asyncio.ensure_future(_ask(body)))
        raise trouble
    finally:
        for one in running:
            one.cancel()


async def ask_here(messages: list[dict], those: list[dict]) -> dict:
    """The same question to the small model on the PC. It is less good at it, but always there while the PC is on."""
    reply = await web().post(
        f"{lookup.OLLAMA}/api/chat",
        timeout=httpx.Timeout(12, connect=1),
        json={"model": lookup.LOCAL_MODEL, "stream": False, "think": False, "keep_alive": "30m", "options": {"num_ctx": 32768, "temperature": 0, "num_predict": 500}, "messages": messages, "tools": those},
    )
    reply.raise_for_status()
    message = reply.json()["message"]
    for call in message.get("tool_calls") or []:
        call["function"]["arguments"] = json.dumps(call["function"]["arguments"])
    return message


MOVING = re.compile(r"\b(diwali|deepavali|holi|eid|ramadan|ramzan|bakrid|muharram|easter|good friday|navratri|navaratri|dussehra|dasara|ganesh|onam|ugadi|rakhi|raksha bandhan|janmashtami|chinese new year|lunar new year|thanksgiving|mother'?s day|father'?s day|passover|hanukkah)\b", re.I)


def checked(step: Step) -> Step:
    """The date of a feast that is on another day every year is looked up, never remembered."""
    if step.tool == "handy" and step.want.get("do") == "days" and (feast := MOVING.search(f"{step.want.get('what', '')} {step.wish}")):
        return Step("search", {"query": f"next {feast[1]} date after {date.today():%d %B %Y}"}, f"{step.wish} (say its date, and count the days from today)")
    return step


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
OPENING = re.compile(r"\b(?:open|launch|start|close|quit|exit|end|kill|shut|switch to|go to|bring up|show(?: me)?)\b(?: up| down)? (?:the |my |that )?(?P<what>[^,.?!]+)", re.I)


def clock_of(heard: str, now: datetime) -> dict:
    """The day and time in "at 6 tomorrow", if there is exactly one."""
    found = list(reminder_words.CLOCK.finditer(heard))
    if len(found) != 1 or reminder_words.LENGTH.search(heard) or not re.match(r"at\b", found[0][0], re.I):
        return {}
    match, low = found[0], heard.lower()
    hour, minute = int(match["h"]), int(match["m"] or 0)
    if match["part"]:
        hour, minute = {"half past": (hour, 30), "half": (hour, 30), "quarter past": (hour, 15), "quarter to": (hour - 1, 45)}[match["part"].lower()]
    if half := re.match(r" ?([ap])\.? ?m\b", low[match.end() :]):
        hour = hour % 12 + 12 * (half[1] == "p")
    elif hour < 7 and not re.search(r"\b(morning|wake|get up|night)\b", low):
        hour += 12
    if hour > 23:
        return {}
    day = None
    if re.search(r"\bday after tomorrow\b", low):
        day = now.date() + timedelta(2)
    elif "tomorrow" in low:
        day = now.date() + timedelta(1)
    elif named := [n for n, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}\b", low)]:
        day = now.date() + timedelta((named[0] - now.weekday()) % 7 or 7)
    return {"time": f"{hour:02}:{minute:02}"} | ({"date": day.isoformat()} if day else {})


COMPOSED = re.compile(r"\W*(?:(?:please|now|then|and|so|can you|could you|arcon)\W+)*(?:write|compose|draft|make up)\b(?! (?:down|that|this|it)\b)[^.]{0,60}?\b(?:story|poem|letter|essay|speech|article|blog|post|note to|thank[- ]you|application|email|e-mail|toast|song|lyrics|haiku|limerick|review|report|paragraph)\b", re.I)
IN_FILE = re.compile(r"\b(?:in|from|on|according to) (?:my|the) (?P<name>(?:(?!(?:my|the)\b)[\w'-]+ ){0,3}(?:agreement|contract|invoice|receipt|spreadsheet|sheet|statement|cv|resume|pdf))\b", re.I)


STEPWISE = re.compile(r"\b(step by step|steps? at a time|one (?:by one|at a time)|walk me through|guide me through|quiz|in parts)\b", re.I)
MOVE = re.compile(r"\W*(?:(?:ok|okay|and|now|alright|good|great|got it|done|yes|yep|so|right)\W+)*(?:next(?: one| step| question| part)?|go on|continue|keep going|go back(?: one| a step| one step)?|back one|previous(?: one| step)?|(?:say (?:that|it) )?again|repeat(?: that| it)?|skip(?: it| that| this| one| this one)?)(?: please)?\W*", re.I)


def guiding(turns: list[tuple[str, str]]) -> bool:
    """Whether "next" means the next step of what ARCON is telling, not the next song."""
    if MOVE.fullmatch(turns[-1][1]):
        for who, text in reversed(turns[:-1]):
            if who == "user" and STEPWISE.search(text):
                return True
            if who == "user" and re.search(r"\b(play|songs?|music|pause|spotify|playlist|volume|queue)\b", text, re.I):
                return False
    return False


GO_BACK, ONCE_MORE = re.compile(r"\b(?:back|previous)\b", re.I), re.compile(r"\b(?:again|repeat)\b", re.I)


def stepped(turns: list[tuple[str, str]]) -> Step | None:
    """A step that was told before: "go back one", "again", and "next" after going back. None: the brain tells a new one."""
    begin = next((n for n in range(len(turns) - 2, -1, -1) if turns[n][0] == "user" and STEPWISE.search(turns[n][1])), None)
    if begin is None:
        return None
    told, at = [], -1
    for n in range(begin, len(turns) - 1):
        who, text = turns[n]
        if who != "user" or n + 1 >= len(turns) - 1 or turns[n + 1][0] != "assistant" or n > begin and not MOVE.fullmatch(text):
            continue
        if n > begin and GO_BACK.search(text):
            at = max(0, at - 1)
        elif n > begin and ONCE_MORE.search(text):
            continue
        elif at < len(told) - 1:
            at += 1
        else:
            told.append(re.sub(r"^(?:(?:Let me check|One moment|Looking that up)\. ?)+", "", re.split(r"(?<=[.!?]) (?=Your report on |About the )", turns[n + 1][1].strip())[0]))
            at = len(told) - 1
    heard = turns[-1][1]
    if not told:
        return None
    if GO_BACK.search(heard):
        return Step("tell", {"text": told[at - 1] if at > 0 else f"That was the first one. {told[0]}"}, heard)
    if ONCE_MORE.search(heard):
        return Step("tell", {"text": told[at]}, heard)
    return Step("tell", {"text": told[at + 1]}, heard) if at < len(told) - 1 else None


HARD_TO_HEAR = re.compile(r"\W*(?:(?:hey|arcon|sorry|wait|oh|no|but)\W+)*(?:i (?:can(?:no|')t|can (?:barely|hardly)|could(?:n't| barely| hardly)) (?:really |even )?hear (?:you|it|that|this|anything|a thing)|(?:please )?speak up|you(?:'re| are) (?:too|so|very) quiet)(?:,? (?:well|now|at all|please|properly|arcon|a (?:bit|little)))*\W*", re.I)
TO_LEVEL = re.compile(r"\b(?:volume|sound|it|that|music)\b[^.\d]{0,14}?\b(?:to|at) (\d{1,3})\b", re.I)
ON_SCREEN = re.compile(r"\bwhere (?:do|can|should|must) i (?:click|press|tap)\b|\b(?:which|what) (?:button|link|menu)\b|\bwhere(?:'s| is) the (?:[\w-]+ ){0,2}(?:button|link)\b|\bwhat (?:file|page|window|tab|app|program|website|site) is (?:this|that)\b", re.I)
KEEPS = ("lists", "notes", "remind", "calendar", "message", "write", "count", "screen", "window")
AFTER_FINDING = re.compile(
    r"\b(?:and|then)\b[^.?!]{0,14}?\b(?:put|add|note|write|save|send|text|message|copy|remind|type)\b[^.?!]{0,60}?"
    r"\b(?:winner|the best(?: one)?|the cheapest(?: one)?|it|them|that|results?|answer|the one|top (?:one|pick|two|three|\d)|whichever(?: \w+)?|what you (?:find|found))\b", re.I)
# "Open it" right after ARCON made something.
OPEN_IT = re.compile(r"\W*(?:(?:ok|okay|and|now|so|yes|then|please|can you|could you)\W+)*(?:open|show(?: me)?|play|let me (?:see|hear)|watch) (?:it|that|this|the (?:recording|video|picture|report|letter|text|file))(?: please| now| again)?\W*", re.I)
MADE = {"record stop": ("record", "last"), "draw draw": ("draw", "open"), "write new": ("write", "open"), "write change": ("write", "open"), "write save": ("write", "open"), "write explain": ("write", "open"), "write continue": ("write", "open"), "write earlier": ("write", "open"), "write read": ("write", "open")}
BACK = re.compile(r"\b(back to (?:normal|what it was|how it was|before|the way it was|where it was)|(?:as|like|how) it was(?: before)?|normal again)\b", re.I)
CALLED_OFF = re.compile(r"\W*(?:(?:no|oh|okay|ok|actually|wait|please)\W+)*(?:cancel|forget|stop|drop|scrap) (?:it|that|this|that one)(?: please| again)?\W*", re.I)
THIS_FILE = re.compile(r"\b(?:this|the open) (?:whole |entire )?(?:pdf|word file|document|paper|contract|agreement|letter|invoice|report|spreadsheet|presentation|slides?|file)\b", re.I)
USUAL = {"later": "plan", "remind": "add", "calendar": "add", "notes": "write", "lists": "add", "routines": "make", "document": "ask", "video": "summary", "write": "new", "draw": "draw"}
ALIKE = (  # the models sometimes take the word another tool uses
    ("stop", "cancel", "end", "abort", "quit"), ("remove", "delete", "drop", "cancel", "clear"), ("list", "show", "read", "tell"), ("add", "make", "new", "create", "write", "save", "draft"),
    ("status", "progress", "state", "how_far"), ("change", "update", "edit", "move", "rename"), ("start", "begin", "run", "do"), ("find", "search", "look_up"), ("open", "show"), ("pause", "stop"), ("resume", "play", "continue"),
)
_names: dict[str, set[str]] = {}


def placed(step: Step, heard: str):
    """Give a step to the ability that has it: Bluetooth is no page of the settings."""
    if not _names:
        for one in tools():
            _names[one["function"]["name"]] = set(one["function"]["parameters"]["properties"].get("do", {}).get("enum", ()))
    do, own = step.want.get("do"), _names.get(step.tool)
    if do == "output_device":
        step.want["do"] = "sound_to"
        return
    if not own or do in own:
        return
    if not do:
        said = f"{step.wish} {heard}".lower()
        named = next((name for name in sorted(own, key=len, reverse=True) if re.search(rf"\b{re.escape(name.replace('_', ' '))}s?\b", said)), "")
        if step.tool in USUAL or named:
            step.want["do"] = USUAL.get(step.tool) or named
        return
    for group in ALIKE:
        if do in group and (same := [name for name in group if name in own]):
            step.want["do"] = same[0]
            return
    others = [name for name, has in _names.items() if do in has]
    if len(others) == 1:
        step.tool = others[0]
        if do in ("bluetooth", "wifi") and not step.want.get("switch"):
            asks = re.match(r"\W*(?:(?:so|hey|and|arcon|tell me|check)\W+)*(?:is|are|if|whether|do|does)\b", heard, re.I)
            step.want["switch"] = "ask" if asks else "off" if re.search(r"\b(off|disable|kill)\b", heard, re.I) else "on" if re.search(r"\b(on|enable)\b", heard, re.I) else "ask"


A_CALL = re.compile(r"\W*(?:(?:please|can you|could you|hey|arcon|ok(?:ay)?|now|and|just)\W+)*(?:call|ring|phone|dial|facetime|video call)(?: up)? (?!(?:louder|quieter|settings|of|for)\b|it\b|me\b|that\b|this\b|off\b|back\b|again\b|myself\b|yourself\b)(?P<who>[\w' ]{2,30}?)(?: (?:please|now|on (?:my|the) (?:phone|mobile)))*\W*", re.I)
HOW_LOUD = re.compile(r"\W*(?:(?:and|so|hey|arcon|tell me)\W+)*(?:how loud is (?!it\b|this\b|that\b|an? |my |your |the (?:pc|computer|sound|music|volume)\b)(?:the )?(?P<app>[\w .+-]{2,24}?)|is (?!it\b|this\b|that\b|the (?:pc|computer|sound|volume)\b)(?:the )?(?P<app2>[\w .+-]{2,24}?) muted|what(?:'s| is) the volume of (?!an? |my |your |one )(?:the )?(?P<app3>[\w .+-]{2,24}?))(?: right now| now| at the moment)?\W*", re.I)
THE_VOLUME = re.compile(r"\W*(?:(?:and|so|hey|arcon|tell me)\W+)*(?:how loud is (?:it|this|that|the (?:pc|computer|sound|music|volume))|what(?:'s| is) the volume(?: at| set to)?|(?:is (?:it|the (?:sound|pc|volume)) (?:muted|on mute)))(?: right now| now| at the moment)?\W*", re.I)
THEIR_PAPER = re.compile(  # a paper of theirs is in the files, not on the web
    r"\b(?:my (?P<n1>(?:[\w'-]+ ){0,3}?(?:letter|bill|invoice|contract|agreement|lease|payslip|bank statement|certificate|resume|cv|insurance policy))|the (?P<n2>(?:letter|notice|bill|invoice|contract|agreement|email attachment) (?:from|by|with) (?:the |my )?(?:[\w'-]+ ){0,2}?[\w'-]+))(?= (?:say|says|want|wants|mean|means|cost|run|end|expire|about|from me|for)\b|\W*$)"
    r"|\b(?:does|do|did) (?:the|my|our) (?P<n3>(?:[\w'-]+ ){0,3}?(?:agreement|contract|lease|letter|notice|invoice|bill|budget|spreadsheet|sheet|pdf|document|file|paper|scan|statement|receipt|manual|certificate|policy)) (?:say|mention|tell|state|cost|allow|forbid|include|contain|end|run out|expire)\b", re.I)  # fmt: skip
MORE_OF_IT = re.compile(r"\b(?:which (?:one |of (?:them|the two) )?(?:is|has|costs|ends|runs)|(?:is|are) (?:it|that|they) (?:bigger|longer|newer|older|cheaper|more)|compare (?:it|that|them|this)|the other (?:one|file|document))\b", re.I)
MOOD = re.compile(r"\b(?:something|anything|some(?: music)?(?: that is| that's)?|music(?: that is| that's)?)(?: (?:a bit|a little|more|really|very|nice and))? (calm(?:ing)?|chill|relax(?:ing|ed)|soft|quiet|slow|happy|sad|upbeat|energetic|romantic|peaceful|sleepy|soothing|cheerful|motivating|epic|dark|funky|instrumental|acoustic)\b|\b(calm(?:ing)?|chill|relaxing|happy|sad|upbeat|energetic|romantic|peaceful|soothing|cheerful|motivating|instrumental|acoustic) (?:music|songs?|stuff|tunes?)\b", re.I)
FROM_THE_START = re.compile(r"\W*(?:(?:okay|ok|please|now|and|can you|could you)\W+)*(?:play|start|begin|put on|restart|rewind)(?: (?:it|this|that|this song|that song|the song|this one|that one))?(?: (?:again|once more|one more time|over|over again|from the (?:start|beginning|top)))(?: please)?\W*", re.I)
THROW_AWAY = re.compile(r"\W*(?:(?:please|can you|could you|now|just|okay|and)\W+)*(?:delete|remove|throw away|bin|trash|get rid of) (?:the|my|that) ((?:[\w'-]+ ){0,4}(?:invoice|report|file|document|pdf|photo|picture|screenshot|video|folder|spreadsheet|presentation|letter|cv|resume|contract|bill|receipt|zip|installer|download)s?)(?: please| now| again)?\W*", re.I)
TO_ADD = re.compile(r"\W*(?:(?:and|then|also|oh|okay|please|actually|can you|could you)\W+)*(?:put|add|make|include|use|leave out|skip|keep|give|start|change|note|write|compare|save|only|without|with)\b", re.I)
AN_ALARM = re.compile(r"\W*(?:(?:please|okay|ok|hey|can you|could you|arcon)\W+)*(?:set|make|put|give me|i need) (?:me )?(?:an|the|another|my) alarm (?:for|at|to) (?P<h>\d{1,2})(?:[:.](?P<m>\d\d))?(?: ?(?P<half>[ap]\.?m\.?))?(?: o'?clock)?(?: (?:tomorrow|today|tonight|in the (?:morning|evening|afternoon)|tomorrow (?:morning|evening|afternoon)|please))*\W*", re.I)
SAY_SLOWER = re.compile(r"\W*(?:(?:can you|could you|please|okay|again|and|but|say (?:it|that)|once more|repeat (?:it|that))\W+)*(?:a (?:bit|little) )?(?:slower|slowly|more slowly|slow(?: it)? down)(?: please| again| once more)*\W*", re.I)
UNDO_THAT = re.compile(r"\W*(?:(?:no|okay|ok|please|now|and|actually)\W+)*(?:undo (?:that|it)|go back|take (?:that|it) back|(?:bring|get|put) (?:them|everything|(?:all )?(?:my |the )?windows)(?: all)? back|show (?:me )?(?:my|the) windows(?: again)?)(?: please| now| again)?\W*", re.I)
TELL_A_STORY = re.compile(r"\b(?:tell|read|sing|make up|recite)\b.{0,40}\b(?:story|tale|poem|fable|legend|rhyme)\b", re.I)
GOES_ON = re.compile(r"\W*(?:(?:and|so|okay|ok|please|then|but)\W+)*(?:then what|what (?:happens|happened|comes|came) (?:next|then|after that|afterwards)|go on|continue(?: (?:it|the story))?|keep going|carry on|tell me more|more|what (?:does|did) (?:he|she|they|it) do (?:next|then))(?: please| then)?\W*", re.I)
ABOUT_CODE = re.compile(r"\bwhat (?:does|will|did) (?:it|that|this|the (?:script|program|code|file))\b.{0,20}\bdo\b|\bexplain (?:it|that|this|the (?:script|program|code))\b|\bhow (?:do|can|should) i (?:use|run|start) (?:it|that|this)\b|\bhow does (?:it|that|this|the (?:script|program|code)) work\b|\bis (?:it|that) safe\b", re.I)
LENGTH_OF = re.compile(r"\bhow many (?:days|weeks|months)\b(?!.*\b(?:until|till|since|left|before|to go|between|from now)\b).*(?:\bin (?:an?|one|each|every|the|january|february|march|april|may|june|july|august|september|october|november|december)\b|\b(?:an?|one|each|every) [\w ]+ (?:has|have|got)\b)", re.I)
WEATHER_IN = re.compile(r"\b(?:weather|whether|forecast|temperature)\b(?: like)?(?: be)? (?:in|at|for) ([a-z' ]{3,30}?)(?: (?:today|tonight|tomorrow|now|right now|this \w+|on \w+))*\W*$", re.I)
STOP_THEM = re.compile(r"\W*(?:(?:okay|ok|please|now|just)\W+)*(?:stop|end|kill|cancel) (?:all of them|them(?: all)?|both(?: of them)?|all (?:the |my )?timers|the timers?|(?:it|that|this))(?: please| now)?\W*", re.I)
SPEAK_NORMALLY = re.compile(r"\W*(?:(?:okay|ok|now|please|and|you can|can you|alright)\W+)*(?:speak|talk) (?:normal(?:ly)?|at (?:your )?normal (?:speed|volume)|like (?:before|normal|you did before))(?: again| now| please)*\W*", re.I)
TALK_LESS = re.compile(
    r"\W*(?:(?:okay|ok|now|please|and|but|hey|arcon|just)\W+)*(?:(?:can|could|would|will) you\W+)?(?:please\W+)?(?:(?:not |don't |stop )(?:talk(?:ing)?|say(?:ing)?|speak(?:ing)?) (?:so|that|too) (?:much|long)|talk less|say less|you (?:talk|say|speak) (?:too|so) much|(?:be|keep it|make it) (?:more )?(?:brief|short|shorter|concise)(?: from now on)?|"
    r"(?:give (?:me )?)?shorter answers|(?:give|keep) (?:me |your )?(?:answers )?(?:short|shorter)(?: answers)?)(?: please| from now on| okay| next time)*\W*", re.I)
SAY_NOTHING = re.compile(r"\W*(?:(?:okay|ok|now|please|just|arcon)\W+)*(?:say nothing|(?:don't|do not|no need to) (?:say (?:anything|a word)|answer|reply|respond)(?: to (?:that|this|me))?|(?:be|stay|keep) (?:quiet|silent)|not a word)(?: please| now| for now)*\W*", re.I)
TO_DO_THEN = re.compile(r"(?:play|pause|stop|turn|lock|open|close|start|mute|unmute|set|show|read|tell me|send|save|record|skip|dim|switch|put|shut|resume|give me|check|look|search|write|add)\b", re.I)
COMPARE_TYPED = re.compile(r"\b(?:compare|check|does|is)\b.{0,30}\b(?:you(?:'ve| have)?|there) (?:just )?(?:written|wrote|typed)\b.{0,60}\bwhat i (?:just )?(?:told|said|dictated)\b", re.I)
WHAT_WROTE = re.compile(r"\W*(?:(?:okay|ok|so|and|wait)\W+)*(?:what (?:did|have) you (?:write|written|wrote)|read (?:me )?(?:what you wrote|the (?:letter|text|poem|story|speech|essay)))(?: there| exactly| again| please| to me| so far)*\W*", re.I)
IN_THAT = re.compile(r"\W*(?:(?:okay|ok|no|and|now|actually|please|can you|make it|do it|write it|say it|put it|but)\W+)*(?:in|into) (\w+)(?: please| instead| then)*\W*", re.I)
AND_KEEP = re.compile(r"\b(?:and|then)\b[^.?!]{0,30}?\b(?:put|save|write|add|note|keep)\b[^.?!]{0,70}?\b(?:my notes?|notes|list|calendar)\b|\band (?:then )?remind me\b", re.I)
HOW_FAR = re.compile(r"\W*(?:(?:so|okay|ok|and|hey|well)\W+)*(?:how far (?:along )?(?:are|have) you(?: got(?:ten)?)?(?: with (?:it|that|this))?|are you (?:done|finished|ready|still (?:working|on it|busy))(?: yet| with (?:it|that)| on (?:it|that))*|is (?:it|that) (?:done|ready|finished)(?: yet)?|any progress(?: yet)?|how much longer(?: (?:will|does) (?:it|that) take)?)\W*", re.I)
MY_DAY = re.compile(r"\W*(?:(?:so|okay|ok|and|hey|arcon|tell me|wait)\W+)*(?:what (?:did i|have i) (?:even |actually |really )?(?:do|done|get done|gotten done|been doing|been up to|get up to)(?: all day)?(?: today| yesterday)?|(?:how was|recap|sum up|review|look back (?:at|on)|give me a (?:recap|summary|review) of) (?:my |the )?day(?: today| yesterday)?|what was (?:my day|today|yesterday) like|where did (?:my|the) day go)\W*", re.I)
THE_DESKTOP = re.compile(r"\W*(?:(?:please|can you|could you|now|just)\W+)*(?:show|go to|take me to|get me to|back to|let me see)(?: me)? (?:the|my) desktop(?: please| now)?\W*", re.I)
NO_DONT = re.compile(r"\W*(?:(?:oh|no|wait|hey|stop|please)\W+)*(?:no|don't|do not|wait|stop|not yet|don't send(?: it| that)?|cancel(?: it| that)?|take (?:it|that) back|undo(?: it| that)?|unsend(?: it| that)?)\W*", re.I)
ON_THE_TEXT = re.compile(r"\b(?:sum (?:it|this|that) up|summari[sz]e|in (?:one|two|a few) (?:lines?|sentences?|words)|explain (?:it|that|this)|that|this|it|he|she|they|the (?:text|article|page|story|author|writer))\b", re.I)
OTHER_VERSION = re.compile(r"\b(?:is there|do (?:i|we) have|have i got|where(?:'s| is)|find)\b.{0,12}?\b(?:an?|the|my|any)\b (?:(pdf|word|excel|powerpoint)(?: (?:version|copy|file|one))?|(?:version|copy) (?:in|as) (?:an? )?(pdf|word|excel|powerpoint)) (?:of|for) (?:the |my |our )?([\w' -]+?)\W*$", re.I)
MORE_MINUTES = re.compile(  # "five more minutes", "add 5 minutes", "ten minutes longer", "again in 20"
    r"\b(\d+(?:\.\d+)?) (?:more|extra|additional) (?:minutes?|mins?|seconds?|hours?)\b|\b(?:add|give (?:me|it)|another|extend\b.{0,20}\bby|snooze\b.{0,20}\bfor) (?:another )?(\d+(?:\.\d+)?)(?: more)? ?(?:minutes?|mins?|seconds?|hours?)\b"
    r"|\b(\d+(?:\.\d+)?) (?:minutes?|mins?|seconds?|hours?) (?:more|longer|extra)\b|\bagain in (\d+(?:\.\d+)?)\b", re.I)  # fmt: skip
THE_WATCH = re.compile(r"\W*(?:(?:and|so|hey|ok|okay|arcon|please|can you|now)\W+)*(?:(?P<start>start|begin|resume|continue)|(?P<stop>stop|pause|halt|end)|(?P<reset>reset|clear|zero)|(?P<lap>lap)|(?P<read>how(?:'s| is| about| long(?: has| is)?)|what(?:'s| is| does)|check|read|show(?: me)?|where(?:'s| is)))\b[\w' ]{0,24}?\bstop ?watch\b(?: (?:doing|at|now|say|been running|running|again|please|right now|on|time))*\W*", re.I)
WHEN = (  # what has to happen first, in plain words
    ("back", re.compile(r"\bwhen(?:ever)? (?:i'?m|i am|i get|i come|we'?re|we get) (?:\w+ )?back\b(?: (?:from|at|home|in)\b[\w' ]*)?", re.I)),
    ("opens", re.compile(r"\b(?:when(?:ever)?|once|as soon as|next time) i (?:open|start|launch) (?:up )?(?P<what>[\w.+' -]{2,30}?)(?=,|\.|$| (?:remind|tell|then|please)\b)", re.I)),
    ("closes", re.compile(r"\b(?:when(?:ever)?|once|as soon as) i (?:close|quit|leave) (?P<what>[\w.+' -]{2,30}?)(?=,|\.|$| (?:remind|tell|then|please)\b)", re.I)),
    ("song", re.compile(r"\b(?:when|once|after|as soon as) (?:this|the) (?:song|track|music) (?:is over|is done|ends?|stops?|finishes|is finished)\b|\bafter this (?:song|track)\b", re.I)),
    ("battery", re.compile(r"\b(?:when|once|as soon as|if) (?:the|my) battery\b[^.\d]*?(?P<level>\d{1,3})(?: ?(?:%|percent))?", re.I)),
    ("message", re.compile(r"\b(?:when|once|as soon as|if) (?P<what>\w+) (?:writes|texts|messages|replies|answers)\b(?: (?:me|back|to me))*", re.I)),
)


AFTER_SONG = next(words for after, words in WHEN if after == "song")
TIMER_ENDS = re.compile(r"\b(?:when|once|after|as soon as) (?:the |my |that )?(?P<what>(?:[\w-]+ ){0,2}?(?:timer|alarm)) (?:ends|is (?:over|done|up|finished|through)|goes off|rings|runs out|finishes|stops)\b", re.I)
WAKE_WITH = re.compile(r"\b(?:wake me|alarm|get me up)\b.*\b(?:with|to|and) (?:some |a |the |my )?(?:play(?:ing)? )?", re.I)
WAKE_TUNE = re.compile(r"\bwake me\b.*\bwith (?:some |a |the |my )?(?P<what>[\w' -]{2,40}?)(?: (?:music|songs?|playing))?\W*$", re.I)
DAY_PARTS = {"morning": ("05:00", "12:00"), "afternoon": ("12:00", "18:00"), "evening": ("18:00", "23:00")}


def woken_with(steps: list[Step], heard: str) -> list[Step]:
    """ "Wake me at 7 with some Coldplay": the music is for then, not for now."""
    alarm = next((s for s in steps if s.tool == "remind" and s.want.get("do") == "add" and s.want.get("time") and (s.want.get("kind") == "alarm" or re.search(r"\bwake\b", heard, re.I))), None)
    music = next((s for s in steps if s.tool == "music" and s.want.get("do") in ("play", "resume")), None)
    if alarm and not music and len(steps) == 1 and (tune := WAKE_TUNE.search(heard)) and not re.search(r"\b(?:me|you|them|reminder|voice|time)\b", tune["what"], re.I):
        news = re.search(r"\b(?:news|headlines|weather|forecast|calendar|briefing|plans?)\b", tune["what"], re.I)
        music = Step("music", {"do": "play", "title": tune["what"].strip()}, heard)
        alarm.want["what"] = "to wake up"
        steps = [alarm, music]
        if news:
            music.want = {"do": "play", "title": f"tell me the {tune['what'].strip()}"}
    if not alarm or not music or not WAKE_WITH.search(heard) or re.search(r"\bnow\b", heard, re.I):
        return steps
    title, artist = music.want.get("title") or "", music.want.get("artist") or ""
    command = f"play {title} by {artist}" if title and artist else f"play {title or artist or 'some music'}"
    if title.startswith("tell me the "):
        command = title
    if alarm.want.get("repeat") in (None, "", "no"):
        if alarm.want.get("date") and alarm.want["date"] > (date.today() + timedelta(days=1)).isoformat():
            return steps
        music.tool, music.want = "later", {"do": "plan", "time": alarm.want["time"], "command": command}
    else:
        music.tool, music.want = "routines", {"do": "make", "name": "Music to wake up", "steps": [command], "time": alarm.want["time"], "days": alarm.want.get("days") or []}
    return steps


def one_plan(steps: list[Step], heard: str) -> list[Step]:
    """What they have planned for a day is one answer: the calendar's list has the reminders in it."""
    listing = [s for s in steps if s.tool == "calendar" and s.want.get("do") == "list"]
    if listing and (part := re.search(r"\b(morning|afternoon|evening)\b", heard, re.I)) and not listing[0].want.get("time"):
        listing[0].want["time"], listing[0].want["end"] = DAY_PARTS[part[1].lower()]
    if len(steps) == 1 and steps[0].tool == "remind" and steps[0].want.get("do") == "list" and steps[0].want.get("date") and not re.search(r"\b(?:remind\w*|alarms?|timers?|wake|get up)\b", heard, re.I):
        return one_plan([Step("calendar", {"do": "list", "date": steps[0].want["date"]}, steps[0].wish)], heard)
    return [s for s in steps if not (listing and s.tool == "remind" and s.want.get("do") == "list")]


def timed(step: Step, heard: str):
    """What a plan waits for, found in the user's own words when the model left it out."""
    want = step.want
    if step.tool == "later" and want.get("do") in (None, "plan") and want.get("command") and (rings := TIMER_ENDS.search(heard)):
        want["do"], want["after"], want["what"] = "plan", "timer", rings["what"]
        return
    if step.tool != "later" or want.get("do") not in (None, "plan") or want.get("after") not in (None, "", "time") or want.get("minutes") or want.get("time"):
        return
    for after, words in WHEN:
        if found := words.search(heard):
            want["do"], want["after"] = "plan", after
            for key, value in found.groupdict().items():
                want[key] = int(value) if key == "level" else value.strip()
            if not want.get("command") and not want.get("say"):
                left = re.sub(r"\W*\b(?:but )?not (?:right )?now\b|\b(?:bring (?:it|that|this) up|remind me(?: to| of| about)?|tell me(?: to)?|let me know)\b", " ", heard[: found.start()] + heard[found.end() :], flags=re.I)
                want["say"] = re.sub(r"\s+", " ", re.sub(r"^\W*(?:i (?:need|have|want) to|i should|i must)\b", " ", left, flags=re.I)).strip(" ,.")
            return


FIRST_FIND = re.compile(
    r"\W*(?:(?:okay|ok|please|can you|could you|and|so|then|now|hey|arcon|i want you to|i need you to)\W+)*(?:research|look (?:into|up)|find (?:out|me)|find the (?:best|cheapest|top)|compare|figure out|work out|plan (?:me |a |an |my |our |the )|make me (?:a|an) [\w -]{0,30}\bplan)\b", re.I)
LEFT_OPEN = re.compile(r"\W*(?:(?:and|so|okay|ok)\W+)*(?:what(?:'s| is| do i have| have i got)?|(?:is there |did i leave )?anything)(?: else)?(?: did i| have i| i)? ?(?:leave|left|still|that is still|is still)? ?(?:open|unfinished|undone|to finish)\W*", re.I)
ALARM_FOR = re.compile(r"\b(?:get|wake|waking|getting) (?:me )?up\b.*\bset (?:an|the|my) alarm\b|\bset (?:an|the|my) alarm\b.*\b(?:get|wake) (?:me )?up\b", re.I | re.S)
STOPS_WORK = re.compile(r"\W*(?:please )?(?:stop|cancel|abort|forget|drop|call off|end)\b", re.I)
SHARPER = re.compile(r"(?:cheap|best|price|cost|lates|curre|today|tomor|next|this|week|on$|202\d|\d{1,2}(?:st|nd|rd|th)?$|janua|febru|march|april|may$|june|july|augus|septe|octob|novem|decem|monda|tuesd|wedne|thurs|frida|satur|sunda)", re.I)


def only_sharper(one: str, other: str) -> bool:
    """Whether the first search is the second one with only a day, a price or "cheapest" added."""
    a, b = ({w.rstrip("s")[:5] for w in re.findall(r"[a-z0-9]+", q.lower()) if w not in ("the", "a", "an", "to", "from", "for", "in", "of", "and", "is", "are", "on")} for q in (one, other))
    names = {w for w in b if not SHARPER.match(w)}
    return len(names) >= 2 and names == {w for w in a if not SHARPER.match(w)} and len(a) >= len(b) and one != other


ADD_TO_TEXT = re.compile(r"\W*(?:(?:oh|and|okay|ok|please|wait|also|can you|could you)\W+)*(?:add|mention|include) (?:(?:to|in) (?:it|there) )?that\b", re.I)
ALSO_THAT = re.compile(r"\W*(?:(?:oh|and|okay|ok|please|wait|also)\W+)*(?:add|also|mention|consider|remember|include|keep in mind) that\b", re.I)


def in_the_background() -> bool:
    import tasks

    return any(w.goal and w.aside for w in tasks.desk.running)


PRESSED = re.compile(r"\bpress (?:on )?(?:the )?(?!(?:enter|return|escape|esc|tab|space\w*|back ?space|delete|control|ctrl|alt|shift|windows|win|home|end|up|down|left|right|page|print|insert|caps|f\d+|any|a|it|this|that|play|pause)\b)(?P<what>[\w' ]{2,40}?)(?: (?:for me|button|please|now))*\W*$", re.I)


INTO = {"type", "click", "send", "keys", "enter", "erase", "undo", "paste", "ready"}  # what changes something inside a window
THE_BOX = re.compile(r"\b(?:in|into|to) (?:the |that |this )?(?P<box>(?:prompt|search|message|chat|text|comment|address|reply|title|subject|name|e-?mail) (?:box|field|bar|area))\b", re.I)


WHEN_IS_IT = re.compile(r"\b(?:when|what time|by when)\b(?=.*\?|.*$)(?:.*\b\d{1,2}(?::\d\d| ?[ap]\.?m\b))|\b\d{1,2}(?::\d\d| ?[ap]\.?m\b).*\b(?:when|what time)\b", re.I | re.S)
NO_PLAN = re.compile(r"\W*(?:(?:okay|ok|please|actually|hey|arcon|no|so|can you|could you)\W+)*(?:cancel|forget|drop|delete|remove|stop|never ?mind|skip)\b(?: about)?(?P<what> (?!(?:it|that|this|everything|all|them|both)\b).+)", re.I)


def plans_about(what: str) -> list[int]:
    """The numbers of the plans for later that these words are about, or none if they fit all or nothing."""
    import rough

    wanted = {w[:5] for w in re.findall(r"[a-z]{4,}", what.lower())} - {"plan", "plans", "about", "searc", "look", "looki", "later", "thing", "with", "that", "your", "remin"}
    plans = rough.book.of("after")
    fits = [n for n, e in enumerate(plans, 1) if wanted & {w[:5] for w in re.findall(r"[a-z]{4,}", f"{e.text} {e.do} {e.say} {e.what}".lower())}]
    return fits if wanted and (len(fits) < len(plans) or len(plans) == 1) else []


def app_named(app: str, heard: str) -> bool:
    """Whether they said this app's name, also the way it is often heard."""
    said = heard.lower()
    if app.lower().startswith("claude"):
        return bool(re.search(r"\b(?:claude|cloud|clod|claud)\b", said))
    return any(w in said for w in re.findall(r"\w{3,}", app.lower())) or app.lower() in said


def for_claude(steps: list[Step], heard: str) -> list[Step]:
    """ "Open Claude, start a new session in X and ask it to ..." is one step: opening is a part of it. "Open cloud" there is Claude too."""
    mine = [s for s in steps if s.tool == "claude"]
    if not mine:
        return steps
    steps = [s for s in steps if not (s.tool == "apps" and s.want.get("do") == "open" and all(re.fullmatch(r"(?:the )?(?:claude|cloud|clod|claud)(?: (?:app|code|desktop))?", str(n), re.I) for n in s.want.get("names") or ["x"]))]
    prompt = next((s for s in mine if s.want.get("do") == "prompt"), None)
    for opened in [s for s in mine if s.want.get("do") == "open"]:
        if prompt and (not prompt.want.get("project") or not opened.want.get("project") or prompt.want["project"].lower() == opened.want["project"].lower()):
            prompt.want |= {k: opened.want[k] for k in ("project", "new") if opened.want.get(k)}
            steps = [s for s in steps if s is not opened]
    if prompt:  # it is sent after their yes, never at once
        steps = [s for s in steps if not (s.tool == "claude" and s.want.get("do") in ("send", "status", "watch"))]
    return steps


ANSWERED = (
    ("rejected", re.compile(r"\b(?:rejected|turned (?:me )?down|declined|said no|not selected|didn't (?:select|take) me)\b", re.I)),
    ("offer", re.compile(r"\b(?:offer letter|offered me|made me an offer|got the job|selected me)\b", re.I)),
    ("interview", re.compile(r"\b(?:interview|hr (?:round|call)|technical round)\b", re.I)),
    ("test", re.compile(r"\b(?:assessment|assignment|coding (?:test|round|challenge)|aptitude|online test)\b", re.I)),
    ("next", re.compile(r"\b(?:shortlisted|next round|moved (?:me )?forward)\b", re.I)),
)

INVITES = re.compile(r"\W*(?:hey |arcon |so |okay |good news |guess what )*(?P<who>[\w&.]+(?: [A-Z][\w&.]+)?) (?:has |have )?(?:just )?(?:gave|given|scheduled|fixed|set up|sent|invited|wants)\b.{0,14}\b(?:me|my)\b.{0,8}\b(?:interview|assessment|coding test|assignment|online test)\b(?! (?:tips?|questions?|advice))", re.I)


def for_applications(steps: list[Step], heard: str) -> list[Step]:
    """"Wise gave me an interview on Tuesday at 3" is news about an application, not only a date for the calendar."""
    if len(steps) != 1 or steps[0].tool not in ("calendar", "talk", "apps", "notes", "remind", "job_applications") or steps[0].tool in ("calendar", "remind") and steps[0].want.get("do") not in ("add", None):
        return steps
    step = steps[0]
    if re.search(r"\bremind\b|\?|^\W*(?:what|when|who|which|how|did|has|have|is|are|do|does|can|could|will)\b", heard, re.I) or not (stage := next((name for name, pattern in ANSWERED if pattern.search(heard)), "")):
        return steps
    import applications

    said = f" {applications.plain(heard)} "
    company = next((n for n in applications.every_name() if len(applications.core(n)) > 2 and f" {applications.core(n)} " in said), "")
    if not company and (new := INVITES.match(heard)) and new["who"].lower() not in ("they", "he", "she", "you", "it", "somebody", "someone", "mom", "dad"):
        company = new["who"]  # one they never wrote down
    if not company:
        return steps
    want = {"do": "change", "company": company, "stage": stage}
    if step.tool == "job_applications" and step.want.get("do") == "change":
        return [Step(step.tool, step.want | {"stage": step.want.get("stage") or stage, "company": step.want.get("company") or company}, heard)]
    if step.want.get("date"):
        want["when"] = f"{step.want['date']} {step.want.get('time') or ''}".strip()
    return [Step("job_applications", want, heard)]


def mended(steps: list[Step], heard: str) -> list[Step]:
    """Small slips put right, most of which the PC's own model makes when the cloud is away."""
    for step in steps:
        if step.want.get("device") and not (phone.NAMED.search(phone.meant(heard)) or phone.PC_NAMED.search(heard)):
            del step.want["device"]  # a guess
        if step.tool == "browse" and not str(step.want.get("words") or "").strip() and step.want.get("site"):  # "open YouTube"
            step.tool, step.want = "apps", {"do": "open", "names": [step.want["site"]]}
    steps = for_applications(for_claude(steps, heard), heard)
    if len(steps) == 1 and steps[0].tool == "calculate" and WHEN_IS_IT.search(heard) and not re.search(r"\d:\d\d", str(steps[0].want.get("formula") or "")):
        steps = [Step("think", {"question": heard, "kind": "work_out"}, heard)]  # 1,105 minutes is no answer to "when does it arrive"
    if len(steps) == 1 and steps[0].tool == "later" and steps[0].want.get("do") in ("read", "clear") and (gone := NO_PLAN.match(heard)) and (which := plans_about(gone["what"])):
        steps = [Step("later", {"do": "drop", "which": which}, heard)]
    for step in [s for s in steps if s.tool == "window"]:
        if re.fullmatch(r"(?:my |the |this )?(?:pc|computer|laptop|desktop|phone|screen|windows?)", str(step.want.get("app") or ""), re.I):
            del step.want["app"]
        if step.want.get("do") in INTO and step.want.get("app") and not app_named(str(step.want["app"]), heard):
            del step.want["app"]  # a guess, and words must never go into a window they did not name
        if step.want.get("do") == "type" and not step.want.get("button") and (box := THE_BOX.search(heard)) and box[0].lower() not in str(step.want.get("text") or "").lower():
            step.want["button"] = box["box"]
        if step.want.get("do") in ("enter", "keys") and (pressed := PRESSED.search(heard)):  # a button, no key
            step.want |= {"do": "click", "button": pressed["what"].strip()}
        if step.want.get("do") == "close_tab" and re.search(r"\bwindow\b", heard, re.I) and not re.search(r"\btabs?\b", heard, re.I):
            step.tool, step.want = "apps", {"do": "close", "names": [step.want.get("app") or "this window"]}
    if OPEN_IT.fullmatch(heard) and (made := MADE.get(journal.last())):
        return [Step(made[0], {"do": made[1]}, heard)]
    if (watch := THE_WATCH.fullmatch(heard)) and not re.search(r"\bwhat(?:'s| is) an? ", heard, re.I):
        return [Step("handy", {"do": f"stopwatch_{watch.lastgroup}"}, heard)]
    if THE_VOLUME.fullmatch(heard):
        one = journal.one_program() if re.search(r"\b(?:it|that)\b", heard, re.I) else ""  # "how loud is Discord" - "is it muted"
        return [Step("music", {"do": "level"} | ({"app": one} if one else {}), heard)]
    if loud := HOW_LOUD.fullmatch(heard):
        return [Step("music", {"do": "level", "app": loud["app"] or loud["app2"] or loud["app3"]}, heard)]
    if any(s.tool == "search" for s in steps) and any(s.tool in KEEPS for s in steps) and AFTER_FINDING.search(heard):
        # What is to be noted is known only after the search, so this is one task, done in order.
        return [s for s in steps if s.tool not in ("search", "talk", *KEEPS)] + [Step("task", {"goal": heard.strip()}, heard)]
    if FIRST_FIND.match(heard) and AND_KEEP.search(heard) and all(s.tool in ("notes", "lists", "write", "talk") for s in steps):
        # The small model hears only the end of "research ... and put a plan in my notes".
        return [Step("task", {"goal": heard.strip()}, heard)]
    if len(steps) == 1 and steps[0].tool in ("notes", "lists", "talk", "write") and ALSO_THAT.match(heard) and in_the_background() and not re.search(r"\b(?:notes?|list|calendar)\b", heard, re.I):
        return [Step("work", {"do": "change", "what": heard}, heard)]
    for request, answer in journal.unheard(heard):  # "queue Fix You ... and that other one": the first is in the queue already
        for step in steps:
            title = str(step.want.get("title") or "").lower()
            if step.tool in ("spotify", "music") and title and title in request.lower():
                step.tool, step.want = "tell", {"text": answer}
    only_off = len(steps) == 1 and bool(off := CALLS_OFF.fullmatch(heard.strip())) and len(off["what"].split()) <= 7 and not off["why"]
    for step in [s for s in steps if s.tool == "task" and (only_off or STOPS_WORK.match(str(s.want.get("goal") or s.wish)))]:
        import tasks

        goal = str(step.want.get("goal") or step.wish)  # "stop planning the Coorg trip" is no task of its own
        going = [w for w in tasks.desk.running if w.goal]
        if works := tasks.desk.meant_by(goal) or (going if only_off and len(going) == 1 else []):  # "forget the rivers": the Ganges and the Nile
            step.tool, step.want = "work", {"do": "stop", "which": [w.id for w in works]}
        elif only_off or re.search(r"\b(?:planning|research\w*|task|search\w*|background|working)\b", goal, re.I):
            step.tool, step.want = "talk", {}
    looks = [s for s in steps if s.tool == "search"]
    for step in looks:  # "flights to Goa next Friday" and "cheapest flight to Goa on Friday 1 January" are one search
        if any(o is not step and o in steps and only_sharper(o.want.get("query") or "", step.want.get("query") or "") for o in looks):
            steps = [s for s in steps if s is not step]
    for step in steps:
        placed(step, heard)
        timed(step, heard)
        said = step.wish if len(steps) > 1 and step.wish else heard
        if step.tool == "search" and (paper := THEIR_PAPER.search(said) or THEIR_PAPER.search(heard)):
            step.instead = step.want.get("query") or heard
            step.tool, step.want = "document", {"do": "ask", "name": paper["n1"] or paper["n2"] or paper["n3"], "question": heard}
        if step.tool in ("search", "talk", "document") and len(steps) == 1 and (version := OTHER_VERSION.search(heard)) and (version[3] or file_talk):
            kind = next(g for g in (version[1], version[2]) if g).lower()
            step.tool, step.want = "files", {"do": "find", "name": (version[3] or "").strip() if version[3] and not re.fullmatch(r"(?:it|that|this)", version[3], re.I) else file_talk.get("name", ""), "kind": {"excel": "spreadsheet", "powerpoint": "slides"}.get(kind, kind)}
        if step.tool in ("search", "talk") and len(steps) == 1 and file_talk and time.time() - file_talk["at"] < 180 and journal.last().startswith("document") and MORE_OF_IT.search(heard):
            step.tool, step.want = "document", {"do": "ask", "question": heard} | ({"other": other[1]} if (other := re.search(r"\b(?:or|than|and|with) (?:the |my )?((?:[\w'-]+ ){0,3}[\w'-]+)\W*$", heard, re.I)) else {})
        if step.tool == "ask" and len(steps) == 1 and re.search(r"\btimer for for (?:minutes|hours)\b", heard, re.I):
            step.tool, step.want = "remind", {"do": "add", "kind": "timer", "minutes": 4}  # misheard "four"
        if step.tool == "settings" and step.want.get("do") == "sound_to" and not step.want.get("name") and (off := re.search(r"\b(unmute|mute)\b", f"{said} {heard}", re.I)):
            step.tool, step.want = "music", {"do": off[1].lower()}
        if step.tool == "settings" and step.want.get("do") == "screen_off" and re.search(r"\block\b", said, re.I) and not re.search(r"\b(screen|display|monitor)\b", said, re.I):
            step.tool, step.want = "pc", {"do": "lock"}  # a dark screen locks nothing
        if step.tool == "music" and step.want.get("do") in ("play", "resume") and not any(step.want.get(k) for k in ("title", "artist", "minutes")) and step.want.get("kind", "any") in ("any", "") and (mood := MOOD.search(said) or MOOD.search(heard)):
            step.want = {"do": "play", "kind": "playlist", "title": f"{(mood[1] or mood[2]).lower()} music"}
        if step.tool in ("talk", "search", "ask", "document", "earlier_talks") and len(steps) == 1 and journal.reading() and not re.search(r"\b(?:you|your|my|i|me)\b(?! (?:up|in))", heard, re.I) and (ON_THE_TEXT.search(heard) or step.tool == "ask"):
            step.tool, step.want = "read_aloud", {"do": "ask", "question": heard}
        if step.tool == "window" and step.want.get("do") in ("rewrite", "compose") and re.match(r"screen (?:change|copied|copy|back)\b", journal.last()) and not re.search(r"\b(?:window|typed?|wrote|mail|document|page)\b", heard, re.I):
            step.tool, step.want = "screen", {"do": "change", "question": heard}  # "make what I copied sound professional" - "shorter"
        if step.tool in ("window", "write", "screen") and step.want.get("do") in ("rewrite", "change", "compose") and journal.last().startswith("message") and not re.search(r"\b(?:window|clipboard|copied|document|file)\b", heard, re.I):
            step.tool, step.want = "message", {"do": "change", "how": heard}  # the message that waits in WhatsApp
        if step.tool in ("translate", "talk", "write") and len(steps) == 1 and journal.last().startswith("message") and (other := IN_THAT.fullmatch(heard)) and LANGUAGE.search(other[1]):
            step.tool, step.want = "message", {"do": "change", "how": heard, "language": LANGUAGE.search(other[1])[1].capitalize()}  # "text her that I'll call" - "in Telugu please"
        if step.tool == "write" and step.want.get("do") == "new" and TELL_A_STORY.search(heard) and not re.search(r"\b(?:write|file|document|notes?|save|pdf|word)\b", heard, re.I):
            step.want = {k: v for k, v in step.want.items() if k not in ("format", "place")} | {"aloud": True}
        if step.tool == "remind" and step.want.get("do") == "add" and step.want.get("kind", "reminder") == "reminder" and not (step.want.get("what") or "").strip() and (task := REMIND_TO.search(said) or (REMIND_TO.search(heard) if len(REMIND_TO.findall(heard)) == 1 else None)):
            step.want["what"] = task[1].strip()  # the small model sometimes leaves it out
        if step.tool == "remind" and step.want.get("do") == "add" and step.want.get("kind", "reminder") == "reminder" and not (step.want.get("what") or "").strip() and len(steps) == 1:
            parts = [p.strip() for p in re.split(r"[,:;.!]+", heard)]  # "and one more for the same time, pay the electricity bill"
            parts = [p for p in parts if set(re.findall(r"[a-z']+", p.lower())) - ONLY_WHEN]
            if len(parts) == 1 and re.match(r"(?:to )?(?!what|when|how|why|who|is|are|did|do i|can|remind|set|make|add|one|another|and|at|on|in|for)[a-z']+ \w", parts[0], re.I):
                step.want["what"] = re.sub(r"^to ", "", parts[0], flags=re.I)
        if len(steps) == 1 and (gone := FORGET_TALK.fullmatch(heard)) and not (step.tool == "earlier_talks" and step.want.get("do") == "forget"):  # else it would only be claimed
            step.tool, step.want = "earlier_talks", {"do": "forget", "words": gone["what"]}
        if len(steps) == 1 and step.tool in ("window", "talk", "screen", "apps") and LEFT_OPEN.fullmatch(heard) and (journal.lately("later") or re.search(r"\b(?:leave|left|unfinished|undone|finish)\b", heard, re.I)):
            step.tool, step.want = "later", {"do": "read"}  # what they put off, not the windows
        if len(steps) == 1 and step.tool in ("notes", "lists", "talk", "search") and ADD_TO_TEXT.match(heard) and journal.kept_last() == "write" and not re.search(r"\b(?:notes?|list|calendar|memory)\b", heard, re.I):
            step.tool, step.want = "write", {"do": "change", "what": heard}  # it belongs in the text written before, also after another question
        if len(steps) == 1 and step.tool in ("notes", "lists") and step.want.get("do") == "undo" and journal.kept_last() == "write" and not re.search(r"\b(?:notes?|list)\b", heard, re.I):
            step.tool, step.want = "write", {"do": "earlier"}  # the text was the last thing that was changed
        if step.tool == "screen" and step.want.get("do") == "screen" and THIS_FILE.search(heard):  # all of it, not only what is in view
            step.tool, step.want = "document", {"do": "ask", "question": heard, "this": True}
        if step.tool == "notes" and step.want.get("do") in ("change", "add", "edit", "update"):  # there is no such thing for a note
            if journal.lately("write"):
                step.tool, step.want = "write", {"do": "change", "what": said}
            else:
                step.tool, step.want = "ask", {"question": "What should I add that to?"}
        if journal.last().startswith("write") and len(steps) == 1 and step.tool != "write":
            if GOES_ON.fullmatch(heard):
                step.tool, step.want = "write", {"do": "continue", "what": heard}
            elif ABOUT_CODE.search(heard) and step.tool in ("screen", "document", "talk", "files", "repos", "read_aloud", "window", "notes", "search"):
                step.tool, step.want = "write", {"do": "explain", "what": heard}
        if journal.last().startswith("write") and len(steps) == 1:  # the text that was just written, not the window in front
            if step.tool == "window" and step.want.get("do") == "read_back" or step.tool in ("notes", "talk", "screen", "read_aloud", "files", "earlier_talks") and WHAT_WROTE.fullmatch(heard):
                step.tool, step.want = "write", {"do": "read"}
            elif step.tool == "screen" and step.want.get("do") == "copy":
                step.tool, step.want = "write", {"do": "copy"}
            elif step.tool in ("window", "message", "notes", "talk", "write", "screen") and re.fullmatch(r"\W*(?:(?:okay|ok|now|please|and|just|then)\W+)*(?:send|mail|e-?mail) (?:it|that|this)(?: off| now| please)?\W*", heard, re.I):
                step.tool, step.want = "tell", {"text": "I've only saved it so far. I can put it into a WhatsApp message, or copy it so that you can paste it into a mail. Which one?"}
        if step.tool == "research" and step.want.get("do") == "start" and AND_KEEP.search(heard) and not any(s.tool in ("remind", "calendar") for s in steps):  # a report alone would forget the rest
            steps = [Step("task", {"goal": heard, "title": str(step.want.get("topic") or "")}, heard), *(s for s in steps if s.tool not in ("research", "task", "notes", "lists", "write"))]
            break
        if step.tool in ("talk", "ask", "work") and step.want.get("do") in (None, "change", "result") and len(steps) == 1 and not playing() and HOW_FAR.fullmatch(heard):
            step.tool, step.want = "work", {"do": "status"}
        if step.tool == "work" and step.want.get("do") in ("status", "result", None) and TO_ADD.match(heard) and not re.search(r"\b(?:results?|findings|what you (?:found|have)|status|progress)\b", heard, re.I):
            step.want = {"do": "change", "what": heard} | ({"which": step.want["which"]} if step.want.get("which") else {})
        if step.tool == "remind" and step.want.get("do") == "add" and len(steps) == 1 and (alarm := AN_ALARM.fullmatch(heard)):
            hour, minute, half = int(alarm["h"]), int(alarm["m"] or 0), (alarm["half"] or "").lower()[:1]
            if hour < 24 and minute < 60:
                evening = half == "p" or not half and re.search(r"\b(?:tonight|evening|afternoon)\b", heard, re.I)
                step.want = {k: v for k, v in step.want.items() if k in ("date", "repeat", "days", "until") and (k != "date" or re.search(r"\btomorrow\b", heard, re.I))} | {"do": "add", "kind": "alarm", "time": f"{hour % 12 + 12 if evening and hour <= 12 else 0 if half == 'a' and hour == 12 else hour:02}:{minute:02}"}
        if len(steps) == 1 and step.tool in ("talk", "ask", "arcon", "settings") and TALK_LESS.fullmatch(heard) and not playing():
            step.tool, step.want = "tell", {"text": "Okay, I'll keep it short."}
        if len(steps) == 1 and step.tool in ("talk", "ask", "arcon") and SAY_NOTHING.fullmatch(heard):
            step.tool, step.want = "tell", {"text": "Okay."}
        if step.tool in ("talk", "ask", "settings") and len(steps) == 1 and SPEAK_NORMALLY.fullmatch(heard):
            step.tool, step.want = "arcon", {"do": "normal_speed"}
        if len(steps) == 1 and step.tool in ("remind", "talk", "ask") and (rings := TIMER_ENDS.search(heard)) and not re.search(r"\b(?:remind|tell me (?:to|that)|what happens|how (?:do|will|can))\b", heard, re.I):
            left = " ".join(f"{heard[: rings.start()]} {heard[rings.end() :]}".split()).strip(" ,.!?")
            left = re.sub(r"^(?:(?:please|can you|could you|then|and|okay|ok|so)\W+)+", "", left, flags=re.I)
            if TO_DO_THEN.match(left):  # "when the pasta timer ends play some jazz"
                step.tool, step.want = "later", {"do": "plan", "command": left, "after": "timer", "what": rings["what"]}
        if step.tool == "arcon" and step.want.get("do") == "normal_speed" and re.match(r"(?:music|phone) (?:quieter|louder|volume)", journal.last()) and not re.search(r"\b(?:speed|slow\w*|fast\w*|pace)\b", heard, re.I) and (was := journal.normal(loud := "phone's volume" if journal.turned() == "phone's volume" else "volume", heard)) is not None:
            step.tool, step.want = "music", {"do": "volume", "level": was} | ({"device": "phone"} if loud != "volume" else {})  # "speak more quietly" - "okay, speak normally again"
        if len(steps) == 1 and journal.last().startswith("translate") and SAY_SLOWER.fullmatch(heard):
            step.tool, step.want = "translate", {"do": "again", "text": heard, "to": "", "slowly": True}
        if step.tool in ("talk", "ask") and len(steps) == 1 and (gone := THROW_AWAY.fullmatch(heard)):
            step.tool, step.want = "tidy_files", {"do": "delete", "names": [gone[1]], "which": "named"}
        if len(steps) == 1 and step.tool in ("talk", "window") and journal.last_line().startswith("window desktop: Here") and UNDO_THAT.fullmatch(heard):
            step.tool, step.want = "window", {"do": "windows_back"}
        if step.tool in ("screen", "window", "notifications", "earlier_talks", "message", "notes", "read_aloud") and len(steps) == 1 and time.time() - interpret.ended < 900 and re.search(r"\bwhat did (?:she|he|they|the \w+) (?:just )?say\b|\bdid (?:she|he|they) (?:say|mention)\b", heard, re.I):
            step.tool, step.want = "talk", {"about": f"They ask about what the other person said while you were interpreting, which is in the talk above: {heard}"}
        if step.tool in ("files", "apps", "talk") and THE_DESKTOP.fullmatch(heard):
            step.tool, step.want = "window", {"do": "desktop"}
        if step.tool in ("talk", "window") and len(steps) == 1 and NO_DONT.fullmatch(heard) and re.match(r"window (?:send|click: Clicked Send|press_button: Sent)|message sent\b", journal.last_line()):
            step.tool, step.want = "tell", {"text": "It's sent already, I can't take it back."}
        if step.tool == "music" and step.want.get("do") == "earlier" and (step.want.get("seconds") or re.search(r"\brewind\b", heard, re.I)):
            step.want = {"do": "jump", "seconds": -abs(float(step.want.get("seconds") or 15))}
        if step.tool in ("lists", "notes") and step.want.get("do") == "undo" and journal.last().startswith("remind add"):
            step.tool, step.want = "remind", {"do": "remove", "newest": True}
        if step.tool in ("music", "talk") and FROM_THE_START.fullmatch(heard) and (step.tool == "music" or journal.last().startswith(("music", "spotify"))):
            step.tool, step.want = "music", {"do": "restart"}
        if step.tool == "music" and step.want.get("do") in ("louder", "quieter", "mute", "unmute", "volume", "level") and not step.want.get("app") and re.search(r"\b(it|that)\b", said, re.I) and not re.search(r"\b(volume|sound|music|song|pc|everything|spotify)\b", said, re.I) and (one := journal.one_program()):
            step.want["app"] = one  # "how loud is Discord?" - "turn it down a bit"
        if step.tool == "music" and step.want.get("do") == "play" and (step.want.get("title") or step.want.get("query")) and re.match(r"\W*(?:(?:oh|okay|yes|yeah)\W+)*(?:and|also|plus|then|after that)\b", heard, re.I) and re.match(r"spotify queue|queue\b|.{0,200}\bto the queue\b", journal.last(), re.I) and not re.search(r"\b(?:play|now|instead|right away|put on)\b", heard, re.I):
            step.tool, step.want = "spotify", {"do": "queue", "title": step.want.get("title") or step.want["query"], "artist": step.want.get("artist") or ""}  # "queue Fix You" - "and Yellow too"
        if step.tool == "talk" and len(steps) == 1 and re.search(r"\b(?:play|make) (?:it|this|that|the (?:song|music)) (?:\w+ )?(?:slower|faster)\b|\b(?:slow|speed) (?:the|this|that) (?:song|music) (?:down|up)\b", said, re.I):
            step.tool, step.want = "music", {"do": "play"}  # and the next lines say that this cannot be done
        if step.tool == "music" and re.search(r"\b(slower|faster|slow it down|speed it up|half speed|double speed)\b", said, re.I) and not re.search(r"\b(song|something|music|one)s? (that|which)|\ba (slower|faster)\b", said, re.I):
            step.tool, step.want = "talk", {"about": "They want the music played slower or faster. Spotify can't change the speed of a song. Say so, and offer to put on calmer or livelier music instead."}
        if step.tool == "files" and step.want.get("do") == "find" and step.want.get("name") and re.search(r"\b(?:what(?:'s| is) (?:in|inside) (?:it|that|there)|what (?:does|do) (?:it|that|they) say|and (?:sum it up|summari[sz]e it|read it))\b", heard, re.I) and not any(s.tool == "document" for s in steps):
            step.tool, step.want = "document", {"do": "ask", "name": step.want["name"], "question": heard}
        if step.tool in ("message", "talk") and (call := A_CALL.fullmatch(step.wish if len(steps) > 1 and step.wish else heard)) and (step.tool == "message" or len(call["who"].split()) < 4):
            step.tool, step.want = "phone", {"do": "call", "name": call["who"].strip()}
        if playing():
            if step.tool in ("task", "work", "research") or step.tool in ("search", "ask") and len(heard.split()) < 9 and not re.search(r"\b(search|look up|google|find out)\b", heard, re.I):
                step.tool, step.want = "talk", {}
            if step.tool == "talk":
                play["at"] = time.time()
        if step.tool in ("task", "search", "research") and CALLED_OFF.fullmatch(heard):
            step.tool, step.want = "talk", {"about": "They want to call something off, but nothing is running or waiting that could be cancelled. Say so."}
        if step.want.get("do") in ("volume", "brightness") and not any(step.want.get(k) for k in ("level", "by")) and (level := re.search(r"\b(?:volume|sound|it|that|music|brightness|screen|light)\b[^.\d]{0,14}?\b(?:to |at )?(\d{1,3})\b(?! ?(?:st|nd|rd|th|am|pm|min|sec|hour|:))", said, re.I)):
            step.want["level"] = min(int(level[1]), 100)
        if (step.tool, step.want.get("do")) in (("settings", "sound_to"), ("pc", "brightness"), ("pc", "brighter"), ("pc", "dimmer")) and phone.ANY.search(phone.meant(heard)) and not re.search(r"\b(?:bright\w*|dim\w*|screens?|light)\b", heard, re.I):
            here = phone.ANY.search(step.wish), phone.PC_NAMED.search(step.wish)  # "my phone at 30 and the laptop at 60"
            if bool(here[0]) != bool(here[1]) and re.search(r"\b(?:silent|silence|mute|quiet)\b", step.wish, re.I):
                step.tool, step.want = "music", {"do": "mute", "device": "phone" if here[0] else "pc"}
            elif bool(here[0]) != bool(here[1]) and (level := re.search(r"\b(\d{1,3})\b", calc.digits(step.wish))):
                step.tool, step.want = "music", {"do": "volume", "level": min(int(level[1]), 100), "device": "phone" if here[0] else "pc"}
        if len(steps) == 1 and step.tool in ("talk", "ask") and HARD_TO_HEAR.fullmatch(heard):
            step.tool, step.want = "music", {"do": "louder"}
        if step.tool == "settings" and step.want.get("do") == "sound_to" and (level := TO_LEVEL.search(said) or TO_LEVEL.search(heard)) and not step.want.get("name"):
            step.tool, step.want = "music", {"do": "volume", "level": min(int(level[1]), 100)}
        if step.tool == "window" and step.want.get("do") == "type" and re.search(r"\bcopy\b", said, re.I) and not re.search(r"\b(type|write|paste|put|enter|insert)\b", said, re.I):
            step.tool, step.want = "screen", {"do": "copy"}  # into the clipboard, not into their window
        if step.tool == "window" and step.want.get("do") == "type" and WHAT_I_SAID.search(heard):
            step.want |= {"text": "what I said before", "instead": bool(re.search(r"\b(?:remove|replace|delete|clear|erase|instead|wipe)\b", heard, re.I))}
        if step.tool == "screen" and COMPARE_TYPED.search(heard):
            step.tool, step.want = "window", {"do": "read_back", "app": "Notepad" if re.search(r"\bnote ?pad\b", heard, re.I) else ""}
        if step.tool == "notes" and step.want.get("do") == "last" and re.search(r"\bnote ?pad\b", heard, re.I):
            step.tool, step.want = "window", {"do": "read_back", "app": "Notepad"}
        if step.tool == "window" and step.want.get("do") == "read_back" and not re.search(r"\b(wr[io]te|written|typed?|dictated?|read|say|says|said|there|text)\b", said, re.I) or step.tool in ("talk", "ask", "search") and ON_SCREEN.search(said):
            step.tool, step.want = "screen", {"do": "screen", "question": heard}
        if step.tool == "apps" and step.want.get("do") == "end" and not re.search(r"\b(?:end|kill|quit|exit|force|complete\w*|full\w*|really|background|processe?s?|task manager)\b", heard, re.I):
            step.want["do"] = "close"
        if step.tool in ("search", "talk") and len(steps) == 1 and _city and (place := WEATHER_IN.search(heard)) and _city.split(",")[0].lower() != place[1].lower() and (near := closest(place[1], [_city.split(",")[0]])) and near[0][0] >= 0.8:
            step.tool, step.want = "weather", {}  # "the whether in high the rabbit"
        if step.tool == "calendar" and step.want.get("do") in ("list", "free") and re.match(r"\W*(?:(?:please|can you|could you|ok|okay|and|now)\W+)*(?:cancel|clear|delete|remove|drop)\b", said, re.I):
            step.want["do"] = "cancel"
        if BACK.search(heard):
            if len(steps) == 1 and (step.tool in ("talk", "ask") or step.tool == "settings" and (step.want.get("do") == "sound_to" and not step.want.get("name") or step.want.get("do") == "page") or step.tool in ("settings", "apps", "window", "screen", "pc") and (re.search(r"\bvolume\b", heard, re.I) or phone.ANY.search(heard) and journal.turned() == "phone's volume")) and (last := journal.turned()):
                step.tool, step.want = ("pc", {"do": "brightness"}) if last.endswith("brightness") else ("music", {"do": "volume"})
            what = "brightness" if step.tool == "pc" and step.want.get("do") in ("brightness", "brighter", "dimmer") else "volume" if step.tool == "music" and step.want.get("do") in ("volume", "louder", "quieter") and not step.want.get("app") else ""
            on_phone = bool(what) and journal.turned() == f"phone's {what}"
            if what and (was := journal.normal(f"phone's {what}" if on_phone else what, heard)) is not None:
                step.want = {"do": what, "level": was} | ({"device": "phone"} if on_phone else {"device": "pc"} if what == "volume" else {})
    if reminder_words.IS_SET.search(heard) and any(s.tool == "remind" and s.want.get("do") == "list" for s in steps):
        steps = [s for s in steps if s.tool != "talk"]  # the list is the answer
    if STOP_THEM.fullmatch(heard) and any(s.tool == "remind" for s in steps):  # "stop all of them", the timers
        those = [s for s in steps if s.tool == "remind" and s.want.get("do") in ("pause", "remove")]
        if held := [s for s in those if s.want["do"] == "pause"]:
            steps = held if len(those) > len(held) else those
            for step in steps:
                step.want["do"] = "remove"
    if len(steps) > 1 and len(heard.split()) < 4 and re.match(r"\W*(?:stop|pause)\b", heard, re.I) and any(s.tool != "music" for s in steps):  # "stop it" is one thing: the stopwatch they talk about, not the music as well
        steps = [s for s in steps if s.tool != "music"]
    clears = [s for s in steps if s.tool == "lists" and s.want.get("do") == "clear" and not s.want.get("keep")]
    if len(clears) > 1:  # "delete my movies and books lists" is one question, not two
        clears[0].want["lists"] = [s.want.get("list", "to-do") for s in clears]
        steps = [s for s in steps if s not in clears[1:]]
    if newest := next((s for s in steps if s.want.get("newest")), None):
        steps = [newest]  # one thing is undone, not a second one as well
    for step in steps:
        if step.tool == "message" and step.want.get("do") in ("change", "draft") and (to := re.fullmatch(r"\W*(?:(?:no|wait|actually|oh|sorry|okay)\W+)*(?:(?:make|send|address|write) (?:it|that) |that's |it's )?(?:to|for) (?:my \w+ )?([\w']+)(?: instead| please)?\W*", heard, re.I)) and journal.last().startswith("message"):
            step.want = {"do": "change", "to": to[1][:1].upper() + to[1][1:], "how": ""}  # the same text for somebody else
        if step.tool == "screen" and step.want.get("do") == "change" and not step.want.get("question"):
            step.want["question"] = heard
    if len(steps) > 1 and not re.search(r"\b(?:how|still|status|doing|far|done|ready|progress|finish\w*|work\w*|stop|cancel|result|find|found|change|also|instead)\b", heard, re.I):  # they asked that before
        steps = [s for s in steps if s.tool != "work" or s.want.get("do") not in ("status", "result", "change")] or steps
    adding = [s for s in steps if s.tool == "remind" and s.want.get("do") == "add"]
    if ALARM_FOR.search(heard) and adding and not any(s.want.get("kind") in ("alarm", "timer") for s in adding):  # "when should I get up, and set an alarm for that"
        early = [s for s in adding if "03:00" <= str(s.want.get("time") or "") < "12:00"]
        if len(early) == 1:
            early[0].want |= {"kind": "alarm", "what": "wake up"}
    if ALARM_FOR.search(heard) and not any(s.tool == "remind" and (s.want.get("kind") == "alarm" or s.want.get("do") in ("change", "remove", "list")) or s.tool == "ask" for s in steps):
        steps = [*steps, Step("ask", {"question": "For what time should I set the alarm?"}, heard)]  # it was left out
    if any(s.want.get("kind") == "alarm" and s.want.get("time") for s in adding):  # "when should I get up, and set an alarm for that": one answer, not two
        steps = [s for s in steps if s.tool != "talk" or not re.search(r"\b(?:when|what time)\b.*\b(?:get up|wake up|getting up|waking up|alarm)\b", s.wish or str(s.want.get("about", "")), re.I)]
    for step in steps:
        if step.wish.startswith("the part of the newest message"):  # it copied the form
            step.wish = heard
        if step.tool == "remind" and step.want.get("do") == "list" and (only := re.search(r"\b(timer|alarm)s?\b|\b(?:get|wake|waking|getting) (?:me )?up\b", heard, re.I)) and not re.search(r"\breminders?\b", heard, re.I):
            step.want["kind"] = (only[1] or "alarm").lower()  # "what timers do I have"
        if step.tool == "remind" and step.want.get("do") == "list" and not step.want.get("date") and len(days := dates_in(heard)) == 1:
            step.want["date"] = days[0].isoformat()
        if step.tool == "music" and re.search(r"\b(?:pause|resume|continue|hold|stop)\b.{0,30}\btimers?\b", heard, re.I):
            step.tool, step.want = "remind", {"do": "resume" if re.search(r"\b(?:resume|continue)\b", heard, re.I) else "remove" if re.search(r"\bstop\b", heard, re.I) else "pause"}
        if step.tool == "remind" and step.want.get("do") in ("snooze", "change") and (more := MORE_MINUTES.search(reminder_words.digits(heard))):
            minutes = float(next(g for g in more.groups() if g)) * (60 if re.search(r"\bhours?\b", more[0], re.I) else 1 / 60 if re.search(r"\bseconds?\b", more[0], re.I) else 1)
            if step.want["do"] == "snooze":
                step.want["minutes"] = minutes
            elif step.want.get("kind") == "timer" or re.search(r"\btimer\b", heard, re.I):  # "add five minutes": to what is left
                step.want = {k: v for k, v in step.want.items() if k not in ("minutes", "time", "date")} | {"later": minutes}
        elif step.tool == "remind" and step.want.get("do") == "snooze" and not re.search(r"\d|\b(?:half|quarter|hour|minutes?|couple|few|while)\b", reminder_words.digits(heard), re.I):
            step.want.pop("minutes", None)  # they named no time: the usual ten minutes
        if step.tool == "music" and step.want.get("do") in ("pause", "next", "mute") and len(steps) == 1 and AFTER_SONG.search(heard):
            step.tool, step.want = "later", {"do": "plan", "after": "song", "command": {"pause": "pause the music", "mute": "mute the sound"}.get(step.want["do"], "play the next song")}
        if step.tool == "later" and step.want.get("do") == "change" and (more := MORE_MINUTES.search(reminder_words.digits(heard))):
            step.want["longer"] = float(next(g for g in more.groups() if g)) * (60 if re.search(r"\bhours?\b", more[0], re.I) else 1 / 60 if re.search(r"\bseconds?\b", more[0], re.I) else 1)
        if step in adding and (step.want.get("kind") == "timer" or re.search(r"\btimer\b", said, re.I)) and not step.want.get("later"):
            words = heard if len(adding) == 1 else step.wish
            if re.search(r"\btimer\b", heard, re.I) and (length := reminder_words.seconds_in(words)):  # "10 seconds" is not "at 0:10"
                step.want = {k: v for k, v in step.want.items() if k not in ("time", "date")} | {"kind": "timer", "minutes": length / 60}
        if step.tool == "remind" and step.want.get("kind") == "timer" and re.fullmatch(r"\W*(?:for )?(?:[\w.]+[ -]){1,4}(?:seconds?|minutes?|hours?|min|mins)(?: timer)?\W*", str(step.want.get("what", "")), re.I):
            step.want["what"] = ""  # that is its length, not its name
        if step.tool == "remind" and step.want.get("minutes") and re.search(r"\bfor for (?:minutes|hours)\b", heard, re.I):
            step.want["minutes"] = 4 * (60 if re.search(r"\bfor for hours\b", heard, re.I) else 1)  # misheard "four"
        if step in adding and len(adding) == 1 and step.want.get("minutes") and not step.want.get("time") and step.want.get("kind") != "timer":
            if clock := clock_of(heard, datetime.now()):  # "at 6 tomorrow" is not "in 360 minutes"
                step.want.pop("minutes")
                step.want |= clock
        if step.tool == "handy" and step.want.get("do") == "days" and LENGTH_OF.search(heard):
            step.tool, step.want = "talk", {}  # "how many days are there in a leap year" is not about a date
        if step.tool == "handy" and step.want.get("do") == "choose" and re.search(r"\b(should|better|best|recommend|would you)\b", heard, re.I) and not re.search(r"\b(random\w*|surprise|toss|chance|luck)\b", heard, re.I):
            step.tool, step.want = "talk", {"about": step.wish or heard}  # that asks for a reason, not for luck
        if step.tool == "notes" and step.want.get("do") == "write" and COMPOSED.match(heard):
            step.tool, step.want = "write", {"do": "new", "what": heard, "format": "note"}  # they want it written, not the request noted down
        if step.tool == "search" and (inside := IN_FILE.search(heard)):
            step.tool, step.want = "document", {"do": "ask", "question": heard, "name": inside["name"]}
        if step in adding and step.want.get("until") and not re.search(r"\b(until|till|til|to|through|for|end|ends|weeks?|days?|months?|only (?:this|next|for)|next)\b", re.sub(r"\bto \w+|\bweekdays?\b", "", heard, flags=re.I), re.I):
            step.want.pop("until")  # nobody said when it ends
        if step.tool == "apps" and step.want.get("do") in ("open", "close", "end") and not step.want.get("names"):
            if match := OPENING.search(step.wish) or OPENING.search(heard):
                step.want["names"] = [n for n in re.split(r",| and ", match["what"].strip()) if n.strip()]
            elif step.wish:
                step.want["names"] = [step.wish]
    return steps


def read(message: dict) -> list[Step]:
    """The steps in an answer, with everything the model left empty taken out."""
    steps = []
    for call in message.get("tool_calls") or []:
        try:
            want = json.loads(call["function"]["arguments"] or "{}")
        except ValueError:
            logger.warning(f"Not a step: {call['function']}")
            continue
        want = {k: v for k, v in want.items() if v not in ("", None, [], {})} if isinstance(want, dict) else {}
        step = checked(Step(call["function"]["name"], want, str(want.pop("wish", ""))))
        placed(step, step.wish)
        if step not in steps:
            steps.append(step)
    return steps


def conversation(turns: list[tuple[str, str]], most: int = 12) -> str:
    return "\n".join(f"{'User' if role == 'user' else 'ARCON'}: {' '.join(text.split())[:500]}" for role, text in turns[-most:])


class Slow:
    """Which model was late a moment ago, so that nobody waits for it again right away."""

    until = 0.0

    def now(self) -> bool:
        return time.monotonic() < self.until

    def was(self, late: bool):
        if late and not self.now():
            logger.info("The cloud is slow, so the others are asked sooner for some minutes")
        self.until = time.monotonic() + SLOW_FOR if late else 0.0


slow = Slow()
SECOND = os.environ.get("ARCON_CLOUD_SPARE", "nvidia/nemotron-3-ultra-550b-a55b")  # as good as the first at this, with an allowance of its own


async def _either(messages: list[dict], those: list[dict], patience: float, until: float = 0) -> dict:
    """The cloud's answer; when that is late or away, the second model's there; and only then the small one's on the PC, which is wrong
    more often. Never later than patience, and only one answer counts."""
    began = time.monotonic()
    end = began + patience
    first = asyncio.ensure_future(ask(messages, those, patience))
    clouds, here = [first], None
    after, best = (HERE_SOON, CLOUD_SOON) if slow.now() else (HERE_AFTER, CLOUD_UNTIL)
    best = began + min(until or best, patience)
    try:
        await asyncio.wait([first], timeout=after)
        if first.done() and not first.exception():
            slow.was(False)
            return first.result()
        clouds.append(asyncio.ensure_future(ask(messages, those, max(end - time.monotonic(), 0.5), model=SECOND)))
        if not lookup.busy():
            here = asyncio.ensure_future(ask_here(messages, those))
        right = lambda one: one.done() and not one.exception() and one.result().get("tool_calls")
        while (now := time.monotonic()) < end:
            chosen = next(filter(right, clouds), None)
            if not chosen and here and right(here) and (now >= best or all(one.done() for one in clouds)):
                chosen = here
            if chosen:
                slow.was(chosen is not first)
                logger.info(f"Read by {'the small model on the PC' if chosen is here else 'the first model' if chosen is first else 'the second model'}")
                return chosen.result()
            if not (left := [one for one in (*clouds, here) if one and not one.done()]):
                break
            await asyncio.wait(left, timeout=(best if now < best else end) - now, return_when=asyncio.FIRST_COMPLETED)
        slow.was(True)
        raise first.exception() if first.done() and first.exception() else TimeoutError("no steps in time")
    finally:
        for one in filter(None, (*clouds, here)):
            one.cancel()
            one.add_done_callback(lambda job: job.cancelled() or job.exception())


POINTS_BACK = re.compile(r"\b(that|this|it|then|them|those|these|there|before|after|by then|same (?:day|time|place))\b", re.I)
HOW_LONG = re.compile(r"\bhow (?:many|much|long)\b", re.I)
TO_KEEP = re.compile(r"\b(remind|reminders?|calendar|schedule|appointments?|events?|block|alarms?|count(?:down)?|days? (?:left|until)|how (?:long|many days))\b", re.I)
ALONE = """\
You get what an assistant read to the user, and a message that points back at it with a word like "that", "it" or "then".
Reply as JSON: {"about": what the message points at in two to six words, like a title, "date": which of the dates listed it means, copied exactly, or "", "time": which of the times listed it begins at, copied exactly, or ""}
If something has to be done by a day ("confirm by Friday"), the date is that day and not the day of the event."""
DATES = re.compile(rf"\b(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<m>{reminder_words.MONTH})|(?P<m2>{reminder_words.MONTH})(?: the)? (?P<d2>\d{{1,2}})(?:st|nd|rd|th)?)\b,?(?: (?P<y>20\d\d))?|\b(?P<iso>20\d\d-\d\d-\d\d)\b", re.I)
CLOCKS = re.compile(r"\b(\d{1,2})(?::(\d\d))? ?(a|p)\.?m\b|\b(\d{1,2}):(\d\d)\b", re.I)


WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def dates_in(text: str) -> list[date]:
    """The dates in a text, each once; without a year it is the next one. A weekday is the coming one."""
    today, found = date.today(), []
    for m in re.finditer(rf"\b(?:(today|tonight)|(tomorrow)|({'|'.join(WEEKDAYS)}))\b(?!,? \d)", text, re.I):
        found.append(today + timedelta(days=0 if m[1] else 1 if m[2] else (WEEKDAYS.index(m[3].lower()) - today.weekday()) % 7))
    found = list(dict.fromkeys(found))
    for m in DATES.finditer(text):
        try:
            if m["iso"]:
                day = date.fromisoformat(m["iso"])
            else:
                month = next(n for n, name in enumerate(reminder_words.MONTHS, 1) if name.startswith((m["m"] or m["m2"]).lower()[:3]))
                day = date(int(m["y"] or today.year), month, int(m["d"] or m["d2"]))
                if not m["y"] and day < today:
                    day = day.replace(year=today.year + 1)
        except ValueError:
            continue
        if day not in found:
            found.append(day)
    return found


def clocks_in(text: str) -> list[str]:
    found = []
    for m in CLOCKS.finditer(text):
        hour, minute = int(m[1] or m[4]), int(m[2] or m[5] or 0)
        if m[3]:
            hour = hour % 12 + (12 if m[3].lower() == "p" else 0)
        if hour < 24 and minute < 60 and f"{hour:02}:{minute:02}" not in found:
            found.append(f"{hour:02}:{minute:02}")
    return found


SMALL = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
SHIFT = re.compile(rf"\b(?P<n>an?|half an|a couple of|{'|'.join(SMALL)}|\d+) (?P<unit>minute|hour|day|week|month|year)s? (?P<way>before|earlier|ahead|after|later)\b", re.I)
PART = re.compile(r"\b(?:the )?(?P<part>evening|night|afternoon|morning|day|week) (?P<way>before|after)\b", re.I)
PARTS = {"evening": "18:00", "night": "20:00", "afternoon": "15:00", "morning": "09:00"}


def shifted(heard: str, day: date, clock: str) -> tuple[date, str]:
    """ "Two months before that", "the evening before", counted in code; the small model gets that wrong."""
    if m := SHIFT.search(heard):
        n = {"a": 1, "an": 1, "half an": 0.5, "a couple of": 2}.get(m["n"].lower()) or SMALL.get(m["n"].lower()) or float(m["n"])
        n = -n if m["way"].lower() in ("before", "earlier", "ahead") else n
        unit = m["unit"].lower()
        if unit in ("minute", "hour"):
            moment = datetime.combine(day, datetime.strptime(clock or "09:00", "%H:%M").time()) + timedelta(**{f"{unit}s": n})
            return moment.date(), f"{moment:%H:%M}"
        if unit in ("month", "year"):
            months = day.year * 12 + day.month - 1 + int(n) * (12 if unit == "year" else 1)
            first = date(months // 12, months % 12 + 1, 1)
            last = ((first + timedelta(days=32)).replace(day=1) - timedelta(days=1)).day
            return first.replace(day=min(day.day, last)), ""
        return day + timedelta(days=n * (7 if unit == "week" else 1)), ""
    if m := PART.search(heard):
        days = 7 if m["part"].lower() == "week" else 1
        return day + timedelta(days=-days if m["way"].lower() == "before" else days), PARTS.get(m["part"].lower(), "")
    return day, clock


async def _about(read_out: str, plain: str, days: list[date], clocks: list[str]) -> dict:
    listed = f"Dates: {', '.join(map(str, days)) or 'none'}\nTimes: {', '.join(clocks) or 'none'}"
    return json.loads(await lookup.ask_local([{"role": "system", "content": ALONE}, {"role": "user", "content": f"What was read to the user:\n{read_out}\n\n{listed}\n\nThe message:\n{plain}"}], 20, 90))


async def _named(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    """A reminder "about that" gets the name of what was read to them, which the cloud did not see."""
    last = next((text for who, text in reversed(turns[:-1]) if who == "assistant"), "")
    if not POINTS_BACK.search(turns[-1][1]) or lookup.without_private(last) == last:
        return steps
    for step in steps:
        key = {"remind": "what", "calendar": "name"}.get(step.tool)
        if key and step.want.get("do") == "add" and (not step.want.get(key) or re.search(r"\b(that|this|it|own text|message|document|file|letter|notice|what (?:we|was|you))\b", step.want[key], re.I)):
            try:
                step.want[key] = " ".join(str((await _about(last, turns[-1][1], [], [])).get("about", "")).split()).strip(" .") or step.want.get(key, "")
                lookup.keep_private(step.want[key])
            except Exception as e:
                logger.warning(f"Could not name it: {type(e).__name__}")
    return steps


CONFIRMS = re.compile(  # what ARCON says when it has done something, which tells nothing new
    r"\W*(?:(?:okay|done|one moment|let me check|alright)\W+)*(?:i'll remind you\b|noted\b|added\b|saved\b|you're welcome|any time\b|sure\W*$|my pleasure|alarm set|cancelled\b|.{2,80}? (?:is|are) (?:now )?(?:in your calendar|on your [\w ]{2,30}list)\b"
    r"|.{0,90}\bis in \d[\d,]* days?\b|that is \w+, \d+ \w+ \d{4}, in \d|.{2,60}? is (?:now )?on \w+day at )", re.I)  # fmt: skip
ALL_OF_IT = re.compile(r"\b(?:all (?:of )?(?:that|this|it|those|these)|everything|the whole thing|both(?: of (?:them|those))?)\b", re.I)


def told_before(turns: list[tuple[str, str]], every: bool = False) -> str:
    """ARCON's last answer that says something, or every one of this talk about the same thing."""
    answers = [" ".join(text.split()) for who, text in turns if who == "assistant" and text.strip()]
    telling = [text for text in answers[-6:] if not CONFIRMS.match(text)]
    if not telling:
        return answers[-1] if answers else ""
    if not every:
        return telling[-1]
    start = max((n for n, text in enumerate(telling) if re.match(r"[^.]{2,60}, an? (?:\w+ ){0,2}(?:PDF|spreadsheet|document|picture|recording|text|page|file|video)\b", text, re.I)), default=max(0, len(telling) - 2))
    return "\n".join(telling[start:])


async def _from_private(turns: list[tuple[str, str]]) -> list[Step]:
    """The step of a request that points at something private, which the cloud does not see: "remind me the evening before". Worked out on the PC."""
    last, heard = told_before(turns[:-1]), turns[-1][1]
    if not (TO_KEEP.search(heard) and POINTS_BACK.search(heard)) or lookup.without_private(last) == last:
        return []
    read_out = " ".join([text for who, text in turns[:-1] if who == "assistant" and not CONFIRMS.match(text)][-3:])
    days, clocks = dates_in(last) or dates_in(read_out), clocks_in(last)
    if not days or dates_in(heard) or clocks_in(heard):
        return []  # they say themselves when
    plain = re.sub(r"\s+", " ", PART.sub("", SHIFT.sub("", heard))).strip(" ,.?!")
    asked = next((text for who, text in reversed(turns[:-1]) if who == "user"), "")
    if (before := read_out.replace(last, " ").strip()) and last in read_out:
        read_out = f'{before}\n\nThen they asked: "{asked}" and were told this, which the message is most likely about:\n{last}'
    try:
        meant = await _about(read_out, plain, days, clocks)
    except Exception as e:
        logger.warning(f"Could not work out what that points at: {type(e).__name__}")
        return []
    about = " ".join(str(meant.get("about", "")).split()).strip(" .") or "what we talked about"
    due = [d for d in dates_in(" ".join(re.findall(r"\b(?:by|until|due(?: on)?|no later than) [^.,;]{3,28}", last, re.I))) if d in days]
    if len(due) == 1 and not SHIFT.search(heard) and not PART.search(heard) and re.search(r"\bremind", heard, re.I):
        meant["date"] = str(due[0])  # what has to be done by a day is wanted on that day
    day = next((d for d in days if str(d) == str(meant.get("date", ""))), days[-1])
    clock = str(meant.get("time", "")) if str(meant.get("time", "")) in clocks else ""
    ends = next((c for c in clocks if clock and c > clock and re.search(r"\b(?:to|until|till|and)\b|[-\u2013]", last)), "") if len(clocks) == 2 else ""
    day, clock = shifted(heard, day, clock)
    if HOW_LONG.search(heard):
        return [Step("handy", {"do": "days", "date": str(day), "what": about}, heard)]
    if re.search(r"\b(remind|reminder|alarm)", heard, re.I):
        task = re.search(r"\bto (.+)", plain, re.I)
        what = re.sub(r"\s*\b(that|this|it|then)\b( (starts|begins|ends|happens|runs out|is over))?\s*$", "", task[1], flags=re.I) if task else ""
        return [Step("remind", {"do": "add", "what": what or f"about {about}", "date": str(day), "time": clock or "09:00"}, heard)]
    if re.search(r"\b(calendar|schedule|appointment|event|block)\b", heard, re.I):
        return [Step("calendar", {"do": "add", "name": about[:1].upper() + about[1:], "date": str(day)} | ({"time": clock} if clock else {}) | ({"end": ends} if ends else {}), heard)]
    return []


ONLY_WHEN = set("and one more another also a an the for at on in same time day please okay ok oh then too as well reminder reminders remind me set make add next this tomorrow today tonight morning noon afternoon evening night o'clock am pm to by half past quarter".split()) | set(WEEKDAYS)
REMIND_TO = re.compile(r"\bremind me (?:\w+ ){0,3}?to ((?:(?!(?:at|on|in|by|um|uh|every|tomorrow|tonight|today|before|after|when|next|this)\b)[\w'-]+ ?){1,8})", re.I)
FORGET_TALK = re.compile(
    r"\W*(?:(?:and|now|please|okay|ok|can you|could you|just)\W+)*(?:forget|delete|erase|remove) (?:everything |all |all of |anything )?(?:that |what )?(?:we|you|i)(?:'ve| have)? (?:just )?"
    r"(?:said|talked|spoke|discussed|mentioned|told (?:you|me))(?: to (?:you|me|each other))? (?:(?:about|on|regarding) )?(?!(?:earlier|before|just|now|today|yesterday|last|this|that|it|then)\b)(?P<what>.+?)\W*", re.I)
THE_OWN_TEXT = re.compile(r"\(?\bthe user's own text\b\)?|^\W*(?:it|that|this|them|(?:the|my|your) (?:last )?(?:answer|text|reply|message|note|copied text|clipboard))?\W*$", re.I)
COPY_THAT = re.compile(r"\W*(?:(?:and|now|then|okay|ok|please|just|can you|could you)\W+)*copy (?:that|it|this|the (?:fix|answer|text|solution|command|line|code))\b", re.I)
ASKS_ON = re.compile(
    r"\W*(?:(?:and|but|so|okay|ok|hmm|well|wait|then|now)\W+)*(?:why|how|what|who|when|where|which|is|are|was|were|does|do|did|can|could|should|would|explain|shorten|sum|tell me (?:more|why|how|what|who|when)|shorter|simpler|again)\b", re.I)


def with_its_name(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    """ "Forget what we said about the motorbike": in that talk it was only called Royal Enfield Hunter."""
    for step in steps:
        words = str(step.want.get("words", ""))
        if step.tool != "earlier_talks" or step.want.get("do") != "forget" or not words or re.search(r"[A-Z]", words):
            continue
        topic = [w for w in re.findall(r"[a-z]{4,}", words.lower()) if w not in ("what", "about", "that", "with", "they", "your")]
        before = turns[:-1][-8:]
        for (who, asked), (_, answer) in zip(before, before[1:]):
            if who == "user" and any(w in asked.lower() for w in topic) and (name := re.search(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b", re.sub(r"(^|[.!?] )(?:The|You|Your|A|An|In|On|It|We|Yes) ", r"\1", answer))):
                step.want["words"] = f"{words}, {name[0]}"
    return steps


def about_own(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    """ "How do I fix it?" - "Copy that fix." - "In Spanish, please." after an answer that only the user's own machines know: they do it."""
    last, kind = next((text for who, text in reversed(turns[:-1]) if who == "assistant"), ""), journal.last()
    if kind not in OWN_ANSWERS or not journal.fresh(300) or lookup.without_private(last) == last:
        return steps
    tool, _, do = kind.partition(" ")
    for step in steps:
        said = step.wish if len(steps) > 1 and step.wish else turns[-1][1]
        text = set(re.findall(r"\w+", (step.want.get("text") or "").lower()))
        if step.tool == "translate" and (THE_OWN_TEXT.search(step.want.get("text") or "") or len(text & set(re.findall(r"\w+", turns[-1][1].lower()))) < 0.6 * len(text)):
            step.tool, step.want = "screen", {"do": "change", "question": said} | ({} if kind in ("screen change", "screen copied", "screen back") else {"own": last})
        elif COPY_THAT.match(said) and step.tool in ("talk", "ask", "screen", "write", "notes", "window"):
            step.tool, step.want = "screen", {"do": "copy"}
        elif step.tool in ("talk", "ask", "search", "earlier_talks") and len(steps) == 1 and ASKS_ON.match(said) and (POINTS_BACK.search(said) or len(said.split()) <= 3) and tool != "notifications":
            step.tool = tool
            step.want = {"do": "why"} if tool == "jobs" else {"do": "find", "text": said} if tool == "notes" else {"do": do if do in ("screen", "selected", "camera") else "copied", "question": said}
        if step.tool == tool and step.want.get("do") in ("screen", "selected", "copied", "camera", "find", "why"):
            step.want["told"] = last
    return steps


MORE_ABOUT = re.compile(r"\W*(?:(?:ok|okay|and|please|can you|tell me|give me|i want|read me|go on)\W+)*(?:some )?(?:more|details)(?: (?:about|on|of) (?:that|this|it|that one))?(?: please)?\W*", re.I)
ABOUT_SOMEBODY = re.compile(r"\b(?:how (?:old|tall|rich)|what age|age of|height of|taller|shorter|older|younger|born|net worth|married to|wife|husband|children|salary|still alive|die[ds]?|dead)\b", re.I)


ALL_THAT = re.compile(r"\W*(?:(?:okay|ok|no|actually|please|oh|wait|just|and)\W+)*(?:forget|cancel|drop|scrap|delete|remove|never ?mind|undo)(?: about)? (?:all (?:of )?(?:that|it|them|this|those)|(?:that|it|those|them) all|the (?:whole )?lot)(?: please| again| now)?\W*", re.I)


def only_that(steps: list[Step], turns: list[tuple[str, str]], now: str) -> list[Step]:
    """ "Forget all of that" is about what was just said, not about every reminder there is, and not about the music."""
    if not ALL_THAT.fullmatch(turns[-1][1]):
        return steps
    talked = " ".join(text for _, text in turns[-9:-1]).lower()
    names = re.findall(r"^(\d+)\. (.*?),", now.partition("Their reminders")[2].partition("Journal of what")[0], re.M)
    near = [int(n) for n, name in names if (words := set(re.findall(r"[a-z]{4,}", name.lower())) - {"about", "that", "with", "timer", "from"}) and any(w in talked for w in words)]
    left = []
    for step in steps:
        if step.tool in ("music", "spotify", "pc", "apps", "talk") and len(steps) > 1:
            continue
        if step.tool == "remind" and step.want.get("do") == "remove" and names:
            step.want["which"] = [n for n in step.want.get("which") or [int(n) for n, _ in names] if n in near]
            if not step.want["which"]:
                continue
        left.append(step)
    return left or [Step("ask", {"question": "What exactly should I forget?"}, turns[-1][1])]


def look_up_people(steps: list[Step], turns: list[tuple[str, str]], now: str) -> list[Step]:
    """Ages, heights and families of people everybody knows are looked up: from memory they are often wrong."""
    known = now.partition("What ARCON knows")[2].partition("Their reminders")[0]
    said = " ".join(text for who, text in turns if who == "user")
    before = next((text for who, text in reversed(turns[:-1]) if who == "assistant"), "")
    for step in steps:
        if step.tool == "news" and before and not journal.last().startswith("news") and MORE_ABOUT.fullmatch(turns[-1][1]):
            told = re.sub(r"^\W*(?:let me (?:check|look)|looking that up|one moment)\W+", "", before, flags=re.I)
            step.tool, step.want = "search", {"query": f"more about: {re.split(r'(?<=[.!?]) ', told)[0][:200]}"}
        wish = f"{step.wish} {step.want.get('about', '')}"
        if step.tool != "talk" or not ABOUT_SOMEBODY.search(wish) or re.search(r"\b(?:user|my|your|you|I|me|we|our)\b", f"{step.wish} {turns[-1][1]}"):
            continue
        names = [n for n in re.findall(r"(?<!^)\b[A-Z][\w'-]+", step.wish or wish) if n not in ("ARCON", "Is", "How", "What", "Who", "When", "Are", "The")]
        if names and not any(n in known or re.search(rf"\bmy (?:\w+ ){{1,3}}{re.escape(n)}\b", said) for n in names):
            step.tool, step.want = "search", {"query": step.wish or wish.strip()}
    return steps


GO_ON_WITH = re.compile(r"\W*(?:(?:and|now|so|okay|ok|then|what(?:'s| is)|that|it|make (?:it|that))\W+)*(times|multiplied by|divided by|split (?:by|between)|plus|minus|double(?: that| it)?|triple(?: that| it)?|half(?: of (?:that|it))?)\b", re.I)
SIGNS = {"times": "*", "multiplied by": "*", "divided by": "/", "split by": "/", "split between": "/", "plus": "+", "minus": "-"}
SCALE = {"thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "million": 1e6, "crore": 1e7, "crores": 1e7, "billion": 1e9, "trillion": 1e12}


def about_the_song(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    """ "Who wrote it?" after "That's Fix You, by Coldplay": it is known which song, so nobody has to listen again."""
    heard = turns[-1][1]
    song = next((s for who, text in reversed(turns[:-1][-6:]) if who == "assistant" and (s := hearing.named(text))), None)
    for step in steps:
        if step.tool == "music" and step.want.get("do") == "what" and song and hearing.ABOUT_IT.search(heard) and not hearing.WHICH_SONG.search(heard):
            step.tool, step.want = "search", {"query": f"{heard} (the song \"{song[0]}\" by {song[1]})"}
    return steps


def number_told(text: str) -> tuple[float, str]:
    """The number an answer was about, with its unit: "about 4.5 million people" -> (4500000.0, "people")."""
    found = []
    for m in re.finditer(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?: (thousand|lakhs?|million|crores?|billion|trillion))?(?: (percent|%|people|rupees|dollars|euros|pounds|yen|[a-z]+s)\b)?", text, re.I):
        value = float(m[1].replace(",", "")) * SCALE.get((m[2] or "").lower(), 1)
        is_year = not m[2] and not m[3] and "," not in m[1] and 1800 <= value <= 2100
        found.append((is_year, value, (m[3] or "").lower()))
    real = [f for f in found if not f[0]] or found
    return real[-1][1:] if real else (0.0, "")


CURRENCY = {"rupees": "INR", "dollars": "USD", "euros": "EUR", "pounds": "GBP", "yen": "JPY", "yuan": "CNY", "dirhams": "AED", "francs": "CHF", "riyals": "SAR", "won": "KRW", "baht": "THB", "ringgit": "MYR"}
IN_MONEY = re.compile(rf"\W*(?:(?:and|so|okay|ok|now|then)\W+)*(?:(?:how much|what) (?:is|would|will|'s) (?:that|it|this)(?: be)?|what about|how about|make (?:that|it)|convert (?:that|it|this))? ?(?:in|into|to) (?:us |american |indian |british )?(?P<to>{'|'.join(CURRENCY)})(?: please)?\W*", re.I)


def reckon_on(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    """ "Times two" goes on with the number told last. The small steps of such a talk are easily lost on a model."""
    heard = turns[-1][1]
    if len(steps) == 1 and (steps[0].tool in ("calculate", "talk", "search") or steps[0].tool == "money" and re.search(r"\b(?:that|it)\b", heard, re.I)) and (other := IN_MONEY.fullmatch(heard)):
        value, unit = number_told(next((text for who, text in reversed(turns[:-1]) if who == "assistant"), ""))
        if value and unit in CURRENCY and CURRENCY[unit] != CURRENCY[other["to"].lower()]:  # with today's rate, not one from memory
            return [Step("money", {"do": "convert", "amount": value, "from": CURRENCY[unit], "to": CURRENCY[other["to"].lower()]}, heard)]
    if not (sign := GO_ON_WITH.match(heard)) or len(heard.split()) > 8:
        return steps
    value, unit = number_told(next((text for who, text in reversed(turns[:-1]) if who == "assistant"), ""))
    for step in steps:
        if step.tool != "calculate" or not value:
            continue
        formula = str(step.want.get("formula", ""))
        there = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", formula.replace(",", ""))]
        scale = next((s for name, s in SCALE.items() if re.search(rf"\b{name}\b", str(step.want.get("unit", "")), re.I)), 1)  # "4.5 * 2", in million people
        if len(there) > 1 and any(abs(n * scale - value) <= abs(value) * 0.02 for n in there):
            step.want["unit"] = step.want.get("unit") or unit
            continue  # it has the number already, perhaps a more exact one
        word = sign[1].lower()
        step.want["formula"] = f"{value:.15g} * 2" if word.startswith("double") else f"{value:.15g} * 3" if word.startswith("triple") else f"{value:.15g} / 2" if word.startswith("half") else f"{value:.15g} {SIGNS[word]} {there[-1]:.15g}" if there else formula
        step.want["unit"] = step.want.get("unit") or unit
    return steps


AGAIN_PLEASE = re.compile(r"\b(?:again|once more|one more time|repeat|replay|restart|same|it|that one|this one|that song|this song)\b", re.I)


def only_repeats(steps: list[Step], heard: str) -> str:
    """The song a step plays or queues though it was done a moment ago and they now speak of something else. "" if that is not so."""
    for step in steps:
        title = str(step.want.get("title") or "").strip()
        if step.tool in ("music", "spotify") and title and title.lower() not in heard.lower() and not AGAIN_PLEASE.search(heard) and journal.did_lately(title):
            return title
    return ""


HALF = (  # requests that end before they say what
    (r"remind me(?: to| of| about| that)?|(?:set|make|add|create) (?:me )?(?:a|another) reminder(?: for| to)?", "Of what, and when?"),
    (r"(?:set|make|create) (?:me )?an alarm(?: for| at)?|wake me(?: up)?(?: at)?", "For what time?"),
    (r"(?:set|start) (?:me )?(?:a|the|another) timer(?: for| of)?", "For how long?"),
    (r"(?:open|start|launch)(?: up)?(?: the| my)?", "What should I open?"),
    (r"close(?: the| my)?", "What should I close?"),
    (r"translate(?: into| to)?", "What should I translate, and into which language?"),
    (r"(?:add|put)(?: something| this| that| it)? (?:to|on) (?:my|the) (?P<list>(?:[a-z-]+ ){0,2}list)", "What should I put on it?"),
    (r"(?:add|put)(?: to| on)?", "What should I add, and where?"),
    (r"(?:search|google|look up)(?: for)?(?: something)?", "What should I look up?"),
    (r"(?:send|write)(?: a)? (?:message|whatsapp|text)(?: to)?|text|message", "To whom, and what should I write?"),
    (r"write(?: a| me a| me)?", "What should I write?"),
    (r"(?:take|make) a note|note(?: down)?|write (?:this|something) down", "What should I note?"),
    (r"(?:research|do some research)(?: on| about)?", "What should I look into?"),
    (r"queue(?: up)?|add to (?:the |my )?queue", "Which song?"),
    (r"calculate|compute", "What should I work out?"),
    (r"(?:tell me|explain)(?: about)?|what about|how about", "About what?"),
)
WHAT = re.compile(r"\W*(?:sorry |wait |hey |arcon )*(?:what|huh|sorry|pardon(?: me)?|come again|say (?:that|it) again|(?:can|could) you (?:please )?(?:repeat|say) (?:that|it)(?: again)?|repeat (?:that|it)|what did you (?:just )?say|what was that|i didn't (?:hear|get|catch) (?:that|you|it))(?: please)?\W*", re.I)


def cut_short(turns: list[tuple[str, str]]) -> Step | None:
    """What to say to "remind me", which is only half of a request, and to "what?"."""
    heard = re.sub(r"^(?:(?:please|hey|okay|ok|and|so|arcon|can you|could you|i want you to)\W+)+|\W*(?:\bplease)?\W*$", "", turns[-1][1].strip(), flags=re.I)
    before = turns[-2][1].strip() if len(turns) > 1 and turns[-2][0] == "assistant" else ""
    if before and WHAT.fullmatch(turns[-1][1]) and lookup.without_private(before) == before:
        return Step("tell", {"text": re.sub(r"^(?:Let me (?:check|look)\.|Looking that up\.|One moment\.)\s*", "", before)}, turns[-1][1])
    if before.endswith("?"):
        return None  # it answers a question
    for words, ask_back in HALF:
        if re.fullmatch(words, heard, re.I):
            return Step("tell", {"text": ask_back}, turns[-1][1])
    return None


def another_day(turns: list[tuple[str, str]]) -> date | None:
    """ "Tomorrow is a bit crazy, I have ..." - "So what does my day look like?" is about tomorrow."""
    heard = turns[-1][1]
    if re.search(r"\bday\b", heard, re.I) and not re.search(r"\b(?:today|now|this morning|briefing|good morning|news)\b", heard, re.I):
        for who, text in reversed(turns[-5:-1]):
            if who == "user" and (days := [d for d in dates_in(text) if d != date.today()]):
                return days[0]
    return None


CALLS_OFF = re.compile(
    r"\W*(?:(?:no|oh|okay|ok|actually|wait|please|sorry|hmm|hey|arcon|you can|can you|could you|just|you know what)\W+)*(?:forget|cancel|drop|scrap|stop|abort|quit|never ?mind|call off|don't bother|skip|leave)\b"
    r"(?: (?:about|with|off|doing|working on|planning|researching|looking (?:for|into|up|at)))? (?P<what>[^,.;!?]+?)(?:[,.;!?]+ ?(?P<why>.*))?", re.I)  # fmt: skip


def called_off(heard: str) -> Step | None:
    """ "Actually forget the trip, we're not going", while the trip is being planned in the background: that work stops."""
    import tasks

    if not (off := CALLS_OFF.fullmatch(heard.strip())) or len(off["what"].split()) > 7 or re.search(r"\band (?!stuff|all)|\b(?:reminders?|timers?|alarms?|music|song|list|note)\b", off["what"], re.I):
        return None
    if re.search(r"\b(?:instead|rather|tell|find|make|look|do|what|how|show|add)\b", off["why"] or "", re.I):
        return None  # more is wanted: the planner reads it
    meant = tasks.desk.meant_by(off["what"], untold=True)
    if works := [w for w in meant if w.status == "running"]:
        return Step("work", {"do": "stop", "which": [w.id for w in works]}, heard)
    if re.search(r"\b(?:cancel|delete|skip)\b", heard, re.I) or not (over := meant):
        return None
    for work in over:  # it has got ready in the meantime, and nobody has heard of it yet
        work.told, work.untold = True, []
    return Step("tell", {"text": "Okay, then I won't go into it. It was finished already."}, heard)


def tasks_going() -> bool:
    """Whether ARCON is working on something in the background."""
    import tasks

    return any(w.goal for w in tasks.desk.running)


TAKE_BACK = re.compile(r"\W*(?:(?:no|oh|okay|ok|actually|wait|please|sorry|hang on|hold on|hmm)\W+)*(?:(?:cancel|forget|drop|scrap|undo|scratch|delete|remove) (?:it|that|this|that one|that again)|take (?:it|that) back|never ?mind(?: that)?|(?:don't|do not) do (?:it|that))(?: please| again| now)*\W*", re.I)


WHAT_I_SAID = re.compile(r"\b(?:type|write|put)\b[^.?!]{0,20}\bwhat (?:i|i've|i have|i had) (?:just )?(?:said|told|dictated)\b", re.I)
UNDO_LAST = re.compile(r"\W*(?:(?:no|oh|okay|ok|actually|wait|please|sorry|arcon|can you|could you)\W+)*(?:undo (?:it|that|this|the last (?:thing|change)(?: you did| you made)?|what you (?:just |last )?did(?: last)?)|(?:put|set|change) (?:it|that) back(?: (?:to (?:what|how) it was|how it was|as it was))?)(?:\W+(?:please|arcon|sir|again))*\W*", re.I)


def take_back(turns: list[tuple[str, str]]) -> list[Step]:
    """ "Added milk." - "No wait, cancel that": exactly what was done just now is undone, not the newest timer.

    If that request did two or three things, all of them are; the answer names each one."""
    heard = turns[-1][1]
    if UNDO_LAST.fullmatch(heard) and not journal.last_line() and runner.newest("")[0]:
        return [Step("undo", {"do": "last"}, heard)]  # from before a restart, or an earlier call
    if not TAKE_BACK.fullmatch(heard) or not journal.just_now() or playing():
        return []
    did = [*(what.partition(":")[0] for what in journal.together()[:-1]), journal.last()]
    if len(did) > 3:
        return []
    steps = [_undoing(what, heard) for what in reversed(did)]
    if None in steps:  # one of them can't be taken back like this
        return []
    once: dict[object, Step] = {}
    for step in steps:  # one undo takes back all that this request changed in the lists and notes, and the newest reminders go together
        first = once.setdefault("files" if step.tool in ("lists", "notes") else "remind" if step.tool == "remind" else id(step), step)
        if step.tool == "remind" and first is not step:
            first.want["newest"] += 1
    return list(once.values())


def _undoing(done: str, heard: str) -> Step | None:
    tool, _, do = done.partition(" ")
    if tool == "remind" and do == "add":
        return Step("remind", {"do": "remove", "newest": True}, heard)
    if tool in ("lists", "notes") and do in ("add", "done", "remove", "clear", "write", "note", "move", "tick", "change", "make"):
        return Step(tool, {"do": "undo"}, heard)
    if tool == "count" and do in ("log", "correct"):
        return Step("count", {"do": "undo"}, heard)
    if tool == "tidy_files" and do not in ("list", "size", "undo"):
        return Step("tidy_files", {"do": "undo"}, heard)
    if tool == "research" and do == "start":
        return Step("research", {"do": "cancel"}, heard)
    if tool == "task":
        return Step("work", {"do": "stop"}, heard)
    return None


WHERE_WE = re.compile(
    r"\W*(?:(?:so|okay|ok|hey|hi|hello|arcon|wait|hmm|remind me|tell me|and|now)\W+)*(?:what (?:was i|were we) (?:just |even )?(?:doing|working on|talking about|saying|up to|asking(?: you)?)|where (?:were|was) (?:we|i)|where did (?:we|i) (?:leave off|stop)|"
    r"what did (?:i|we) (?:just )?(?:ask you|talk about|do)(?: last| before)|(?:let's )?(?:pick up|carry on|continue) where we (?:left off|stopped|were))(?: last time| last| before(?: this)?| earlier| again| just now| the last time)*\W*", re.I)


def where_we_were(turns: list[tuple[str, str]]) -> Step | None:
    """ "What was I doing?" at the beginning of a call is about the last one. Later on it stands in the talk itself."""
    if sum(who == "user" for who, _ in turns) > 2 or playing() or not WHERE_WE.fullmatch(turns[-1][1]):
        return None
    return Step("earlier_talks", {"do": "last", "question": turns[-1][1]}, turns[-1][1])


def looked_back(turns: list[tuple[str, str]]) -> list[Step]:
    """ "What did I even do today?" is put together from what is written down: the code, the calendar, counts, tasks and notes."""
    heard = turns[-1][1]
    if not MY_DAY.fullmatch(heard) or playing():
        return []
    back = 1 if re.search(r"\byesterday\b", heard, re.I) else 0
    code = [Step("repos", {"do": "log", "when": "yesterday" if back else "today", "said": heard}, heard)] if pc_there() else []
    return [*code, Step("day", {"do": "review", "back": back} | ({"else": ""} if code else {}), heard)]


def that_day(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    if len(steps) == 1 and steps[0].tool == "day" and steps[0].want.get("do") in (None, "brief", "") and (day := another_day(turns)):
        return [Step("calendar", {"do": "list", "date": day.isoformat()}, steps[0].wish)]
    return steps


PAST = re.compile(r"\b(?:last|past|ago|was|were|did|had|been|since|born|happened|won|died|back in|history)\b", re.I)


def right_year(steps: list[Step], turns: list[tuple[str, str]]) -> list[Step]:
    """Before new year the models take "a 10k in March" for the March that is over."""
    said, today = " ".join(text for _, text in turns[-6:]), date.today()

    def ahead(match: re.Match) -> str:
        month = next(n for n, name in enumerate(reminder_words.MONTHS, 1) if name.lower().startswith(match["m"].lower()[:3]))
        year = int(match["y"])
        if match["y"] in said or year not in (today.year, today.year - 1) or (year, month) >= (today.year, today.month):
            return match[0]
        return f"{match['m']}{match['between']}{today.year + (month < today.month)}"

    if PAST.search(turns[-1][1]):
        return steps
    for step in steps:
        if step.tool in ("task", "search", "research", "write", "work"):
            for key, value in step.want.items():
                if isinstance(value, str):
                    step.want[key] = re.sub(rf"\b(?P<m>{reminder_words.MONTH})(?P<between>,? (?:\d{{1,2}},? )?(?:of )?)(?P<y>20\d\d)\b", ahead, value, flags=re.I)
    return steps


async def plan(turns: list[tuple[str, str]], now: str, also: list[dict] = (), without: set[str] = frozenset(), patience: float = PATIENCE) -> list[Step]:
    """The steps the newest message asks for. Raises an error if the cloud does not answer in time."""
    if steps := played(turns):
        return steps
    if guiding(turns):
        return [stepped(turns) or Step("talk", {}, turns[-1][1])]
    if back := looked_back(turns):
        return back
    if undo := take_back(turns):
        return undo
    if off := called_off(turns[-1][1]):
        return [off]
    if last := where_we_were(turns):
        return [last]
    if short := cut_short(turns):
        return [short]
    if (reply := announce.answer(turns)) is not None:
        return [Step("notifications", {"do": "read", "name": reply["read"], "minutes": 15}, turns[-1][1]) if reply["read"] else Step("tell", {"text": "Very well."}, turns[-1][1])]
    if not playing() and not (journal.just_now() and TAKE_BACK.fullmatch(turns[-1][1])):
        if plain := fixed.read(turns[-1][1], "phone" if "speaking to you on their phone" in now else "pc"):
            if plain[0] not in without and plain[1].get("do") not in without:
                logger.info(f"A plain command, read here: {plain[0]}:{plain[1].get('do', '')}")
                return [Step(plain[0], plain[1], turns[-1][1])]
    before = conversation(turns[:-1])
    asked = f"{now}\n\n" + (f"The conversation so far:\n{before}\n\n" if before else "") + f"The user's newest message:\n{turns[-1][1]}"
    if TAKE_BACK.fullmatch(turns[-1][1]) and journal.just_now():
        asked += f"\n(They mean what was done just now, and only that: {' | '.join(journal.together())[:500]})"
    began = time.monotonic()
    if steps := await _from_private(turns):
        for step in steps:
            lookup.keep_private(" ".join(str(step.want.get(k, "")) for k in ("what", "name")))
        logger.info(f"Steps from something private after {time.monotonic() - began:.2f}s: {'; '.join(s.tool + ':' + s.want['do'] for s in steps)}")
        return steps
    messages = [{"role": "system", "content": RULES}, {"role": "user", "content": lookup.without_private(asked)}]
    several = len(turns[-1][1].split()) > 35  # five wishes in one breath: the small model forgets some of them
    steps = mended(read(await _either(messages, tools(also, without), patience, 5.0 if several else 0)), turns[-1][1])
    if title := only_repeats(steps, turns[-1][1]):  # "and that other sad one by them, The Scientist" is not Fix You once more
        logger.info("That was done already, so the message is read again")
        messages[-1]["content"] += f"\n\n(\"{title}\" was done already, before this message. They mean ANOTHER one now: take its title from their newest message, and do the same with it as with the one before: queue it if that was queued.)"
        with suppress(Exception):
            steps = mended(read(await _either(messages, tools(also, without), max(patience - (time.monotonic() - began), 1.5))), turns[-1][1])
    steps = with_its_name(about_own(steps, turns), turns)
    steps = look_up_people(about_the_song(reckon_on(steps, turns), turns), turns, now)
    steps = only_that(steps, turns, now)
    steps = one_plan(woken_with(right_year(that_day(steps, turns), turns), turns[-1][1]), turns[-1][1])
    steps = await _named(steps, turns)
    logger.info(f"Steps after {time.monotonic() - began:.2f}s: {'; '.join(s.tool + ':' + str(s.want.get('do', '')) for s in steps)}")
    trial.listen_along(turns[-1][1], steps, time.monotonic() - began)
    return steps


# -- from a step to an ability's own form ------------------------------------------------------------

ABILITY = {
    "job_applications": "Applications", "think": "Council", "interview_practice": "Coach", "my_words": "Wordbook", "self_check": "SelfCheck", "week": "Week", "home_server": "HomeServer", "news_for_me": "Butler", "claude": "Claude", "music": "Music", "spotify": "Spotify", "jam": "Jam", "apps": "Apps", "browse": "Browse", "pc": "Computer", "record": "Recorder", "lists": "Notes", "notes": "Notes",
    "earlier_talks": "Talks", "files": "Files", "jobs": "Jobs", "repos": "Repos", "research": "Research", "read_aloud": "Reader", "screen": "Screen", "day": "Day", "calculate": "Rough", "later": "Rough", "arcon": "Listening", "calendar": "Agenda", "routines": "Routines", "tidy_files": "Filing", "window": "Windowing", "settings": "Settings", "places": "Places", "money": "Money", "news": "News", "count": "Counts", "message": "Messages", "translate": "Tongues", "handy": "Handy", "write": "Writing", "notifications": "Alerts", "video": "Videos", "phone": "Phone", "document": "Documents", "draw": "Papers", "outside": "Outside",
}  # fmt: skip


def kind_of(skill) -> str:
    """The step that an ability has just done by itself, without the planner: "lists add"."""
    name, do = getattr(skill, "instead_of", "") or type(skill).__name__, getattr(skill, "did", "")  # the phone does what "Apps" does on the PC
    tool = "notes" if name == "Notes" and do in ("note", "last") else next((t for t, ability in ABILITY.items() if ability == name), name.lower())
    return f"{tool} {do}".strip()


def form(step: Step) -> tuple[str, dict]:
    """(the ability, what it has to do) for a step."""
    want, do = dict(step.want), step.want.get("do", "")
    kind = ABILITY.get(step.tool, "")
    if step.tool == "translate" and (match := re.match(r"\W*(?:please |can you |could you )*(?:text|message|whatsapp|write (?:to|a (?:message|whatsapp) to)|send(?: a (?:message|whatsapp) to)?) (?:my )?(\w+)", step.wish, re.I)):
        kind, want = "Messages", {"do": "draft", "to": match[1], "text": want.get("text", ""), "language": want.get("to", "")}  # "text mom happy birthday in Telugu"
    if step.tool == "music":
        want["music"] = bool(want.pop("music_only", False))
        if "by" in want:
            want["size"] = min(max(int(want.pop("by")), 1), 100)
        if do == "volume" and "level" not in want:
            want["do"] = "level"
        want["level"] = min(max(int(want.get("level", -1)), -1), 100)
        if do == "play":
            want.setdefault("kind", "any")
            if want["kind"] in ("song", "album", "playlist") and not want.get("title"):
                want["kind"] = "artist" if want.get("artist") else "any"
            if want["kind"] == "artist" and not want.get("artist"):
                want["artist"] = want.pop("title", "")
            want["on"] = "youtube" if want.get("on") == "youtube" else ""
    elif step.tool == "spotify":
        want["do"] = {"show_queue": "show"}.get(do, do)
        if do in ("queue_top", "play_top"):
            want["list"] = "Your All-Time Top Songs" if want.get("list") == "ever" else "On Repeat"
        if do == "queue" and not want.get("title"):
            want |= {"title": want.get("artist", ""), "artist": ""}
    elif step.tool == "browse":
        want["do"] = "search"
    elif step.tool == "pc":
        want["on"] = want.pop("switch", "")
        if do in ("brightness",) and "level" not in want:
            want["do"] = "dimmer"
        if do in ("bluetooth", "wifi"):
            want["on"] = want["on"] or "ask"
    elif step.tool == "record":
        want["voice"] = bool(want.get("voice")) or do == "voice"
    elif step.tool == "lists":
        want["items"] = [" ".join(str(i).split()).strip(" .") for i in want.get("items", [])]
        want["items"] = [i for i in want["items"] if i]
        want["do"] = {"has": "on_it"}.get(do, do)
        if keep := want.pop("keep", None):
            want["but"] = keep
        if do in ("add", "done", "remove", "has") and not want["items"]:
            want["do"] = "read"
        want.setdefault("list", "" if want["do"] in ("on_it", "open") else "to-do" if do != "add" else "to-do")
    elif step.tool == "notes":
        want["do"] = {"write": "note", "delete_last": "forget"}.get(do, do)
        want["list"] = "Notes" if do == "open" else ""
        want.setdefault("text", "")
        if want["do"] == "find" and not want["text"]:
            want["do"] = "last"
    elif step.tool == "files" and do == "place" and not want.get("name"):
        want["name"] = "downloads"
    elif step.tool == "jobs" and do == "stop":
        want["what"] = ""
    elif step.tool == "day" and do == "every_day":
        want.setdefault("time", "08:00")
    elif step.tool == "arcon":
        kind = "Listening" if do in ("sleep", "by_name", "always", "bye", "slower", "faster", "normal_speed") else "Voices"
        want["do"] = {"by_name": "name", "always": "open", "learn_voice": "learn", "only_me": "only", "everyone": "all"}.get(do, do)
    elif step.tool == "draw":
        want = {"do": do, "title": want.get("title", ""), "text": want.get("what", ""), "format": want.get("shape", ""), "path": ""}
    elif step.tool == "window" and do == "dictate":
        kind = "Dictation"
    elif step.tool == "calculate":
        want = {"do": "sum", "formula": want.get("formula", ""), "unit": want.get("unit", ""), "asked": want.get("asked", "") or want.get("formula", "")}
    elif step.tool == "later" and do == "change":
        want["which"] = [int(n) for n in want.get("which", [])]
    elif step.tool == "later" and do == "drop":
        want["which"] = [int(n) for n in want.get("which", [])]
    elif step.tool == "later" and do == "plan":
        want = want | {"do": "later", "exact": True, "command": want.get("command", ""), "after": want.get("after", "time"), "minutes": want.get("minutes"), "time": want.get("time")}
        if want["after"] == "time" and not want["command"] and want.get("say"):
            want["command"] = f"tell me: {want['say']}"
        if want["after"] == "time":
            if want["minutes"]:
                want["seconds"] = max(1, round(float(want["minutes"]) * 60))
            elif want["time"]:
                hour, _, minute = str(want["time"]).partition(":")  # the time is in 24 hours: "07:00" is never the evening
                want["at"] = f"at {int(hour) % 12 or 12}:{minute[:2] or '00'} {'am' if int(hour) < 12 else 'pm'}" if hour.isdigit() else f"at {want['time']}"
            else:
                want["do"] = "unclear"
    return kind, want
