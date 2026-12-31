"""What all of ARCON's own abilities share: reading a request and splitting a message in parts.

A plain request is matched in code and takes no time. Other messages with a telling word in them are
read by the model on this PC (about 0.45 s). Code then acts; the model never does anything itself.
"""

import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context

import label
import runner
from followup import ASKS_BACK, NOT_THAT
from lookup import ask_local
from verdict import last_question, last_request, once_more, verdict

Turns = list[tuple[str, str]]

POLITE = re.compile(
    r"^\W*((hey|hi|ok|okay|now|and|then|so|well|alright|please|arcon|can you|could you|will you|would you|just"
    r"|go ahead and|let's|i want you to|i'd like you to|also)[\s,]+|arcon[.!?]+\s+)*"
    r"|([\s,]+(for me|please|now|right now|arcon|again|thanks|thank you))*\W*$",
    re.I,
)
NEXT = re.compile(r"\s*(?:[.,;!?]+\s*(?:(?:and|then|also|and then)\s+)?|\s(?:and then|and also|and|then)\s+)", re.I)
# What a second request starts with; "and Drake" or "and the video" belongs to the first one.
REQUEST = re.compile(
    r"(open|close|quit|start|stop|launch|switch|go|tell|say|show|give|find|search|look|read|write|add|make|set|remind|wake|turn|play|pause"
    r"|lock|run|check|call|send|what|who|when|where|why|how|which|is|are|do|does|did|can|could|will|would|then|also|please|put|take|note"
    r"|save|remove|delete|clear|explain|summari[sz]e|brief|mute|unmute|resume|skip|next)\b",
    re.I,
)
# Asks for knowledge, not for something to be done: "What is a pull request?", "How do I undo a commit?"
LESSON = re.compile(r"\W*(so |and |okay |ok |hey )?(arcon\W+)?(what(?:'s| is| are| does) (an?|the difference|the best way)\b|how (do|does|can|should|would) (i|you|one|we|people)\b|why\b|explain (to me )?(how|what|why|when|the difference|the concept|an?)\b|teach me\b|what does (?!.*\b(this|that|it)\b).+ mean\b)", re.I)
# "When the build is done, ..." but not "When is the next train?"
CONDITION = re.compile(r"(?:if|unless|until|once|as soon as|after|before|when(?:ever)?(?! (?:is|are|does|do|did|will|was|were|can|should)\b))\b", re.I)
STOPPING = ("cancel", "stop", "unwatch", "no_turns", "only", "remove", "drop", "off")
REMINDER = re.compile(r"\b(remind|reminder|alarm|timer|wake me)\b", re.I)
NO = re.compile(r"\b(no|nope|nah|don't|do not|never ?mind|cancel|stop|wait|leave|forget it|not)\b", re.I)

# Windows' sound, window and hardware programs want to be used from one thread only.
def _start_com():
    import comtypes

    try:
        comtypes.CoInitialize()  # comtypes only does this for the thread that loads it first
    except OSError:
        pass  # that was this one


_com = ThreadPoolExecutor(1, "windows", _start_com)


async def speak_up(text: str, gentle: bool = False, private: bool = False, must: bool = False) -> bool:
    """Say something nobody asked for just now, like "the build is done". butler.py does it.

    must: they wait for it at this very moment, so it does not wait for a game or the night to be over.

    private: what is in it stays on the user's machines."""
    return False


_before: ContextVar[list[str] | None] = ContextVar("before", default=None)


def before(what: str):
    """An ability tells how something was before it changed it, so that it can be put back: "the volume was 40"."""
    if (seen := _before.get()) is not None:
        seen.append(what)


@contextmanager
def seeing_before():
    """Collects what abilities tell with before()."""
    seen: list[str] = []
    token = _before.set(seen)
    try:
        yield seen
    finally:
        _before.reset(token)


def on_com(job, *args) -> asyncio.Future:
    return asyncio.get_running_loop().run_in_executor(_com, copy_context().run, job, *args)  # so before() works there too


def bare(text: str) -> str:
    """The request without "hey", "can you", "please" and the full stop."""
    text = text.replace("\u2019", "'").strip()
    while (shorter := POLITE.sub("", text).strip()) != text:
        text = shorter
    return text


def to_you(text: str) -> str:
    """ "remind me to call my mum" as ARCON says it: "remind you to call your mum"."""
    swap = {"my": "your", "me": "you", "i": "you", "i'm": "you're", "myself": "yourself", "mine": "yours", "am": "are"}
    return re.sub(r"\b(i'm|my|me|i(?= am\b)|(?<=\bi )am|i|myself|mine)\b", lambda m: swap[m[0].lower()], text, flags=re.I)


def shape(**fields) -> dict:
    """The JSON the model has to answer with: a list means one of these, a type any of it, [str] many texts."""
    kinds = {str: "string", int: "integer", bool: "boolean", float: "number"}
    of = {
        name: {"type": "array", "items": {"type": "string"}}
        if kind == [str]
        else {"type": "string", "enum": list(kind)}
        if isinstance(kind, (list, tuple))
        else {"type": kinds[kind]}
        for name, kind in fields.items()
    }
    return {"type": "object", "properties": of, "required": list(of)}


