"""What ARCON's app on the PC draws around the orb: the tasks with their finished steps, and a question that waits.

It also keeps what was said lately, so that the app shows one conversation, whichever device it was on. That file stays at
home, like the notes.
"""

import asyncio
import json
import os
import re
import time
from datetime import datetime

from loguru import logger

import research
import vault
from tasks import Work, desk

FILE = vault.STATE / "conversation.json"
KEPT = 200  # lines
FRESH = 6  # seconds a finished task is still on the board, so that the app can show how it ends


def short(text: str, most: int) -> str:
    text = " ".join(text.split()).strip(" .")
    if len(text) > most:
        text = text[:most].rsplit(" ", 1)[0].rstrip(",.;:") + "..."
    return text[:1].upper() + text[1:]


def step(text: str) -> str:
    """A finished step without what came of it: that may be private, and it is long."""
    return short(re.split(r": |\?", text, maxsplit=1)[0], 46)


def line(work: Work) -> dict:
    name = re.sub(r"^(?:the|your|a|an) ", "", work.name) or (work.goal or work.at or work.title)
    state = "wait" if work.waits else {"running": "run", "done": "done", "failed": "failed"}.get(work.status, "stopped")
    return {"id": str(work.id), "name": short(name, 34), "did": [step(d) for d in work.did[-6:]], "count": len(work.did), "now": step(work.at) or "Getting started", "state": state, "note": work.page}


def tasks() -> list[dict]:
    """What is going on, and what has ended just now."""
    now, found = time.time(), []
    for work in desk.works:
        if work.status == "running":
            shown = work.goal or work.aside or work.at and now - work.began > 0.8  # most requests are done before anyone could read them
        else:
            shown = now - work.ended < FRESH and (work.goal or work.ended - work.began > 2)
        if shown:
            found.append(line(work))
    if report := research.desk.now:
        found.append({"id": "report", "name": short(report.topic, 34), "did": [], "count": 0, "now": short(report.step, 46), "state": "run", "note": ""})
    return found[-8:]


def choices(skill) -> list[str]:
    """The answers a question of this ability can have. None of them for a question like "What should I note?"."""
    if not (question := getattr(skill, "question", None)):
        return list(getattr(skill, "choices", []))  # the PC asked it, for the home server
    if among := question.get("among"):
        return [short(str(name), 28) for name in among]
    return [] if question.get("do") in ("named", "write") else ["Yes", "No"]


async def keep(brain, skills: list):
    """Tell the app of one call what changes on the board, for as long as the call lasts."""
    last, told = None, desk.shown
    while True:
        try:
            new = {"tasks": tasks(), "ask": next((c for s in skills if (c := choices(s))), [])}
            if new != last:
                brain.tell({"board": new})
                last = new
            if desk.shown != told:  # "What are you working on?"
                told = desk.shown
                brain.tell({"show": "tasks"})
        except Exception as e:
            logger.warning(f"The board: {e!r}")
        await asyncio.sleep(0.4)


class Conversation:
    """What was said lately, on all devices."""

    def __init__(self):
        self._lines: list[dict] | None = None

    def lines(self) -> list[dict]:
        if self._lines is None:
            try:
                self._lines = json.loads(FILE.read_text("utf-8"))
            except (OSError, ValueError):
                self._lines = []
        return self._lines

    def add(self, who: str, text: str, instead: bool = False):
        """instead: it takes the place of the last line, if that was theirs too: the first half of the same sentence."""
        if not (text := text.strip()):
            return
        before = self.lines()
        if instead and before and before[-1]["who"] == who:
            before = before[:-1]
        self._lines = [*before, {"who": who, "text": text[:4000], "at": round(datetime.now().timestamp() * 1000)}][-KEPT:]
        self._save()

    def clear(self):
        self._lines = []
        self._save()

    def _save(self):
        try:
            new = FILE.with_suffix(".new")
            new.write_text(json.dumps(self._lines, ensure_ascii=False), "utf-8")
            os.replace(new, FILE)
        except OSError as e:
            logger.warning(f"Could not keep the conversation: {e!r}")


conversation = Conversation()
