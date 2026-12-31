"""The one path that everything ARCON does goes through.

A request gets a number. Whatever is done under a number is done once: asked again, after a lost connection say, the same
number brings the same result. The result is not a sentence but one of four things: done, not done, cannot tell, or waiting for
an answer. A feature that was moved here has a card, writes down what it is about to change, and looks afterwards whether it did.
That note also takes a change back, for 30 days, and says after a restart whether it had happened.

Features that were not moved yet still answer with a sentence. They pass through unchanged, marked as not checked.
"""

import asyncio
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from loguru import logger

import vault

KEPT = 30 * 24 * 3600  # seconds


class How(StrEnum):
    DONE = "done"
    NOT_DONE = "not done"
    CANNOT_TELL = "cannot tell"
    WAITING = "waiting"  # for the user's answer


class Result(tuple):
    """What came of something. It is also the pair (what to say, a note for the brain) that every feature hands back."""

    how: How
    checked: bool

    def __new__(cls, say: str, note: str = "", how: How = How.DONE, checked: bool = True):
        self = super().__new__(cls, (say, note))
        self.how, self.checked = how, checked
        return self

    @property
    def say(self) -> str:
        return self[0]


FAILED = re.compile(r"\b(?:can't|cannot|couldn't|could not|didn't|did not|doesn't let|sorry|failed|there is no|no shortcut|please press|isn't (?:there|connected|running|making))\b", re.I)


def adapted(came, waits: bool) -> Result:
    """The result of a feature that only has a sentence. Nobody looked whether it is true."""
    if isinstance(came, Result):
        return came if not waits or came.how == How.WAITING else Result(*came, How.WAITING, came.checked)
    say, note = (came, "") if isinstance(came, str) else came
    if isinstance(say, Result):
        return adapted(say, waits)
    return Result(say, note, How.WAITING if waits else How.NOT_DONE if FAILED.search(say or "") else How.DONE, checked=False)


@dataclass(frozen=True)
class Card:
    """What there is to know about a feature before using it."""

    ability: str
    does: tuple[str, ...]
    can: str
    limits: str
    where: str  # "pc", "phone" or "here": where ARCON's own code runs
    risk: str  # "looks", "undo" (can be taken back), "others" (somebody else sees it) or "final"
    within: float  # seconds
    private: bool = False
    look: Callable[[dict], Awaitable[bool | None]] | None = None  # a change: True if it is there, False if all is as before, None if neither
    undo: Callable[[dict], Awaitable[bool]] | None = None  # False: something else has changed it since
    check: bool = False  # the runner looks once more before "done" is said; False for those that look themselves
    failed: str = "I tried, but it didn't take. It is as it was."


class NotWritten(OSError):
    """A file is not what it should be after writing it."""


cards: dict[tuple[str, str], Card] = {}
# What can be done but not looked at, and why. A test reads this: every action has a card or stands here.
UNSEEN: dict[str, str] = {}


def card(**about):
    new = Card(**about)
    cards.update({(new.ability, do): new for do in new.does})


# -- the book ------------------------------------------------------------------------------------------------------


