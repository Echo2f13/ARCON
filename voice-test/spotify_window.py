"""Spotify's own window: opening pages, finding songs by title and artist, their menus and the queue.

Windows can tell what is on the page (UI Automation), so ARCON compares the names in code and presses the button
that fits, without moving the mouse. Spotify's developer service is not used, because its rules forbid voice
control (see PHASES.md). All of this has to run on the "windows" thread (skills.on_com).
"""

import difflib
import re
import time
from urllib.parse import quote

from loguru import logger

import apps

NAME, TYPE = 30005, 30003
BUTTON, DOCUMENT, LINK, TEXT, FIELD, ITEM, GROUP = 50000, 50030, 50005, 50020, 50003, 50011, 50026
FOR_YOU = "spotify:genre:0JQ5DAt0tbjZptfcdMSKl3"  # "Made For You": only the user's own lists are on it
FAILED = re.compile(r"(sorry|oops|something went wrong|(we )?(can|could)(n't|n\u2019t|not)\b.{0,40}\b(add|queue|do|play))", re.I)


def open_page(address: str):
    apps.launch(apps.Site("Spotify", address))


def press(button):
    from uiautomation import uiautomation

    core = uiautomation._AutomationClient.instance().UIAutomationCore
    button.GetCurrentPattern(10000).QueryInterface(core.IUIAutomationInvokePattern).Invoke()


def wake():
    """Spotify's page can stop drawing after another window covered it; this starts it again."""
    window = next((x for x in apps.windows() if x.exe == "spotify"), None)
    if window:
        apps.user32.ShowWindow(window.handle, 6)  # minimise
        time.sleep(0.2)
        apps.user32.ShowWindow(window.handle, 9)  # and back


def uia():
    from uiautomation import uiautomation

    client = uiautomation._AutomationClient.instance()
    return client.IUIAutomation, client.UIAutomationCore


def _name(element) -> str:
    try:
        return element.CachedName or ""
    except Exception:  # it has just left the page
        return ""


def see(*types: int) -> list[tuple[int, str, object]]:
    """The elements of these types in Spotify's window, in order. [] while the page is changing."""
    ask, _ = uia()
    window = next((x for x in apps.windows() if x.exe == "spotify"), None)
    if not window:
        return []
    wanted = ask.CreateCacheRequest()
    wanted.AddProperty(NAME), wanted.AddProperty(TYPE)
    either = ask.CreatePropertyCondition(TYPE, types[0])
    for kind in types[1:]:
        either = ask.CreateOrCondition(either, ask.CreatePropertyCondition(TYPE, kind))
    try:
        found = ask.ElementFromHandle(window.handle).FindAllBuildCache(4, either, wanted)
        items = [found.GetElement(i) for i in range(found.Length)]
        return [(i.CachedControlType, _name(i), i) for i in items]
    except Exception:
        return []


# -- comparing names -------------------------------------------------------------------------------

OTHER = re.compile(r"\b(remix|karaoke|cover|instrumental|slowed|sped|reverb|lo-?fi|live|version|mashup|radio|mix)\b", re.I)


def fits(said: str, title: str, artist: str = "") -> float:
    """How well a name on a page is the title that was asked for: 1 is the title itself, 0 is another one."""
    if said.casefold() == title.casefold():
        return 1
    more = re.compile(r"\((feat|with|from)\b.*?\)|\bfrom \W.*$", re.I)
    wanted = [w for w in apps.words(more.sub("", title)).split() if w not in ("the", "a", "song")]
    found = apps.words(more.sub("", said)).split()
    if not wanted or not found:
        return 0
    hit = sum(w in found for w in wanted) / len(wanted)
    extra = len([w for w in found if w not in wanted and w not in apps.words(artist).split()])
    changed = bool(OTHER.search(said)) and not OTHER.search(title)
    return hit - 0.03 * min(extra, 8) - 0.3 * changed if hit >= 0.6 else 0


