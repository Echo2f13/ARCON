"""Where ARCON keeps what the user gives it: the folder ARCON in their Obsidian vault.

Lists, notes, reminders, research reports and the rough book are all there as plain Markdown, so the user can read and
change them in Obsidian. Without Obsidian it is the folder "notes" next to this one. ARCON only writes in its own folder;
the rest of the vault it can search when asked.
"""

import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote

from loguru import logger

STATE = Path(os.environ.get("ARCON_STATE") or Path(__file__).resolve().parent / "brain" / "state")  # ARCON_STATE: tests have their own


def _vault() -> Path | None:
    """The vault that is open in Obsidian, or was last."""
    try:
        settings = Path(os.environ.get("APPDATA") or Path.home() / ".config")  # the second is on the home server
        known = json.loads((settings / "obsidian" / "obsidian.json").read_text("utf-8"))["vaults"].values()
    except (OSError, ValueError, KeyError):
        return None
    known = sorted(known, key=lambda v: (bool(v.get("open")), v.get("ts", 0)), reverse=True)
    return next((path for v in known if (path := Path(v["path"])).is_dir()), None)


_own = os.environ.get("ARCON_NOTES_DIR")  # for tests, or another place
VAULT = None if _own else _vault()
HOME = Path(_own) if _own else VAULT / "ARCON" if VAULT else Path(__file__).resolve().parent.parent / "notes"
# Pages of ARCON's own in there, which are not lists of the user's.
NOTES, REMINDERS, ROUGH, CALENDAR, ROUTINES, COUNTS, PEOPLE, COMING = "Notes", "Reminders", "Rough book", "Calendar", "Routines", "Counts", "People", "Coming days"


def page(name: str) -> Path:
    return HOME / f"{name}.md"


def read(file: Path) -> str:
    return file.read_text(encoding="utf-8") if file.exists() else ""


def write(file: Path, text: str):
    """Replace a file in one go, so that never half of it is there. Obsidian would show, and sync, a file made next to it."""
    file.parent.mkdir(parents=True, exist_ok=True)
    room = STATE if STATE.is_dir() and STATE.drive == file.resolve().drive else file.parent
    handle, new = tempfile.mkstemp(suffix=".tmp", dir=room)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(new, file)
    except BaseException:
        Path(new).unlink(missing_ok=True)
        raise


def link(file: Path) -> str:
    """Opens a page in Obsidian."""
    return f"obsidian://open?path={quote(str(file), safe='')}"


def where() -> str:
    return "in your Obsidian vault, in the folder ARCON" if VAULT else "as text files in the notes folder, inside ARCON's own folder on this PC"


# -- searching everything the user wrote -----------------------------------------------------------

SMALL = {"the", "a", "an", "my", "me", "i", "about", "note", "notes", "what", "did", "do", "does", "write", "wrote", "say", "says", "in", "on", "of", "for", "to", "is", "are", "was", "have", "and", "how", "which", "obsidian", "vault", "find", "search", "look", "up", "with", "that", "this", "it", "from", "there", "any", "anything", "tell"}  # fmt: skip


def _roots(text: str) -> list[str]:
    return [w[:6] for w in re.findall(r"[^\W_]+", text.lower()) if w not in SMALL]


def search(question: str, most: int = 6, size: int = 900) -> list[tuple[str, str]]:
    """The parts of the user's own notes that fit best: (name of the page, text)."""
    asked = set(_roots(question))
    if not VAULT or not asked:
        return []
    found = []
    for file in VAULT.rglob("*.md"):
        if any(part.startswith(".") for part in file.relative_to(VAULT).parts) or file.stat().st_size > 2_000_000:
            continue
        try:
            text = file.read_text("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            logger.debug(f"Could not read a note: {e!r}")
            continue
        title = asked & set(_roots(file.stem))
        for part in re.split(r"\n(?=#{1,4} )", text):
            hits = asked & set(_roots(part))
            if hits or title:
                found.append((len(hits | title) + 0.5 * len(title) + 0.3 * len(asked & set(_roots(part.split("\n", 1)[0]))), file.stem, part.strip()[:size]))
    found.sort(key=lambda f: -f[0])
    return [(name, part) for score, name, part in found[:most] if score >= max(1, 0.5 * len(asked))]
