"""The private label that travels with the data.

Every text is public, private or never to be stored. What a feature reads from the user's screen, files, code, clipboard, notes,
messages or mails is private, and so is everything made from it. The label is put on in one place, when a feature has answered, and
looked at in one place, relay.py, the only door to the cloud. What is private is cut out there, whoever sent it.

The label is kept as fingerprints: keyed hashes of any five words in a row, and of numbers and addresses. The words themselves are
written nowhere. So the voice server and the relay, which are two programs, know the same, and still do after a restart.
"""

import json
import os
import re
import secrets
import threading
import time
from enum import IntEnum
from functools import lru_cache
from hashlib import blake2b
from pathlib import Path


class Label(IntEnum):
    PUBLIC = 0
    PRIVATE = 1  # stays on the user's machines
    NEVER = 2  # is said once and kept nowhere, like a one-time code


STATE = Path(os.environ.get("ARCON_LABELS") or Path(__file__).resolve().parent / "brain" / "state")
MARKS, KEY = "private.marks", "private.key"
KEPT = 30 * 24 * 3600
RUN = 5  # words in a row that are enough to know a text again
CUT = "(the user's own text)"

# -- what a feature's answers are ------------------------------------------------------------------------------------

EVERY = frozenset({"*"})
# Answers that are always private. A feature may mark more itself (its "hide"), but it can no longer forget these.
PRIVATE = {
    "Screen": frozenset({"screen", "selected", "copied", "read", "change", "back", "camera"}), "Alerts": frozenset({"read", "who"}), "PhoneAlerts": frozenset({"read", "who"}), "Files": frozenset({"summary"}),
    "Documents": EVERY, "Reader": EVERY, "Repos": frozenset({"log"}), "Jobs": frozenset({"why"}), "Claude": frozenset({"answer", "sessions", "status"}), "Applications": EVERY, "Week": EVERY,
    "Outside": frozenset({"use"}), "Coach": frozenset({"progress", "revise"}), "Notes": frozenset({"find", "last"}),
}  # fmt: skip
# Features that were looked through: what they answer may be known to the brain in the cloud, unless they say otherwise. A new
# feature that stands in neither list is private until somebody has thought about it.
OPEN = {
    "Agenda", "Alerts", "Apps", "Browse", "Butler", "Claude", "Coach", "Computer", "Council", "Counts", "Day", "Dictation", "Files", "Filing", "Glance", "Handy", "HomeServer", "Jam", "Jobs", "Keeper", "Listening",
    "Manner", "Messages", "Money", "Music", "News", "Notes", "Papers", "Phone", "PhoneAlerts", "Phonecall", "Places", "Recorder", "Reminders", "Repos", "Research", "Rough", "Routines", "Screen", "SelfCheck", "Settings", "Spotify",
    "Talks", "Tongues", "Videos", "Voices", "Windowing", "Wordbook", "Writing", "PhoneTexts",
}  # fmt: skip


def of_answer(ability: str, do: str) -> Label:
    if (those := PRIVATE.get(ability)) and ("*" in those or do in those):
        return Label.PRIVATE
    return Label.PUBLIC if ability in OPEN or those else Label.PRIVATE


CODE = re.compile(
    r"\b(?:otp|one[- ]time (?:code|password|pin)|verification code|security code|login code|passcode|password|cvv|upi pin)\b.{0,60}?\b(?=\w*\d)[A-Z\d][A-Z\d-]{3,9}\b"
    r"|\b(?=\w*\d)[A-Z\d][A-Z\d-]{3,9}\b.{0,40}?\b(?:is your|is the)\b.{0,30}?\b(?:otp|code|password|pin)\b",
    re.I | re.S,
)


def of_text(text: str) -> Label:
    """What a text is, going by the text alone."""
    if CODE.search(text):
        return Label.NEVER
    return Label.PRIVATE if book.found(text) else Label.PUBLIC


def made_from(*labels: Label) -> Label:
    """Whatever is made from several things is as private as the most private of them."""
    return max(labels, default=Label.PUBLIC)


# -- fingerprints ----------------------------------------------------------------------------------------------------