class Book:
    """What was done, on this machine's disk. No words of the user's stay in it, but a change keeps how it was, to take it back."""

    def __init__(self, file: Path):
        self.file, self._lock, self._db = file, threading.Lock(), None

    def _run(self, order: str, *values) -> list[sqlite3.Row]:
        with self._lock:
            if not self._db:
                self._db = sqlite3.connect(self.file, check_same_thread=False, isolation_level=None)
                self._db.row_factory = sqlite3.Row
                self._db.execute("PRAGMA journal_mode=WAL")
                self._db.execute("PRAGMA synchronous=NORMAL")  # survives the end of the program, which is what happens
                self._db.execute(
                    "CREATE TABLE IF NOT EXISTS jobs (number TEXT PRIMARY KEY, ability TEXT, do TEXT, there INT, wish TEXT, change TEXT, "
                    "how TEXT, checked INT, undo INT DEFAULT 0, heard REAL, started REAL, ended REAL, told REAL)"
                )
                self._db.execute("DELETE FROM jobs WHERE started < ?", (time.time() - KEPT,))
                with suppress(OSError):
                    self.file.chmod(0o600)
            return self._db.execute(order, values).fetchall()

    def begin(self, number: str, ability: str, do: str, there: bool, wish: str, heard: float):
        self._run("INSERT INTO jobs (number, ability, do, there, wish, heard, started) VALUES (?,?,?,?,?,?,?)", number, ability, do, int(there), wish, heard, time.time())

    def end(self, number: str, result: Result, undo: bool | None = None):
        self._run(
            "UPDATE jobs SET how=?, checked=?, undo=COALESCE(?, undo), ended=COALESCE(ended, ?), wish='' WHERE number=?",
            result.how, int(result.checked), None if undo is None else int(undo), time.time(), number,
        )  # fmt: skip

    def changes(self, number: str, change: list[dict]):
        self._run("UPDATE jobs SET change=? WHERE number=?", json.dumps(change, ensure_ascii=False), number)

    def told(self, number: str):
        self._run("UPDATE jobs SET told=? WHERE (number=? OR number LIKE ?) AND told IS NULL", time.time(), number, f"{number}.%")

    def under(self, number: str) -> list[sqlite3.Row]:
        """This one and what was done for it, the outermost first."""
        return self._run("SELECT * FROM jobs WHERE number=? OR number LIKE ? ORDER BY length(number), rowid", number, f"{number}.%")

    def undoable(self, ability: str = "", within: float = KEPT) -> list[sqlite3.Row]:
        return self._run("SELECT * FROM jobs WHERE undo=1 AND started > ? AND (?='' OR ability=?) ORDER BY started DESC, rowid DESC LIMIT 20", time.time() - within, ability, ability)

    def others_since(self, when: float, ability: str) -> list[sqlite3.Row]:
        return self._run("SELECT number FROM jobs WHERE started > ? AND ability != ? AND how = 'done' LIMIT 1", when, ability)

    def spent(self, number: str):
        self._run("UPDATE jobs SET undo=0, change=NULL WHERE number=?", number)

    def unfinished(self, within: float) -> list[sqlite3.Row]:
        """What the end of the program cut off, and nobody else takes up. Pieces of work ("...-3") are taken up by tasks.py."""
        return self._run("SELECT * FROM jobs WHERE how IS NULL AND wish != '' AND started > ? AND number NOT LIKE '%-%' ORDER BY started", time.time() - within)


book = Book(Path(os.environ.get("ARCON_BOOK") or vault.STATE / "jobs.db"))  # ARCON_BOOK: for tests
_results: OrderedDict[str, Result] = OrderedDict()  # with their words, only in memory
_going: dict[str, asyncio.Future] = {}


def _keep(number: str, result: Result):
    _results[number] = result
    while len(_results) > 200:
        _results.popitem(last=False)


def _safely(what: Callable, *values):
    """The book must never be the reason that something is not done."""
    try:
        return what(*values)
    except sqlite3.Error as e:
        logger.warning(f"The book of what was done could not be used: {e!r}")
        return None


# -- requests -------------------------------------------------------------------------------------------------------


class Scope:
    """One request. What is done for it gets numbers from it, in the same order each time."""

    def __init__(self, number: str, wish: str = "", heard: float = 0.0):
        self.number, self.wish, self.heard = number, wish, heard or time.time()
        self.count, self.result, self.change = 0, None, []
        self.can_undo = False

    def take(self) -> str:
        self.count += 1
        return f"{self.number}.{self.count}"


_scope: ContextVar[Scope | None] = ContextVar("request", default=None)


@contextmanager
def request(number: str = "", wish: str = "", heard: float = 0.0):
    """What is begun in here belongs to one request. wish: their words, kept only until it is over."""
    scope = Scope(number or uuid.uuid4().hex[:16], wish, heard)
    token = _scope.set(scope)
    try:
        yield scope
    finally:
        _scope.reset(token)


def next_number() -> str:
    """For another machine that does the rest under this number."""
    scope = _scope.get()
    return scope.number if scope else uuid.uuid4().hex[:16]


def about_to(key: str, was, now, **more):
    """A moved feature tells what it is going to change, before it does. The same key again is the same change going on."""
    scope = _scope.get()
    if not scope:
        return
    same = next((c for c in scope.change if c["key"] == key), None)
    if same:
        same["now"] = now
        if same["was"] is None:
            same["was"] = was
    else:
        scope.change.append({"key": key, "was": was, "now": now, **more})
    _safely(book.changes, scope.number, scope.change)


def can_undo():
    """The other machine changed something, and can take it back."""
    if scope := _scope.get():
        scope.can_undo = True


def seen_later(how: How):
    """What came of something that had not shown yet when its answer was given, like an app that was starting."""
    if scope := _scope.get():
        _safely(book.end, scope.number, Result("", how=how))


