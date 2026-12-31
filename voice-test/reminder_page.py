"""The page "Reminders" in the user's Obsidian vault. It works in both directions.

ARCON's scheduler stays the one that keeps time. After every change ARCON writes the page anew. When the user changes
the page (ticks a reminder, deletes its line, moves its time, writes a new one), ARCON does the same to its reminders.
"""

import asyncio
import json
import re
import time
from datetime import datetime

from loguru import logger

import vault

STATE = vault.STATE / "reminders-page.json"
HEAD = """# Reminders

ARCON keeps this page up to date, and you can change it too:

- To cancel a reminder, tick it or delete its line. One that repeats ends only when you delete its line.
- To move one, change its day or time.
- To add one, write a line like `- [ ] call the bank tomorrow at 9`.
"""
LINE = re.compile(r"^\s*[-*] \[(?P<done>[ xX])\] (?P<rest>.*?)(?:\s+\^r-(?P<id>[\w-]+))?\s*$")
WHEN = re.compile(r"^(?P<day>\d{4}-\d\d-\d\d) (?P<time>\d\d?:\d\d)\s+(?P<what>.+)$")
AGAIN = 3600  # seconds: a line the user wrote comes back when another device still had the old page, and is not a second reminder
ASKS = "\u2753"  # the mark behind a line that ARCON did not understand
# Seconds without a change before ARCON reads the page. A tick is done at once; a line that is gone may be on its way to another
# place on the page; and somebody may still be typing "at 1" of "at 11".
TICKED, DELETED, TYPING = 2, 4, 8
LOOK = 1.0  # seconds between two looks at the file
MOST_DONE = 30


def plain(what: str) -> str:
    """ "to call your mum" -> "call your mum"."""
    return re.sub(r"^(to|about) ", "", what)


def line_of(job: dict) -> str:
    """How a reminder is written on the page, without its mark."""
    if job["displayName"] != "once":
        return f"{job['displayName']}: {plain(job['name'])}"
    # Once its time has come, OpenClaw no longer has a next time for it.
    due = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000) if job["state"].get("nextRunAtMs") else datetime.fromisoformat(job["schedule"]["at"]).astimezone()
    return f"{due:%Y-%m-%d %H:%M} {plain(job['name'])}"


def mark(job: dict) -> str:
    return re.sub(r"[^\w-]", "", job["id"])


