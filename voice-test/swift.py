"""Short answers without a wait: what ARCON's voice said once, it can say again at once.

On the home server's processor the voice needs 0.7 to 1.5 seconds for "Bluetooth is off, sir.". So short sentences are kept
in memory, and the common ones are made before anybody asks. Nothing is written to a file.
"""

import asyncio
import re
import time
from collections import OrderedDict
from collections.abc import Callable

import numpy as np
from loguru import logger

import manner

SHORT = 90  # characters; longer sentences hardly ever come twice
MOST = 240  # sentences, about 100 KB each

SWITCHED = ["Do not disturb", "Bluetooth", "Wi-Fi", "Location", "Mobile data", "Flashlight", "Dark mode", "Battery saver", "Auto-rotate", "Airplane mode"]
SAID = ["Done.", "Okay.", "Paused.", "Playing.", "Back.", "All closed.", "One moment.", "Let me check.", "Here is your home screen.", "Listening now.", "From the beginning."]


class Said:
    def __init__(self):
        self._kept: OrderedDict[tuple, bytes] = OrderedDict()

    def get(self, key: tuple) -> bytes | None:
        if key in self._kept:
            self._kept.move_to_end(key)
        return self._kept.get(key)

    def keep(self, key: tuple, sound: bytes):
        if len(key[0]) <= SHORT and sound:
            self._kept[key] = sound
            while len(self._kept) > MOST:
                self._kept.popitem(last=False)

    def __len__(self):
        return len(self._kept)


said = Said()


def common() -> list[str]:
    """What is said most, the way it is said."""
    switched = [f"{name} is {way}{more}." for name in SWITCHED for way in ("on", "off") for more in ("", " already")]
    return list(dict.fromkeys(manner.address(text) for text in [*SAID, *switched]))


async def get_ready(voice, name: str, speed: float, quiet: Callable[[], bool]):
    """Make the common answers, one by one, while nobody is talking."""
    began, made = time.monotonic(), 0
    for text in common():
        while not quiet():
            await asyncio.sleep(5)
        if said.get((text, name, speed)):
            continue
        try:
            sound, _ = await asyncio.to_thread(voice.create, text, name, speed, "en-us")
        except Exception as e:
            logger.warning(f"Could not make a short answer: {e!r}")
            return
        said.keep((text, name, speed), (np.asarray(sound) * 32767).astype(np.int16).tobytes())
        made += 1
        await asyncio.sleep(0.3)
    logger.info(f"{made} short answers are ready after {time.monotonic() - began:.0f} s")


# -- the first words of a longer answer ---------------------------------------------------------------

FIRST = 70  # sounds; about three seconds of speech


def opened(pieces: list[str]) -> list[str]:
    """The first piece, cut at its first comma, so that a slow machine begins to speak earlier."""
    if not pieces or len(pieces[0]) <= FIRST:
        return pieces
    cut = next((m.end() for m in re.finditer(r"[,;:.!?\u2014](?=\s)", pieces[0]) if 12 <= m.end() <= len(pieces[0]) - 12), 0)
    return [pieces[0][:cut], pieces[0][cut:].strip(), *pieces[1:]] if cut else pieces