WORD = re.compile(r"\S+")
TELLING = re.compile(r"(?=(?:\D*\d){5})[\w+.@:/-]{5,}|[\w.+-]+@[\w-]+\.\w+")  # a long number or an address tells by itself
SHORT = {"the", "and", "you", "your", "that", "this", "with", "for", "are", "was", "have", "from", "what", "will", "can", "not", "but", "has", "they", "there", "then", "when", "been", "would", "could"}


@lru_cache(maxsize=512)
def _words(text: str) -> tuple[tuple[int, int, str], ...]:
    return tuple((m.start(), m.end(), plain) for m in WORD.finditer(text) if (plain := re.sub(r"\W", "", m[0]).lower()))


def _says_something(words: tuple[str, ...]) -> bool:
    """ "in the middle of the" stands everywhere and gives nobody away."""
    return sum(len(w) > 3 and w not in SHORT for w in words) >= 2 or sum(any(c.isdigit() for c in w) for w in words) >= 2


class Book:
    def __init__(self, folder: Path):
        self.folder, self._lock = folder, threading.RLock()
        self._key, self._at, self._marks, self._passes = b"", 0, {}, {}

    # one line each: {"t": when, "m": [fingerprints]} or {"p": until, "m": [...]} for what may pass until then

    def _open(self) -> bool:
        """Read what is new. True if there is anything to look for."""
        file = self.folder / MARKS
        try:
            size = file.stat().st_size
        except OSError:
            self._at, self._marks, self._passes = 0, {}, {}
            return False
        if size < self._at:  # it was tidied
            self._at, self._marks, self._passes = 0, {}, {}
        if size > self._at:
            with open(file, "rb") as f:
                f.seek(self._at)
                new = f.read()
            whole = new.rfind(b"\n") + 1
            for line in new[:whole].splitlines():
                try:
                    one = json.loads(line)
                    into, at = (self._passes, one["p"]) if "p" in one else (self._marks, one["t"])
                    into.update(dict.fromkeys(one["m"], at))
                except (ValueError, KeyError, TypeError):
                    continue
            self._at += whole
        return bool(self._marks)

    def _secret(self) -> bytes:
        if not self._key:
            file = self.folder / KEY
            try:
                self._key = file.read_bytes()
            except OSError:
                self.folder.mkdir(parents=True, exist_ok=True)
                try:
                    with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                        f.write(secrets.token_bytes(32))
                except FileExistsError:
                    pass
                self._key = file.read_bytes()
        return self._key

    def _print(self, words: tuple[str, ...]) -> str:
        return blake2b(" ".join(words).encode(), key=self._secret(), digest_size=8).hexdigest()

    def _prints(self, text: str) -> list[tuple[int, int, str]]:
        """(first word, last word, fingerprint) of everything in it that could be known again."""
        words = _words(text)
        plain = [w for _, _, w in words]
        found = [(i, i + RUN, self._print(tuple(plain[i : i + RUN]))) for i in range(len(plain) - RUN + 1) if _says_something(tuple(plain[i : i + RUN]))]
        found += [(i, i + 1, self._print(("one", w))) for i, (start, end, w) in enumerate(words) if TELLING.fullmatch(text[start:end].strip(".,;:!?()[]\"'"))]
        return found

    def _add(self, line: dict):
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / MARKS, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def mark(self, text: str):
        """From now on this is private, wherever it turns up."""
        with self._lock:
            words = _words(text)
            prints = {p for _, _, p in self._prints(text)}
            if 1 < len(words) < RUN:
                prints.add(self._print(("all", *(w for _, _, w in words))))
            self._open()
            if new := [p for p in prints if time.time() - self._marks.get(p, 0) > 24 * 3600]:
                self._add({"t": round(time.time()), "m": new})

    def let_pass(self, text: str, seconds: float = 90):
        """The user wants the big model to see exactly this, for this one answer. After that it is private like the rest."""
        with self._lock:
            self.mark(text)
            self._add({"p": time.time() + seconds, "m": [p for _, _, p in self._prints(text)]})

    def found(self, text: str, least: int = RUN) -> list[tuple[int, int]]:
        """Where private words stand in it, as places in the text. least: so many words in a row have to be known."""
        with self._lock:
            if not text or not self._open():
                return []
            words, now = _words(text), time.time()
            private = lambda p: now - self._marks.get(p, 0) < KEPT and self._passes.get(p, 0) < now  # noqa: E731
            if 1 < len(words) < RUN:
                return [(words[0][0], words[-1][1])] if private(self._print(("all", *(w for _, _, w in words)))) else []
            hidden = [False] * len(words)
            for first, last, p in self._prints(text):
                if private(p):
                    hidden[first:last] = [True] * (last - first)
            places, i = [], 0
            while i < len(words):
                if not hidden[i]:
                    i += 1
                    continue
                end = i
                while end < len(words) and hidden[end]:
                    end += 1
                if end - i >= least or least == RUN:
                    places.append((words[i][0], words[end - 1][1]))
                i = end
            return places

    def cut(self, text: str, least: int = RUN, spoken: bool = False) -> str:
        """The text without what is private. spoken: lines that begin with "User:" are what they said aloud, which is theirs to say."""
        kept, at = "", 0
        for start, end in self.found(text, least):
            if spoken and text[text.rfind("\n", 0, start) + 1 :].startswith("User:"):
                continue
            kept, at = kept + text[at:start] + CUT, end
        return kept + text[at:] if at else text

    def tidy(self):
        """Once in a while: forget what is older than a month."""
        with self._lock:
            self._open()
            now, file = time.time(), self.folder / MARKS
            left: dict[int, list[str]] = {}
            for p, at in self._marks.items():
                if now - at < KEPT:
                    left.setdefault(int(at), []).append(p)
            if file.exists() and len(self._marks) != sum(map(len, left.values())) or len(self._passes) > 5000:
                new = file.with_suffix(".new")
                new.write_text("".join(json.dumps({"t": t, "m": m}) + "\n" for t, m in left.items()), "utf-8")
                new.replace(file)
                self._at = 1 << 62  # read it again