async def read(prompt: str, answer: dict, turns: Turns, tokens: int = 140) -> dict:
    """What the newest message asks for, read by the model on this PC."""
    talk = "\n".join(f"{role.capitalize()}: {text}" for role, text in turns[-3:-1])
    text = f'"{turns[-1][1]}"' if not talk else f'Earlier:\n{talk}\n\nNewest message:\n"{turns[-1][1]}"'
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": text}]
    return json.loads(await ask_local(messages, 5, tokens, answer, only_talk=True))


class Skill:
    """One ability. A subclass gives PLAIN requests, WORDS that are worth reading, and _do."""

    WORDS = re.compile("$^")  # a message without these is not about this
    ASKS = ""  # the instructions for the model on this PC
    SHAPE: dict = {}
    TOKENS = 140  # the longest answer the model may need

    def __init__(self):
        self._last = ("", None)  # the newest request, and what it was read as
        self._last_say = ""  # and the answer to it
        self.question: dict | None = None  # a request that waits for a yes
        self.hide = False  # the answer just given is private: the brain is not told what it was

    @property
    def asked(self) -> bool:
        """Whether the next message may answer a question of ours."""
        return bool(self.question)

    def knows(self, text: str) -> bool:
        """Whether this is a request the model need not read."""
        return bool(self.plain(text))

    def plain(self, text: str) -> dict | None:
        """What a plain request means, or None if it needs reading."""
        return None

    def _worth(self, heard: str) -> bool:
        """Whether the model should read a message."""
        return bool(self.WORDS.search(heard)) and not LESSON.match(heard)

    def check(self, want: dict, heard: str) -> dict:
        """Correct what the model made of a message."""
        return want

    def same(self, want: dict):
        """What makes two requests the same one."""
        return {k: v for k, v in want.items() if k != "rest"}

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        """Do it: (what to say, a note for the brain)."""
        raise NotImplementedError

    async def _run(self, want: dict, turns: Turns) -> runner.Result:
        """_do, on the path that everything goes through."""
        name = want.get("ability", "Music") if type(self).__name__ == "Phone" else type(self).__name__
        came = await runner.run(type(self).__name__, f"{name} {want.get('do', '')}" if type(self).__name__ == "Phone" else str(want.get("do", "")), lambda: self._do(want, turns), lambda: self.asked)
        if came.say and label.of_answer(type(self).__name__, str(want.get("do", ""))):
            self.hide = True  # also if the feature forgot it
        return came

    def split(self, text: str) -> dict | None:
        """A plain request joined to another one, like "pause it and tell me the time"."""
        if CONDITION.match(bare(text)):
            return None  # "When it is done, open the folder" is not "open the folder"
        for cut in NEXT.finditer(text):
            first, second = text[: cut.start()], text[cut.end() :]
            if not REQUEST.match(second):
                continue
            if (want := self.plain(first)) and not want.get("open_end"):
                return want | {"rest": second}
            if (want := self.plain(second)) and REQUEST.match(bare(first)):
                return want | {"rest": first}
        return None

    async def act(self, want: dict, turns: Turns) -> tuple[str, str]:
        """Do what hands.py read, without reading it again: (what to say, a note for the brain)."""
        self.question = None
        empty = {name: [] if kind.get("type") == "array" else {"integer": -1, "boolean": False, "number": 0}.get(kind.get("type"), "") for name, kind in self.SHAPE.get("properties", {}).items()}
        self._last, self._last_say = ("", None), ""
        return await self._run(empty | want, turns)

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        """(what to say, what is left to answer, a note for the brain). ("", the message, "") if it is not for us."""
        heard = turns[-1][1]
        if self.question:
            want, self.question = self.question, None
            answer, more = verdict(heard, last_question(turns), last_request(turns))
            if answer == "again":
                self.question = want
                return once_more(turns), "", ""
            if answer == "yes":
                return *(await self._out(want | {"yes": True}, turns, more)),
            if answer == "no":
                return "Okay, I won't.", more, ""
            if not self.plain(heard):
                return "", heard, ""  # something else, or a change of mind, which needs the whole conversation
        want = self.plain(heard) or self.split(heard)
        if want:
            want = self.check(want, heard)
        else:
            if REMINDER.search(heard) or ASKS_BACK.match(heard.replace("\u2019", "'")) and not sure or not (sure or self._worth(heard)):
                return "", heard, ""
            want = self.check(await read(self.ASKS, self.SHAPE, turns, self.TOKENS), heard)
            if want["do"] == "none" or NOT_THAT.match(bare(heard)) and want["do"] not in STOPPING:
                return "", heard, ""
        rest = want.get("rest", "").strip()
        if re.match(r"(while|when|because|since|so|as|for|to|in|on|at|about|from|with)\b", rest, re.I):
            rest = ""  # "while I code" asks for nothing
        last, done = self._last
        self._last = heard, self.same(want)
        if self._last_say and last and heard != last and heard.startswith(last) and done == self._last[1]:
            # The same sentence, said in two parts. This part is done already, but talking on cut off the answer.
            return self._last_say, rest, ""
        self._last_say = ""
        say, left, note = await self._out(want, turns, rest)
        self._last_say = say
        return say, left, note

    async def _out(self, want: dict, turns: Turns, rest: str) -> tuple[str, str, str]:
        self.did = str(want.get("do") or "")
        say, note = await self._run(want, turns)
        if note and not say:
            return "", turns[-1][1], note  # facts for the brain, which answers in its own words
        return say, rest, note