async def run(ability: str, do: str, work: Callable[[], Awaitable], waits: Callable[[], bool] = lambda: False, there: bool = False) -> Result:
    """Do something once. waits: whether it has asked the user something. there: another machine does it."""
    outer = _scope.get() or Scope(uuid.uuid4().hex[:16])
    number = outer.take()
    if number in _going:
        return await asyncio.shield(_going[number])
    if number in _results:
        logger.info(f"{ability} {do} was done already under this number")
        return _results[number]
    if (rows := _safely(book.under, number)) and rows[0]["number"] == number:
        result = await settle(number)
        logger.info(f"{ability} {do} was begun before under this number: {result.how}")
        return result if result.say else Result(SETTLED[result.how], "", result.how, result.checked)
    about = None if there else cards.get((ability, do))
    scope = Scope(number, outer.wish, outer.heard)
    _safely(book.begin, number, ability, do, there, outer.wish, outer.heard)
    carried = _carry(about, scope, ability, do, work, waits)
    if not about:
        result = await carried
    else:  # what has begun to change something is finished, whoever hangs up
        job = _going[number] = asyncio.ensure_future(carried)
        job.add_done_callback(lambda j: (_going.pop(number, None), j.cancelled() or j.exception()))
        result = await asyncio.shield(job)
    outer.result, outer.can_undo = result, outer.can_undo or scope.can_undo
    return result


SETTLED = {
    How.DONE: "That is done already.",
    How.NOT_DONE: "That was not done.",
    How.CANNOT_TELL: "I can't tell whether that worked, so please have a look.",
    How.WAITING: "That still waits for your answer.",
}


async def _carry(about: Card | None, scope: Scope, ability: str, do: str, work, waits) -> Result:
    token, how, result = _scope.set(scope), How.CANNOT_TELL, None
    try:
        async with asyncio.timeout(about.within if about else None):
            result = adapted(await work(), waits())
            if about and about.check and scope.change and result.how == How.DONE:
                result = await _confirmed(about, scope.change, result)
    except TimeoutError:
        if not about:
            raise
        logger.warning(f"{ability} {do} took longer than {about.within:.0f} s")
        result = await _looked(about, scope.change)
        result = Result("That took too long, but it is done." if result.how == How.DONE else "That took too long and was not done." if result.how == How.NOT_DONE else SETTLED[How.CANNOT_TELL], "", result.how)
    except ValueError:  # it leaves something open, and this asks for it
        how = How.WAITING
        raise
    except asyncio.CancelledError:
        raise
    except NotWritten as e:
        logger.warning(f"{ability} {do}: a page could not be written")
        result = Result(f"I couldn't save that. The page {e} didn't take it.", how=(await _looked(about, scope.change)).how if about else How.NOT_DONE)
        result = result if result.how != How.DONE else Result(SETTLED[How.DONE])
    except OSError as e:
        how = How.NOT_DONE if type(e).__name__ == "NotHere" and not scope.change else (await _looked(about, scope.change)).how
        raise
    except Exception:
        how = (await _looked(about, scope.change)).how
        raise
    else:
        how = result.how
    finally:
        _scope.reset(token)
        if result is None:
            _safely(book.end, scope.number, Result("", "", how, checked=False))
    scope.can_undo = scope.can_undo or bool(about and about.undo and scope.change and result.how == How.DONE)
    _keep(scope.number, result)
    _safely(book.end, scope.number, result, scope.can_undo)
    return result


async def _confirmed(about: Card, change: list[dict], result: Result) -> Result:
    """What the feature says, if a look agrees with it. Some things take a moment to show."""
    for wait in (0, 0.1, 0.3, 0.6):
        await asyncio.sleep(wait)
        if (seen := (await _looked(about, change)).how) == How.DONE:
            return Result(*result)
    logger.warning(f"{about.ability} said it was done, but it is {seen}")
    return Result(about.failed if seen == How.NOT_DONE else SETTLED[How.CANNOT_TELL], how=seen)


async def _looked(about: Card | None, change: list[dict]) -> Result:
    """What became of a change, by looking."""
    if not about or not about.look:
        return Result("", how=How.CANNOT_TELL)
    if not change:
        return Result("", how=How.NOT_DONE)  # it did not get as far as that
    seen = []
    for one in change:
        try:
            seen.append(await about.look(one))
        except Exception as e:
            logger.info(f"Could not look at {about.ability}: {type(e).__name__}")
            seen.append(None)
    return Result("", how=How.DONE if all(s is True for s in seen) else How.NOT_DONE if all(s is False for s in seen) else How.CANNOT_TELL)


async def _nobody(_number: str) -> Result:
    return Result("", how=How.CANNOT_TELL)


ask_there: Callable[[str], Awaitable[Result]] = _nobody  # what became of a number on the PC; far.py puts its own here
undo_there: Callable[[str], Awaitable[bool | None]] = _nobody


