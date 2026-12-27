"""Shortens the user's chat with the brain while they are away.

OpenClaw replaces the older part of a long chat by a summary. That takes up to a minute, and nothing else can be asked in that chat
meanwhile. So it happens only after some quiet minutes, and stops at once when the user is back: the chat then stays as it was, and
the summary is made the next time.
"""

import asyncio
import json
import os
import time
from pathlib import Path

import httpx
from loguru import logger
from pipecat.services.openclaw.client import collect_result

import lookup

ABOVE = int(os.environ.get("ARCON_TIDY_ABOVE", "24000"))  # tokens; about 11,000 of them are ARCON's instructions
GROWN = 8000  # and it has to have grown this much since the last summary, because a summary leaves about 22,000
MOST = 26000  # what counts as "left by the last summary" at the most, or a long call after it would count as well
AWAY = 300  # quiet seconds
LONGEST = 150  # seconds for one summary
FILE = Path(__file__).parent / "brain" / "state" / "tidied.json"
COMMAND = (
    "/compact This is a personal voice assistant. List every fact the user stated about "
    "themselves, their family, preferences, plans and dates, one per line, word for word. "
    "Leave out small talk."
)


class Tidier:
    def __init__(self, key: str, client):
        self.key = key
        self._new_client = client  # (key) -> a client that may start a summary
        self.used = 0.0  # when the chat was used last; 0: not since ARCON started
        self._looked = 0.0
        self._not_before = 0.0
        self._start: asyncio.Task | None = None
        self._work: asyncio.Task | None = None
        self._client = None

    @property
    def running(self) -> bool:
        return self._start is not None

    async def keep(self, heard, every: float = 20):
        """heard: when somebody last spoke in an open call."""
        while True:
            await asyncio.sleep(every)
            now, used = time.monotonic(), max(self.used, heard())
            if self.used and used > self._looked and now - used > AWAY and now > self._not_before:
                self._looked = now
                try:
                    await self.look()
                except Exception as e:
                    logger.warning(f"Could not shorten the chat: {e!r}")
                    self._not_before = time.monotonic() + 1800
                    self._looked = 0.0

    async def stop(self):
        """The chat is needed now."""
        begun = self.used = time.monotonic()
        if not (start := self._start):
            return
        try:
            run = await asyncio.wait_for(asyncio.shield(start), 3)
            if not run.done:
                await self._client.abort(run, "the user is back")
        except Exception as e:  # when the summary ends first, its line is closed before the answer comes
            if self._start is start:
                logger.warning(f"Could not stop the summary: {e!r}")
        if self._work:
            await asyncio.wait([self._work], timeout=2)
        logger.info(f"The user is back: stopped shortening the chat within {time.monotonic() - begun:.2f} s")

    async def _size(self, client) -> int:
        found = await client._request("sessions.list", {"search": self.key, "limit": 50})
        return next((s.get("totalTokens") or 0 for s in found["sessions"] if s["key"] == self.key), 0)

    @staticmethod
    def _known() -> dict:
        """What the last summary left. OpenClaw only guesses that at first, far too low: "guess". The next answer brings the real size: "left"."""
        try:
            known = json.loads(FILE.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return known if isinstance(known, dict) else {"guess": known}

    async def look(self):
        client = self._new_client(self.key)
        try:
            await client.connect()
            tokens, known = await self._size(client), self._known()
            if "guess" in known:
                if tokens == known["guess"]:
                    return  # nothing was said since
                known = {"left": min(tokens, MOST)}
                FILE.write_text(json.dumps(known), "utf-8")
            left = min(known.get("left", 0), tokens)  # less than was left: the chat was started afresh
            if tokens < (limit := max(ABOVE, left + GROWN)):
                logger.info(f"The chat is {tokens} tokens long, to be shortened from {limit}")
                return
            if time.monotonic() - self.used < AWAY:
                return  # they came back this moment
            logger.info(f"The chat is {tokens} tokens long, shortening it")
            self._client = client
            self._start = asyncio.ensure_future(self._begin(client))
            self._work = asyncio.ensure_future(self._summarise(client))
            await self._work
        finally:
            self._start = self._work = self._client = None
            await client.cleanup()

    async def _begin(self, client):
        await patience(LONGEST)
        return await client.start(COMMAND)

    async def _summarise(self, client):
        begun = time.monotonic()
        try:
            run = await self._start
            try:
                result = await asyncio.wait_for(collect_result(client.events(run)), LONGEST)
            except TimeoutError:
                await client.abort(run, "it takes too long")
                raise
        finally:
            await patience(0)
        logger.info(f"Shortening the chat: {result.status} after {time.monotonic() - begun:.0f} s: {result.summary[:120]}")
        if result.status == "completed":
            FILE.write_text(json.dumps({"guess": await self._size(client)}), "utf-8")
        elif result.status == "failed":
            raise RuntimeError(result.summary[:200])


async def patience(seconds: float):
    """Let relay.py wait for the cloud for longer than usual, or the PC's small model would do it, for minutes."""
    if not lookup.CLOUD:
        return
    try:
        async with httpx.AsyncClient(timeout=3) as http:
            (await http.post(lookup.CLOUD.removesuffix("/v1") + "/patient", params={"seconds": seconds})).raise_for_status()
    except httpx.HTTPError as e:
        logger.warning(f"The relay does not wait for longer: {e!r}")
