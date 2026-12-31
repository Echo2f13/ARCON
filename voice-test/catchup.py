"""ARCON's small books when the machines change places.

The home server owns them: plans in the rough book, promises, learned words, what the user wants to hear about, how fast ARCON
speaks, finished tasks, and the user's voice. The PC keeps a fresh copy. While the server is away the PC works with that copy, and
its own books lie aside. When the server is back it gets only what changed, one entry at a time. If both changed the same entry,
the newer one counts, and the other is kept in set-aside.jsonl. Notes, lists, dates and counts are pages in Obsidian, which
brings them along by itself.
"""

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

STATE = Path(os.environ.get("ARCON_BOOKS") or Path(__file__).resolve().parent / "brain" / "state")
OWN = STATE / "books-own.json"  # on the PC: its own books, while it works with the server's
BASE = STATE / "books-borrowed.json"  # on the PC: the server's, as they were when it took over
ASIDE = STATE / "set-aside.jsonl"

Parts = dict[str, object]  # the entries of a book, each under a name of its own


@dataclass
class Book:
    file: str
    parts: Callable[[object], Parts]
    whole: Callable[[Parts], object]
    empty: object
    reload: Callable[[], None] = lambda: None  # the running ARCON reads it again


def _listed(entries: list, name: Callable[[dict], str]) -> Parts:
    return {name(e): e for e in entries}


def _rough(data) -> Parts:
    return _listed(data["entries"], lambda e: f"e {e['at']:.4f} {e['kind']} {e['text'][:60]}") | {f"v {k}": v for k, v in data["values"].items()}


BOOKS: dict[str, Book] = {
    "rough": Book(
        "rough.json", _rough,
        lambda p: {"entries": sorted((v for k, v in p.items() if k[0] == "e"), key=lambda e: e["at"]), "values": {k[2:]: v for k, v in p.items() if k[0] == "v"}},
        {"entries": [], "values": {}},
    ),
    "open": Book("open.json", lambda d: _listed(d, lambda e: f"{e['at']:.4f}"), lambda p: sorted(p.values(), key=lambda e: e["at"])[-12:], []),
    "words": Book(
        "words.json",
        lambda d: {f"w {w.lower()}": w for w in d["words"]} | {f"s {k}": v for k, v in d["swaps"].items()},
        lambda p: {"words": [v for k, v in p.items() if k[0] == "w"], "swaps": {k[2:]: v for k, v in p.items() if k[0] == "s"}},
        {"words": [], "swaps": {}},
    ),
    "manner": Book("manner.json", lambda d: {k: v for k, v in d.items() if k != "greeted"}, dict, {}),
    "speed": Book("speed.json", lambda d: {} if d is None else {"speed": d}, lambda p: p.get("speed", 1.0), None),
}  # fmt: skip


def read(name: str):
    try:
        return json.loads((STATE / BOOKS[name].file).read_text("utf-8"))
    except (OSError, ValueError):
        return json.loads(json.dumps(BOOKS[name].empty))


def _write(file: Path, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    new = file.with_suffix(".new")
    new.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    os.replace(new, file)


def put(name: str, data):
    if name == "manner":
        data = {**{k: v for k, v in read(name).items() if k == "greeted"}, **data}  # each machine's own
    _write(STATE / BOOKS[name].file, data)
    BOOKS[name].reload()


def _json(file: Path) -> dict:
    try:
        return json.loads(file.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def all_books() -> dict:
    return {name: read(name) for name in BOOKS}


def _changed(name: str) -> float:
    file = STATE / BOOKS[name].file
    return file.stat().st_mtime if file.exists() else 0.0


# -- on the PC ---------------------------------------------------------------------------------------


def borrowed() -> bool:
    return BASE.exists()


def borrow(books: dict):
    """The server is away: work with its books. Doing it twice changes nothing."""
    if borrowed() or not books:
        return
    _write(OWN, all_books())
    _write(BASE, {"books": books, "at": time.time()})
    for name in BOOKS:
        if name in books:
            put(name, books[name])
    logger.info("Working with the server's books")


def since() -> float:
    """When the PC took the books; 0 if it has not."""
    return _json(BASE).get("at", 0.0)


def news() -> dict:
    """What changed here since then: {book: {"was": ..., "now": ..., "at": when}}."""
    base = _json(BASE).get("books", {})
    found = {}
    for name, was in base.items():
        if name in BOOKS and (now := read(name)) != was and BOOKS[name].parts(now) != BOOKS[name].parts(was):
            found[name] = {"was": was, "now": now, "at": _changed(name)}
    return found


def give_back():
    """The server has it all: this PC's own books come back."""
    if not borrowed():
        return
    for name, data in _json(OWN).items():
        if name in BOOKS:
            put(name, data)
    BASE.unlink(missing_ok=True)
    OWN.unlink(missing_ok=True)


# -- on the server -----------------------------------------------------------------------------------

GONE = object()


def merged(was: Parts, here: Parts, there: Parts, here_newer: bool) -> tuple[Parts, dict]:
    """(what counts from now on, what lost against a newer change)"""
    result, lost = {}, {}
    for key in [*here, *(k for k in there if k not in here)]:
        a, b, c = (p.get(key, GONE) for p in (was, here, there))
        if c == a or b == c:
            value = b
        elif b == a:
            value = c
        else:  # both changed it
            value, other = (b, c) if here_newer else (c, b)
            lost[key] = None if other is GONE else other
        if value is not GONE:
            result[key] = value
    return result, lost


def take(news: dict):
    """What the PC changed while this server was away."""
    for name, one in news.items():
        if name not in BOOKS:
            continue
        book = BOOKS[name]
        was, here, there = (book.parts(x) for x in (one["was"], read(name), one["now"]))
        result, lost = merged(was, here, there, _changed(name) > one["at"])
        if lost:
            with ASIDE.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"at": time.time(), "book": name, "lost": lost}, ensure_ascii=False) + "\n")
        if result != here:
            put(name, book.whole(result))
        logger.info(f"The PC changed {name}: {len(set(there) ^ set(was))} entries came or went, {len(lost)} were changed on both sides")