def named(title: str, artist: str) -> str:
    """ "luther (with sza)", "Kendrick Lamar" -> "luther, by Kendrick Lamar"."""
    short = re.sub(r"\s*[(\[].*?[)\]]|\s+[-|].*(remaster|version|official|video|from ).*$", "", title, flags=re.I).strip()
    by = re.sub(r"\s*(- Topic|VEVO)$", "", artist, flags=re.I).strip()
    return f"{short or title}, by {by}" if by else short or title


# -- pages -------------------------------------------------------------------------------------------

Page = list[tuple[int, str]]  # the type and name of everything on it


def _content(page: Page) -> Page:
    """The page itself, without the library and the player, which come first."""
    bar = max((i for i, (_, n) in enumerate(page) if n in ("Connect to a device", "Open Miniplayer", "Enter Full screen")), default=-1)
    return page[bar + 1 :]


def _start_of(page: list) -> list[str]:
    return [name for _, name in _content([(kind, name) for kind, name, _ in page])][:25]


def _searched(words: str) -> bool:
    """Whether Spotify's search field has these words; it is empty on other pages. The name of the page would
    not do: while music plays, that is the song."""
    for _, _, field in see(FIELD):
        try:
            if (field.GetCurrentPropertyValue(30045) or "").lower().replace("+", " ") == words:
                return True
        except Exception:
            pass
    return False


def wait(address: str, words: str, choose, seconds: float):
    """Open the page for these search words ("" for a page without) and return what `choose` finds on it, or None.
    It has to find it twice, because pages fill up bit by bit, and show for a moment what was there before."""
    old, again = _start_of(see(BUTTON, LINK)), bool(words) and _searched(words)
    if not again:
        open_page(address)
    begin = time.monotonic()
    there, woken, before, still = 0.0, again, None, begin
    while (now := time.monotonic()) < begin + seconds:
        page = see(BUTTON, LINK)
        changed = again or bool(page) and _start_of(page) != old
        if _searched(words):
            there = there or now
            if changed or now > there + 1.5:
                place = choose([(kind, n) for kind, n, _ in page])
                seen = (page[place][1] if place is not None else "", len(page))
                if seen != before:
                    before, still = seen, now
                elif place is not None:
                    return page[place][2]
                elif now > max(still + 1.5, begin + 3) and len(_start_of(page)) > 20:
                    return None  # all there, and it is not on it
        if not changed and not woken and now > begin + 1.7:
            wake()
            woken = True
        time.sleep(0.12)
    return None


def open_menu(element):
    _, core = uia()
    if button := element.GetCurrentPattern(10005):  # a menu button
        button.QueryInterface(core.IUIAutomationExpandCollapsePattern).Expand()
    else:  # a card only has a menu for the right mouse button
        element.QueryInterface(core.IUIAutomationElement3).ShowContextMenu()


def _add(find, song: bool = False) -> str:
    """Choose "Add to queue" in the menu of the song or list that `find` returns: "added", "missing", "unsure" if it
    may not have worked, or "other" if it should be a song and is not."""
    choice = None
    for _ in range(2):  # the page can be drawn again just when the menu opens
        element = find()
        if not element:
            return "missing"
        try:
            open_menu(element)
        except Exception as e:
            logger.warning(f"Spotify: the menu did not open: {e!r}")
            continue
        end = time.monotonic() + 1.5
        while not choice and time.monotonic() < end:
            time.sleep(0.1)
            menu = [(name.lower(), e) for _, name, e in see(ITEM)]
            choice = next((e for name, e in menu if name == "add to queue"), None)
        if choice:
            break
    if not choice:
        logger.warning("Spotify: no \"Add to queue\" in the menu")
        return "unsure"
    if song and not any("song radio" in name or name == "view credits" for name, _ in menu):
        return "other"  # an album, for example; opening the next page closes the menu
    press(choice)
    logger.info("Spotify: chose \"Add to queue\"")
    # Its message "Added to queue" stays for five seconds and is not repeated for the next song, so that alone proves nothing.
    end, open_ = time.monotonic() + 1.5, True
    while open_ and time.monotonic() < end:
        time.sleep(0.15)
        open_ = any(name.lower() == "add to queue" for _, name, _ in see(ITEM))
    failed = next((name for _, name, _ in see(TEXT, GROUP) if FAILED.match(name)), "")
    if open_ or failed:
        logger.warning(f"Spotify did not add it: {failed or 'the menu is still open'}")
    return "unsure" if open_ or failed else "added"


