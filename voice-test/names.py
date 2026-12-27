"""The names of the user's own apps and projects, for speech recognition.

It does not know that there is a project called "cue" or an app called "Riot Client". When a sentence may name one,
server.py lets it listen once more with these names as a hint. sounds.py finds a name that is still written wrong.
"""

import codecs
import re
import time
import winreg
from functools import lru_cache

import apps
import files

# Windows' own programs: speech recognition writes "Calculator" right without help.
WINDOWS = re.compile(r"^(microsoft|windows\.|\{(1AC14E77|D65231B0|F38BF404))", re.I)
# Folders that say nothing: "Open the server project."
DULL = re.compile(r"(repo|server|client|frontend|backend|starter|app|web|api|src|test|tests|demo|main|project|voice-test)", re.I)
ALWAYS = ["VS Code", "Spotify"]
COUNTS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
NAMING = re.compile(
    r"\b(open(ed|ing)?|clos(e|ed|ing)|launch|quit|exit|switch to|projects?|repo(sitory)?|(un)?commit(ted|s)?|branch|v\.?s\.? ?code"
    r"|(run|start|stop|check|build|fix)\b.*\b(tests?|server|build|lint)|client|play\b.*\bon)\b|^\W*(in|on|with)\b(\W+\w+){1,4}\W*$",
    re.I,
)
MOST = 500  # letters; the hint has room for about 220 pieces of words


def times_started() -> dict[str, int]:
    """How often Windows saw each program started, by its id or shortcut."""
    found = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, COUNTS) as key:
        for i in range(winreg.QueryInfoKey(key)[0]):
            try:
                with winreg.OpenKey(key, winreg.EnumKey(key, i) + r"\Count") as counts:
                    for j in range(winreg.QueryInfoKey(counts)[1]):
                        name, data, _ = winreg.EnumValue(counts, j)
                        if isinstance(data, bytes) and len(data) >= 8:
                            name = codecs.decode(name, "rot13").lower()
                            found[name] = max(found.get(name, 0), int.from_bytes(data[4:8], "little"))
            except OSError:
                continue
    return found


def used_apps(most: int = 15) -> list[str]:
    """The apps the user starts, most used first, without those that come with Windows."""
    try:
        started = times_started()
    except OSError:
        return []
    counts = {}
    for app in apps._apps.values():
        link = f"\\{app.name.lower()}.lnk"
        count = max([started.get(app.id.lower(), 0), *(n for name, n in started.items() if name.endswith(link))])
        if count and not WINDOWS.match(app.id):
            counts[app.name] = count
    return sorted(counts, key=counts.get, reverse=True)[:most]


@lru_cache(1)
def _hint(*_changes) -> str:
    mine = [f.name for f in files.projects() if not DULL.fullmatch(f.name)][:15]
    said, room = [], MOST
    for name in dict.fromkeys([*mine, *ALWAYS, *used_apps()]):
        # A name in capitals would make it write everything in capitals.
        name = name.capitalize() if name.isupper() and len(name) > 4 else name
        if len(name) + 2 < room:
            said.append(name)
            room -= len(name) + 2
    # What is closest to the speech counts most.
    return ", ".join(["ARCON", *reversed(said), "ARCON"]) + "."


def words(most: int = 14) -> list[str]:
    """The names of the user's projects and own apps, for ears.py: speech recognition then expects them in every sentence."""
    said = [name.strip() for name in hint().strip(".").split(",")]  # hint(): on the server the PC's
    return [name for name in reversed(said) if name and name != "ARCON"][:most]


def hint() -> str:
    """What speech recognition is told when it listens again to a sentence with a name in it."""
    # Made again when the apps or folders were read again, and every 10 minutes: the order may have changed.
    return _hint(apps._listed, len(files._folders), int(time.monotonic() // 600))


def may_name(text: str) -> bool:
    """Whether a sentence may name an app or project, so that listening again with the hint is worth it.

    With the hint in every sentence, "I love hockey" became "I love haki", and "What's up" became "WhatsApp".
    """
    return bool(NAMING.search(text))
