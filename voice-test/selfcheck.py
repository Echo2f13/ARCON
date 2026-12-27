"""ARCON looks at itself: "run a self-check", "are all systems working?", "what isn't working?".

Every part is really tried, all at once. What works is said in one sentence; what doesn't, with what to do about it.
"""

import asyncio
import re
import time
from collections.abc import Awaitable, Callable

from loguru import logger

import elsewhere
import homelab
import lookup
import mailroom
import phone
import vault
from skills import Skill, Turns, bare, shape

# Filled by server.py: what only it knows. pc() and server(): whether the other ARCON is connected; ears(): how it listens.
pc: Callable[[], bool] = lambda: True
server: Callable[[], bool] = lambda: True
ears: Callable[[], str] = lambda: ""


async def _brain() -> tuple[bool, str]:
    start = time.monotonic()
    if not lookup.CLOUD:
        return True, "my brain runs at home"
    await lookup.ask_cloud([{"role": "user", "content": "Say only: ready"}], 12, 8)
    seconds = time.monotonic() - start
    return True, f"my brain answers in {seconds:.1f} seconds"


async def _spare() -> tuple[bool, str]:
    reply = await lookup.web().get(f"{lookup.OLLAMA.rstrip('/')}/api/tags", timeout=4)
    names = [m["name"] for m in reply.raise_for_status().json()["models"]]
    return any(n.startswith(lookup.LOCAL_MODEL.split(":")[0]) for n in names), "the model at home for private things is ready"


async def _search() -> tuple[bool, str]:
    return bool(await lookup.find("weather today", 1)), "web search works"


async def _notes() -> tuple[bool, str]:
    if not vault.VAULT or not vault.VAULT.is_dir():
        return False, ""
    if not elsewhere.ON_PC and await homelab.notes_sync() is False:
        return False, ""
    return True, "your notes are here"


async def _site() -> tuple[bool, str]:
    return bool((await homelab.site())["up"]), "your website is up"


PARTS: list[tuple[str, Callable[[], Awaitable[tuple[bool, str]]], str]] = [
    ("my brain in the cloud", _brain, "I use the smaller model at home until it is back"),
    ("the model at home", _spare, "private questions have to wait until it runs"),
    ("web search", _search, "it often comes back by itself after some minutes"),
    ("the notes", _notes, "the sync of Obsidian should be looked at"),
    ("your website", _site, "the server at home should be looked at"),
]


async def results() -> tuple[list[str], list[str], list[str]]:
    """(what works, what doesn't and what that means, what is not set up yet)"""

    async def one(name: str, test, means: str):
        try:
            fine, said = await asyncio.wait_for(test(), 14)
        except Exception as e:
            logger.warning(f"Self-check, {name}: {type(e).__name__}")
            fine, said = False, ""
        return fine, said if fine else f"{name} doesn't answer; {means}"

    done = await asyncio.gather(*(one(*p) for p in PARTS))
    good, bad, missing = [s for fine, s in done if fine], [s for fine, s in done if not fine], []
    if elsewhere.ON_PC:
        (good if server() else bad).append("the server at home is connected" if server() else "the server at home isn't connected, so I work from this PC alone")
    else:
        (good if pc() else bad).append("your PC is connected" if pc() else "your PC isn't connected, so I can't see or click anything there")
    (good if phone.link.on else missing).append("your phone is connected" if phone.link.on else "your phone isn't connected at the moment")
    if not mailroom.login():
        missing.append("e-mail isn't signed in yet")
    if not homelab.feed() and not elsewhere.ON_PC:
        missing.append("I can't see the visitors of your website yet")
    return good, bad, missing


def joined(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])}, and {items[-1]}"


WHO = r"(?:your(?:self| systems?| own systems?)?|all (?:of )?your systems|all systems|the systems|arcon|everything)"
ASKED = re.compile(
    rf"(?:(?:please|arcon|hey|can you|could you)\W+)*(?:(?:run|do|start|perform|make) (?:a |an |the )?(?:full |quick |complete )?(?:self[- ]?(?:check|test|diagnos(?:is|tics?))|diagnostics?(?: on yourself)?|systems? check on yourself)(?: on yourself)?"
    rf"|check yourself|(?:are|is) {WHO} (?:working|online|running|okay|ok|fine|operational|up|all right|up and running)(?: (?:properly|correctly|right|now|today))*|(?:is|are) (?:there )?any(?:thing)? (?:broken|not working|wrong)(?: with (?:you|your systems?))"
    rf"|what(?:'s| is)(?:n't| not) working(?: (?:with you|right now|at the moment))?|how are your systems(?: (?:doing|running|today))*|systems? status|status of your systems)", re.I)  # fmt: skip


class SelfCheck(Skill):
    SHAPE = shape(do=("check", "none"))

    def plain(self, text: str) -> dict | None:
        return {"do": "check"} if ASKED.fullmatch(bare(text).replace("’", "'")) else None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        good, bad, missing = await results()
        if how := ears():
            good.insert(0, how)
        start = "All systems are running" if not bad else f"{'One thing' if len(bad) == 1 else f'{len(bad)} things'} need{'s' if len(bad) == 1 else ''} attention"
        parts = [f"{start}: {joined(good if not bad else bad)}."]
        if bad and good:
            parts.append(f"The rest is fine: {joined(good)}.")
        if missing:
            text = joined(missing)
            parts.append(f"Only so you know: {text}.")
        return " ".join(parts), ""