TABS = {"All", "Songs", "Albums", "Playlists", "Artists", "Profiles", "Podcasts & Shows", "Audiobooks", "Authors", "Genres & Moods"}


def rows(page: Page) -> list[tuple[int, str, list[str]]]:
    """What was found: (place of the button with the menu, title, artists). The first can be the "Top result", which
    may also be an album: its button is only called "Play"."""
    first = len(page) - len(_content(page))
    found, start = [], first
    for i, (kind, name) in enumerate(page):
        if i < first or kind != BUTTON:
            continue
        links = [n for k, n in page[start:i] if k == LINK and n and n not in TABS]
        if name in ("Play", "Pause") and not found and len(links) > 1:
            found.append((i, links[0], links[1:]))
        elif name.startswith(("Play ", "Pause ")):
            start = i + 1
        elif name.startswith("More options for "):
            found.append((i, name[17:], [n for n in links if n != name[17:]]))
    return found


def cards(page: Page) -> list[tuple[int, str, list[str]]]:
    """What can be played from a page: (place of its play button, title, artists). The "Top result" comes first."""
    first = len(page) - len(_content(page))
    found: list[tuple[int, str, list[str]]] = []
    for i, (kind, name) in enumerate(page):
        if i < first or kind != BUTTON:
            continue
        if name in ("Play", "Pause") and not found:
            links = [n for k, n in page[first:i] if k == LINK and n and n not in TABS]
            if links:
                found.append((i, links[0], links[1:]))
        elif name.startswith(("Play ", "Pause ")):
            title = name.split(" ", 1)[1]
            end = next((j for j in range(i + 1, len(page)) if page[j][0] == BUTTON), len(page))
            found.append((i, title, [n for k, n in page[i + 1 : end] if k == LINK and n and n != title]))
    return found


def by_them(artist: str, by: list[str]) -> bool:
    """Whether the artist that was said is one of these. Speech recognition writes names in its own way."""
    said = [w for w in apps.words(artist).split() if w not in ("the", "and", "a")]
    for name in by:
        words = apps.words(name).split()
        if any(difflib.SequenceMatcher(None, a, b).ratio() >= 0.75 for a in said for b in words if min(len(a), len(b)) > 2 or a == b):
            return True
        if difflib.SequenceMatcher(None, "".join(said), "".join(words)).ratio() >= 0.7:  # "cold play"
            return True
    return False


def pick(page: Page, title: str, artist: str, least: float = 0.5, top_too: bool = True) -> tuple[int, str] | None:
    """The button with the menu of this song, and what to call it. Spotify already put the likely ones first."""
    songs = rows(page)
    if len(songs) < 3:
        return None  # still loading
    best, top = None, least
    for n, (place, name, by) in enumerate(songs[:18]):
        if page[place][1] in ("Play", "Pause") and not top_too:
            continue
        right = fits(name, title, artist) - 0.01 * n
        if artist and not by_them(artist, by):
            right = 0  # somebody else's song with that name
        if right > top:
            shown = name.title() if name.isupper() and len(name) > 4 else name
            best, top = (place, named(shown.rstrip("."), " and ".join(by[:2]))), right
    return best