class Page:
    def __init__(self, reminders):
        self._reminders = reminders  # reminders.py
        self._changed = asyncio.Event()  # ARCON changed a reminder
        self._spoken: list[str] = []  # lines for "Done"
        self._taken: dict[str, float] = {}  # lines the user wrote that became reminders, and when
        try:
            self._known: dict[str, str] = json.loads(STATE.read_text("utf-8"))
        except (OSError, ValueError):
            self._known = {}  # mark -> line, as ARCON wrote them last

    def changed(self):
        self._changed.set()

    def spoken(self, job: dict):
        if not job["name"].endswith("timer"):
            self._spoken.append(f"- [x] {line_of(job)}")
        self.changed()

    async def keep(self):
        """Runs as long as ARCON does."""
        self._changed.set()
        seen = 0.0
        while True:
            try:
                async with asyncio.timeout(LOOK):
                    await self._changed.wait()
            except TimeoutError:
                pass
            file = vault.page(vault.REMINDERS)
            at = file.stat().st_mtime if file.exists() else 0.0
            if at == seen and not self._changed.is_set():
                continue
            if at != seen and time.time() - at < TYPING and time.time() - at < self._settled(await asyncio.to_thread(vault.read, file)):
                await asyncio.sleep(0.3)  # without this nothing else in ARCON could go on while it waits
                continue
            try:
                self._changed.clear()
                await self.sync()
                seen = file.stat().st_mtime if file.exists() else 0.0
            except Exception as e:
                logger.warning(f"Could not keep the reminders page: {e!r}")
                await asyncio.sleep(20)
                self._changed.set()

    def _settled(self, text: str) -> float:
        """How long this page has to stay as it is before it is read."""
        lines = [m for line in text.splitlines() if (m := LINE.match(line))]
        if any(m["done"] == " " and m["rest"].strip() and (not m["id"] or m["rest"].strip() != self._known.get(m["id"], m["rest"].strip())) and not m["rest"].rstrip().endswith(ASKS) for m in lines):
            return TYPING
        return DELETED if set(self._known) - {m["id"] for m in lines} else TICKED

    async def sync(self):
        """Do what the user changed on the page, then write it anew."""
        file = vault.page(vault.REMINDERS)
        text = await asyncio.to_thread(vault.read, file)
        waiting = {mark(j): j for j in await self._reminders.waiting() if not j["name"].endswith("timer")}
        unclear: list[str] = []
        done = [line for line in text.splitlines() if (m := LINE.match(line)) and m["done"] != " " and not m["id"]]
        if text.strip() and text.lstrip().startswith("# Reminders"):
            lines = [m for line in text.splitlines() if (m := LINE.match(line))]
            unclear, ticked = await self._read_changes(lines, waiting)
            done += ticked
        waiting = {mark(j): j for j in await self._reminders.waiting() if not j["name"].endswith("timer")}
        done += [line for line in self._spoken if line not in done]
        self._spoken = []
        new = self._write(waiting, unclear, done[-MOST_DONE:])
        if new != text:
            await asyncio.to_thread(vault.write, file, new)
        self._known = {key: line_of(job) for key, job in waiting.items()}
        STATE.write_text(json.dumps(self._known), "utf-8")

    async def _read_changes(self, lines: list[re.Match], waiting: dict[str, dict]) -> tuple[list[str], list[str]]:
        """(lines ARCON did not understand, lines that are done now)."""
        unclear, ticked, there = [], [], {m["id"] for m in lines if m["id"]}
        gone = [key for key in self._known if key in waiting and key not in there]
        if len(gone) > 2 and len(gone) == len(self._known):
            # A page that lost everything at once is more likely a fault of a sync than a wish.
            logger.warning("The reminders page was empty, so I wrote it anew and cancelled nothing")
            gone = []
        for key in gone:
            await self._reminders.cancel(waiting[key])
            logger.info("Reminder cancelled on the page")
        for m in lines:
            job, rest = waiting.get(m["id"] or ""), m["rest"].strip()
            if m["id"]:
                if not job:
                    continue  # spoken or cancelled in the meantime
                if m["done"] != " " and job["displayName"] == "once":
                    await self._reminders.cancel(job)
                    ticked.append(f"- [x] {line_of(job)}")
                elif m["done"] == " " and rest != self._known.get(m["id"], line_of(job)) and not await self._change(job, rest):
                    unclear.append(f"- [ ] {rest.removesuffix(ASKS).strip()} {ASKS}")
            elif m["done"] == " " and rest:
                self._taken = {line: at for line, at in self._taken.items() if time.time() - at < AGAIN}
                if rest in self._taken:
                    logger.info("An old copy of the reminders page came back; its new line is known already")
                    continue
                if not rest.endswith(ASKS) and await self._reminders.from_page(rest, None):
                    self._taken[rest] = time.time()
                else:
                    unclear.append(f"- [ ] {rest.removesuffix(ASKS).strip()} {ASKS}")
        return unclear, ticked

    async def _change(self, job: dict, rest: str) -> bool:
        return await self._reminders.from_page(rest, job)

    def _write(self, waiting: dict[str, dict], unclear: list[str], done: list[str]) -> str:
        lines = [HEAD, "## Waiting", ""]
        lines += [f"- [ ] {line_of(job)} ^r-{key}" for key, job in waiting.items()] + unclear or ["Nothing right now."]
        if unclear:
            lines += ["", f"Lines with {ASKS} have no time that I understand, or one that is over. Change the line and delete the sign."]
        if done:
            lines += ["", "## Done", "", *done]
        return "\n".join(lines) + "\n"