async def settle(number: str) -> Result:
    """What became of a request that was cut off, by a restart or a lost connection. Nothing is done here, it only looks."""
    if job := next((j for n, j in list(_going.items()) if n == number or n.startswith(f"{number}.")), None):
        await asyncio.wait([job], timeout=6)
    rows = _safely(book.under, number)
    if rows is None:
        return Result("", how=How.CANNOT_TELL)
    if not rows:
        return Result("", how=How.NOT_DONE)
    outermost = [r for r in rows if len(r["number"]) == len(rows[0]["number"])]
    found = []
    for row in outermost:
        if row["how"]:
            found.append(_results.get(row["number"]) or Result("", how=How(row["how"]), checked=bool(row["checked"])))
            continue
        result = await ask_there(row["number"]) if row["there"] else await _looked(cards.get((row["ability"], row["do"])), json.loads(row["change"] or "[]"))
        if result.how != How.CANNOT_TELL or not row["there"]:
            _safely(book.end, row["number"], Result("", "", result.how), bool(row["change"]) and result.how == How.DONE)
        found.append(result)
    if len(found) == 1:
        return found[0]
    ways = {r.how for r in found}
    return Result("", how=ways.pop() if len(ways) == 1 else How.CANNOT_TELL)


def told(number: str):
    """The user has heard what came of it."""
    _safely(book.told, number)


def cut_off(within: float = 12 * 3600) -> list[tuple[str, str]]:
    """(number, wish) of what a restart cut off and no piece of work remembers."""
    return [(r["number"], r["wish"]) for r in _safely(book.unfinished, within) or []]


# -- taking it back --------------------------------------------------------------------------------------------------


async def undo_number(number: str) -> bool | None:
    """Take back what was done under a number. False: it was changed since, so it was left alone. None: it cannot be told or reached."""
    ways = []
    for row in reversed(_safely(book.under, number) or []):
        if not row["undo"]:
            continue
        if row["there"]:
            came = await undo_there(row["number"])
            ways.append(came if isinstance(came, bool) else None)
        elif about := cards.get((row["ability"], row["do"])):
            for one in reversed(json.loads(row["change"] or "[]")):
                try:
                    ways.append(await about.undo(one))
                except Exception as e:
                    logger.warning(f"Could not take back {row['ability']} {row['do']}: {e!r}")
                    ways.append(None)
        if ways and ways[-1] is not None:
            _safely(book.spent, row["number"])
    return None if not ways or None in ways else all(ways)


NAMES = {"Music": "the volume", "Phone": "your phone's volume", "Notes": "your notes and lists", "Agenda": "your calendar", "Counts": "your counts", "Routines": "your routines", "Messages": "your contacts", "Writing": "your text", "Computer": "that", "Settings": "that"}


def newest(ability: str, within: float = KEPT, fits: Callable[[dict], bool] = lambda change: True) -> tuple[str, list[dict]]:
    """(number, changes) of the newest change that can be taken back, or ("", [])."""
    for row in _safely(book.undoable, ability, within) or []:
        change = json.loads(row["change"] or "[]")
        if change and any(map(fits, change)):
            return row["number"], change
    return "", []


def newer_than(number: str, ability: str) -> bool:
    """Whether another ability has done something since, so that "undo that" cannot mean this one."""
    rows = _safely(book.under, number)
    return bool(rows and _safely(book.others_since, rows[0]["started"], ability))


async def undo_last(ability: str = "", within: float = KEPT) -> Result:
    """Take back the newest change there is, also one from before a restart."""
    rows = _safely(book.undoable, ability, within) or []
    rows = [r for r in rows if r["number"].count(".") == 1] or rows
    if not rows:
        return Result("There is nothing I can take back.", how=How.NOT_DONE)
    name, piece = NAMES.get(rows[0]["ability"], "that"), rows[0]["number"].split("-")[0]
    together = [r for r in rows if "-" in r["number"] and r["number"].split("-")[0] == piece] or rows[:1]  # all that one message changed
    if len({r["ability"] for r in together}) > 1:
        name = "that"
    ways = [await undo_number(r["number"]) for r in together]
    back = None if None in ways else all(ways)
    if back:
        return Result(f"I put {name} back as {'they were' if name.endswith(('lists', 'counts', 'routines', 'contacts')) else 'it was'}.")
    if back is False:
        return Result(f"{name[:1].upper()}{name[1:]} changed again since then, so I left everything as it is.", how=How.NOT_DONE)
    return Result(f"I couldn't put {name} back.", how=How.CANNOT_TELL)