def play(kind: str, title: str, artist: str) -> str:
    """Find it in Spotify and press Play: "pressed", "playing" if it is on already, or "missing"."""
    words, address = "", ""
    if kind == "liked":
        address, choose = "spotify:collection:tracks", _card("Liked Songs")
    else:
        if kind == "playlist":  # the user's own playlists are in the library on the left
            mine = apps.words(re.sub(r"\b(my|playlist)\b", "", title, flags=re.I))
            for _, name, button in see(BUTTON):
                if mine and name.startswith("Play ") and apps.words(name[5:]) == mine:
                    press(button)
                    return "pressed"
        words = " ".join(filter(None, (title, artist))) + (" playlist" if kind == "playlist" and "playlist" not in title else "")
        words = " ".join(re.sub(r"[^\w\s'&.-]", " ", words).split())
        address = f"spotify:search:{quote(words)}"

        def choose(page: Page) -> int | None:
            return _which(cards(page), kind, title, artist)

    button = wait(address, words.lower(), choose, _patience(6))
    if not button:
        return "missing"
    logger.info(f"Spotify: {_name(button)!r}")
    if _name(button).startswith("Pause"):
        return "playing"
    press(button)
    return "pressed"


def _which(found: list[tuple[int, str, list[str]]], kind: str, title: str, artist: str) -> int | None:
    """The play button that fits. Spotify already put the likely ones first."""
    if len(found) < 4:
        return None  # still loading
    if kind == "artist":
        exact = [place for place, name, by in found if apps.words(name) == apps.words(artist or title) and not by]
        return exact[0] if exact else found[0][0]
    if kind == "playlist":
        return found[0][0]
    best, top = None, 0.5
    for n, (place, name, by) in enumerate(found[:24]):
        right = fits(name, title or artist, artist) - 0.01 * n
        if artist and title and not by_them(artist, by):
            right = 0  # somebody else's song with that name
        if right > top:
            best, top = place, right
    return best


def _card(name: str):
    """Chooses the play button of the list with this name."""
    return lambda page: next((i for i, (kind, n) in enumerate(page) if kind == BUTTON and n in (f"Play {name}", f"Pause {name}")), None)


def _patience(seconds: float) -> float:
    return seconds if any(x.exe == "spotify" for x in apps.windows()) else seconds + 12  # it has to start first


def add_song(title: str, artist: str, least: float = 0.5) -> tuple[str, str]:
    """("added", "missing", or "unsure" if it may not have worked; the song that was found)."""
    wanted = " ".join(re.sub(r"[^\w\s'&.-]", " ", f"{title} {artist}").split())
    found, done = "", "missing"
    for top_too in (True, False):

        def choose(page: Page) -> int | None:
            nonlocal found
            place, found = pick(page, title, artist, least, top_too) or (None, "")
            return place

        done = _add(lambda: wait(f"spotify:search:{quote(wanted)}", wanted.lower(), choose, _patience(6)), song=True)
        if done != "other":
            return done, found
    return "missing", ""


def add_list(name: str) -> str:
    return _add(lambda: wait(FOR_YOU, "", _card(name), _patience(7)))


def play_list(wanted: str) -> str:
    """ "playing", "missing", or "unsure" if it did not start."""
    button = wait(FOR_YOU, "", _card(wanted), _patience(7))
    if not button:
        return "missing"
    if not _name(button).startswith("Pause"):
        press(button)
    end = time.monotonic() + 4
    while time.monotonic() < end:
        time.sleep(0.12)
        if any(name == f"Pause {wanted}" for _, name, _ in see(BUTTON)):
            return "playing"
    return "unsure"


def show_queue(front: bool = True) -> bool:
    """Show the queue in Spotify's window. False if there is no button for it."""
    _, core = uia()
    button = next((e for _, name, e in see(BUTTON) if name == "Queue"), None)
    if not button:
        return False
    toggle = button.GetCurrentPattern(10015)
    if not toggle:
        press(button)
    elif not (toggle := toggle.QueryInterface(core.IUIAutomationTogglePattern)).CurrentToggleState:
        toggle.Toggle()
    window = next((x for x in apps.windows() if x.exe == "spotify"), None)
    if front and window:
        apps.focus(window.handle)
    return True
