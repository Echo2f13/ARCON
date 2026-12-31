"""Pages in the user's Obsidian vault that a feature changes: written, read back, and put back again with "undo that".

The calendar, counts, routines, contacts, texts and the rest all keep a page and read it anew each time, so one card fits all.
"""

import time
from contextlib import suppress
from pathlib import Path

import runner
import vault


def write(file: Path, text: str):
    """Write a page and look whether it is there. What it was before is kept for "undo that"."""
    runner.about_to(str(file), file.read_text(encoding="utf-8") if file.exists() else None, text)
    for _ in range(3):
        with suppress(OSError):  # on Windows another program may hold it for a moment
            vault.write(file, text)
            if file.read_text(encoding="utf-8") == text:
                return
        time.sleep(0.15)
    raise runner.NotWritten(file.stem)


async def there(change: dict) -> bool | None:
    file = Path(change["key"])
    text = file.read_text(encoding="utf-8") if file.exists() else None
    return True if text == change["now"] else False if text == change["was"] else None


async def back(change: dict) -> bool:
    if await there(change) is not True:
        return False
    if change["was"] is None:
        Path(change["key"]).unlink(missing_ok=True)
    else:
        vault.write(Path(change["key"]), change["was"])
    return True


def card(ability: str, does: tuple[str, ...], can: str, limits: str = "", within: float = 15, undo: bool = True):
    runner.card(ability=ability, does=does, can=can, limits=limits, where="here", risk="undo" if undo else "looks", within=within, private=True, look=there, undo=back if undo else None, check=True)
