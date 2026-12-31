"""Who comes first on the PC's graphics card: hearing and speaking, then the model for private questions, then the rest.

The card has 8 GB, and a game wants most of it. While a game fills the screen the private model gives its 4 GB back and comes only
when it is asked, for a minute. What does not have to stay at home goes to the cloud meanwhile. Hearing and speaking always stay;
if one of them finds no room, the others have to go, and it tries once more.
"""

import asyncio
import re
import time
from collections.abc import Callable

import httpx
from loguru import logger

import interpret
import lookup

NO_ROOM = re.compile(r"out of memory|failed to allocate|bad ?alloc|BFCArena|CUDA_ERROR_OUT|not enough (?:gpu )?memory", re.I)
AFTER = 40  # seconds after a game until the model comes back, because a game often only loads its next part
_not_before = 0.0


def loaded() -> list[str]:
    """The models that Ollama keeps on the card."""
    found = httpx.get(f"{lookup.OLLAMA}/api/ps", timeout=2).raise_for_status().json()["models"]
    return [m["name"] for m in found if m.get("size_vram")]


def make_room() -> list[str]:
    """Take the private model off the card. It comes back when it is asked something. Returns what went."""
    gone = []
    try:
        for name in loaded():
            httpx.post(f"{lookup.OLLAMA}/api/generate", json={"model": name, "keep_alive": 0}, timeout=5).raise_for_status()
            gone.append(name)
        for _ in range(20):  # it takes a moment
            if not gone or not loaded():
                break
            time.sleep(0.1)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        logger.warning(f"Could not make room on the graphics card: {type(e).__name__}")
    return gone


def first(work: Callable, *args, **kwargs):
    """Hearing or speaking: if the card is full, whatever else is there has to go."""
    global _not_before
    try:
        return work(*args, **kwargs)
    except Exception as e:
        if not NO_ROOM.search(str(e)) or time.monotonic() < _not_before:
            raise
        _not_before = time.monotonic() + 5
        logger.warning(f"No room on the graphics card for hearing or speaking, so the private model goes: {make_room() or 'nothing was there'}")
        return work(*args, **kwargs)


async def come_back():
    """Load the private model again, with the same settings as every question has."""
    await lookup.web().post(f"{lookup.OLLAMA}/api/generate", json={"model": lookup.LOCAL_MODEL, "keep_alive": "30m", "options": {"num_ctx": 32768}}, timeout=60)


class Games:
    def __init__(self, full: Callable[[], str]):
        self._full = full
        self._seen = 0  # looks in a row that showed a game
        self._over = 0.0
        self.gone: list[str] = []

    async def look(self, now: float):
        """Twice in a row, because some windows fill the screen only for a moment."""
        if await asyncio.to_thread(self._full) == "game":
            self._seen, self._over = self._seen + 1, 0.0
            if self._seen == 2:
                lookup.gaming = True
                self.gone = await asyncio.to_thread(make_room)
                if not interpret.in_use():
                    interpret.put_away()
                logger.info(f"A game has begun, so these gave their memory back: {', '.join(self.gone) or 'none'}")
            return
        self._seen = 0
        if not lookup.gaming:
            return
        self._over = self._over or now
        if now - self._over >= AFTER:
            lookup.gaming, self._over = False, 0.0
            logger.info("The game is over")
            if self.gone:
                self.gone = []
                await come_back()

    async def keep(self, every: float = 4):
        while True:
            await asyncio.sleep(every)
            try:
                await self.look(time.monotonic())
            except Exception as e:
                logger.warning(f"Could not look whether a game is on: {e!r}")