book = Book(STATE)


# -- the door --------------------------------------------------------------------------------------------------------


class Refused(Exception):
    """This must not leave the user's machines at all."""


def through_the_door(want: dict) -> tuple[dict, int]:
    """(what may go to the cloud, how many places were cut out). Pictures never go."""
    cut = 0

    def clean(text, role: str):
        nonlocal cut
        if not isinstance(text, str):
            return text
        new = book.cut(text, 8 if role in ("system", "developer") else RUN, spoken=role == "user")
        cut += new != text
        return new

    messages = []
    for message in want.get("messages") or []:
        role, content, new = message.get("role", ""), message.get("content"), dict(message)
        if message.get("images"):
            raise Refused("a picture")
        if isinstance(content, list):
            parts = []
            for part in content:
                if part.get("type") not in ("text", "input_text", "thinking"):
                    raise Refused("a picture or a sound")
                parts.append(part | {"text": clean(part["text"], role)} if "text" in part else part)
            new["content"] = parts
        else:
            new["content"] = clean(content, role)
        if message.get("tool_calls"):
            new["tool_calls"] = [_call(c, clean) for c in message["tool_calls"]]
        messages.append(new)
    new = dict(want)
    if "messages" in want:
        new["messages"] = messages
    for key in ("input", "prompt"):
        if isinstance(want.get(key), str):
            new[key] = clean(want[key], "user")
        elif want.get(key):
            raise Refused("something unknown")
    return new, cut


def _call(call: dict, clean) -> dict:
    """A tool call. Its words are JSON, so they are cleaned inside it, or it could not be read any more."""
    asked = call.get("function") or {}
    if not isinstance(asked.get("arguments"), str):
        return call

    def inside(value):
        if isinstance(value, dict):
            return {k: inside(v) for k, v in value.items()}
        return [inside(v) for v in value] if isinstance(value, list) else clean(value, "assistant")

    try:
        words = json.dumps(inside(json.loads(asked["arguments"])), ensure_ascii=False)
    except ValueError:
        words = clean(asked["arguments"], "assistant")
    return call | {"function": asked | {"arguments": words}}
