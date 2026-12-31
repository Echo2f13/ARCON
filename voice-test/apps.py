"""Opens, switches to and closes apps on this PC, and opens websites.

Plain requests ("open Spotify") are matched in code, so no model has to think about them. For the
rest the model on this PC reads what the user wants (about 0.4 s). Only apps in the Start menu can
be opened. Closing works like the window's X, so an app can still ask to save.

Window matching and focus() are adapted from Open Ultron (Apache-2.0, see web/src/NOTICE-ultron).
"""

import asyncio
import ctypes
import ctypes.wintypes as w
import json
import re
import subprocess
import time
import unicodedata
import winreg
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote_plus

from loguru import logger

import background
import runner
import skills
from followup import ASKS_BACK, NOT_THIS
from lookup import ask_local
from runner import How, Result
from sounds import closest, sound
from verdict import last_question, last_request, once_more, verdict

READ = """\
The user talks to a voice assistant on their PC. List the apps and websites they want opened or closed now.

Reply as JSON: {"actions": [{"do": "open" or "close", "name": "..."}], "rest": "..."}
- "open" also means start, launch, bring up or switch to. "close" also means quit, exit or shut.
- name: the app or website as the user said it, without words like "app" or "please". For "it", take the name from the conversation.
- rest: whatever else they ask for in the same message, in their own words, or "".
- No actions when they ask how to do something, tell you something, or mean something that is not an app or a website.

Examples:
"Could you get Spotify going and then play some jazz?" -> {"actions": [{"do": "open", "name": "Spotify"}], "rest": "play some jazz"}
"Close Discord and open Steam." -> {"actions": [{"do": "close", "name": "Discord"}, {"do": "open", "name": "Steam"}], "rest": ""}
"Open the BBC website." -> {"actions": [{"do": "open", "name": "BBC website"}], "rest": ""}
"Open Steam. And then play Yellow by Coldplay." -> {"actions": [{"do": "open", "name": "Steam"}], "rest": "play Yellow by Coldplay"}
"How do I open a zip file?" -> {"actions": [], "rest": ""}
"The shop opens at nine." -> {"actions": [], "rest": ""}
"Can you open apps?" -> {"actions": [], "rest": ""}
"Don't open Steam." -> {"actions": [], "rest": ""}
"""
SHAPE = {
    "type": "object",
    "properties": {
        "actions": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "do": {"type": "string", "enum": ["open", "close"]},
                    "name": {"type": "string"},
                },
                "required": ["do", "name"],
            },
        },
        "rest": {"type": "string"},
    },
    "required": ["actions", "rest"],
}

# What people say -> the name in the Start menu.
ALIASES = {
    "chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "vs code": "Visual Studio Code",
    "code": "Visual Studio Code",
    "explorer": "File Explorer",
    "windows explorer": "File Explorer",
    "files": "File Explorer",
    "file manager": "File Explorer",
    "calc": "Calculator",
    "cmd": "Command Prompt",
    "vlc": "VLC media player",
    "obs": "OBS Studio",
    "store": "Microsoft Store",
    "app store": "Microsoft Store",
}
SITES = {
    "youtube": "www.youtube.com",
    "youtube music": "music.youtube.com",
    "google": "www.google.com",
    "gmail": "mail.google.com",
    "google maps": "www.google.com/maps",
    "maps": "www.google.com/maps",
    "google calendar": "calendar.google.com",
    "google docs": "docs.google.com",
    "google sheets": "sheets.google.com",
    "google photos": "photos.google.com",
    "whatsapp web": "web.whatsapp.com",
    "github": "github.com",
    "chatgpt": "chatgpt.com",
    "gemini": "gemini.google.com",
    "netflix": "www.netflix.com",
    "prime video": "www.primevideo.com",
    "hotstar": "www.hotstar.com",
    "twitch": "www.twitch.tv",
    "amazon": "www.amazon.in",
    "flipkart": "www.flipkart.com",
    "facebook": "www.facebook.com",
    "instagram": "www.instagram.com",
    "twitter": "x.com",
    "linkedin": "www.linkedin.com",
    "reddit": "www.reddit.com",
    "wikipedia": "www.wikipedia.org",
    "stack overflow": "stackoverflow.com",
}
SHORTCUT = Path(__file__).resolve().parent / "brain" / "state" / "open.url"
BROWSERS = {"msedge", "chrome", "firefox", "brave", "opera", "vivaldi"}
DEFAULT_BROWSER = {"MSEdge": "Microsoft Edge", "Chrome": "Google Chrome", "Firefox": "Firefox", "Brave": "Brave"}
# In the Start menu, but not something to open when asked for the app.
NOT_APPS = re.compile(
    r"^uninstall|^reset |documentation|release notes|read ?me|manuals|module docs|website|\bfaqs?\b"
    r"|^license$|^changelog$|^homepage$|^donate$",
    re.I,
)
NOT_PROGRAMS = re.compile(r"^(https?|file):|\.(txt|pdf|html?|url|msi|chm)$|\\unins\w*\.exe$", re.I)

ALWAYS = re.compile(r"\b(open|launch|close|quit)\b", re.I)
# Only about apps when one is named: "I want to go to Paris", "start again".
SOMETIMES = re.compile(
    r"\b(start|run|fire up|(bring|pull|put|get|load)\b.*\bup|switch|go(ing)?|back to|take me|show me"
    r"|play|exit|shut|kill|end|get rid|turn (on|off)|load|boot|too|as well|also|instead)\b",
    re.I,
)
# "What did you open?" asks nothing to be opened. "What about Discord?" can.
QUESTION = re.compile(
    r"\W*((and|so|but|ok|okay|hey|arcon|well)\W+)*"
    r"(what|which|did|do (you|i|we)|does|have|has|is|are|was|were|when|why|who|how|where)(?! about)\b",
    re.I,
)
REMINDER = re.compile(r"\b(remind|reminder|alarm|timer)", re.I)
# "Close Riot Client even from the tray, it shouldn't be running in the background."
STAYS = re.compile(r"[,.;]?\s*(?:and |because |so )?(?:it|that)(?:'s| is| should ?n[o']t| should not| must ?n[o']t| keeps?)(?: still| be| not)* (?:running|open|on|there)(?: (?:in|on) the (?:background|tray|tree))?\W*$", re.I)
GONE_TOO = re.compile(r"[\s,]*\b(?:(?:even|also|and|too|completely|fully|entirely)\s+)*(?:(?:from|in|out of|on) the (?:system )?(?:tray|tree|background|task ?bar|task manager)|completely|fully|entirely|for good)(?: (?:too|as well|also))?\b", re.I)
STILL = re.compile(r"\W*(?:(?:but|and|so|hey|the|a|an|arcon)[\s,]+)*(?P<name>[^,.!?]{2,40}?) (?:is|was|are|'s) (?:still |also |always )+(?:running|open|on|there)\b(?: (?:in|on) the (?:background|tray|tree))?(?:\W+(?:i can )?see it\b.*)?\W*", re.I)
SIMPLE = re.compile(
    r"(?:(?:hey|hi|ok|okay|now|and|then|so|well|alright|please|arcon|can you|could you|will you|would you"
    r"|just|quickly|go ahead and|let's|i want you to|i'd like you to)[\s,]+)*"
    r"(?P<do>open|launch|start|fire up|bring up|pull up|switch to|go to|close|quit|exit|shut down|shut)"
    r"(?: up)?\s+(?P<names>.+?)"
    r"(?:[\s,]+(?:for me|please|now|again|arcon|right now|on (?:my|the|this) (?:pc|computer|laptop)))*",
    re.I,
)
FILLER = re.compile(r"^(the|my|a|an|up)\s+|\s+(app|application|program|window|browser)$", re.I)
WEB_WORDS = re.compile(r"\s*\b(web ?site|web ?page|site|page|homepage|online)\b\s*", re.I)
DOMAIN = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|org|net|in|io|dev|ai|co|uk|edu|gov|app|tv|me|info)\b", re.I)
user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.windll.kernel32
kernel32.OpenProcess.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]


@dataclass(frozen=True)
class App:
    name: str
    id: str


@dataclass(frozen=True)
class Site:
    name: str
    url: str


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    exe: str


def words(text: str) -> str:
    """Lower case words without accents and signs: "F1® 24" -> "f1 24"."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def squash(text: str) -> str:
    return words(text).replace(" ", "")


# -- what is installed ---------------------------------------------------------------------------

_apps: dict[str, App] = {}  # by words(name)
_listed = 0.0


def list_apps():
    """Read the Start menu (about 1 s)."""
    global _apps, _listed
    out = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json",
        ],
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    apps = {}
    for entry in json.loads(out.decode("utf-8")):
        name = re.sub(r"\s*\b(64|32)[ -]?bit\b|®|™", "", entry["Name"]).replace(" )", ")")
        name = name.replace("()", "").strip()
        if words(name) and not NOT_APPS.search(name) and not NOT_PROGRAMS.search(entry["AppID"]):
            apps.setdefault(words(name), App(name, entry["AppID"]))
    _apps, _listed = apps, time.monotonic()
    logger.info(f"{len(apps)} apps can be opened")


def exact(name: str) -> App | Site | None:
    """The app or website with exactly this name, also without "the" or "app" ("the Chrome browser")."""
    short = FILLER.sub("", FILLER.sub("", name.strip(" .,!?")))
    return known(words(name)) or known(words(short))


def known(name: str) -> App | Site | None:
    for app in (_apps.get(name), _apps.get(words(ALIASES.get(name, "")))):
        if app:
            return app
    if name in ("browser", "web browser", "internet"):
        return _apps.get(words(default_browser()))
    joined = name.replace(" ", "")
    for key, app in _apps.items():
        if key.replace(" ", "") == joined:  # "pot player", "whats app"
            return app
    for key, address in SITES.items():
        if key.replace(" ", "") == joined:
            return Site(site_name(key), f"https://{address}")
    return None


def site_name(key: str) -> str:
    special = {"youtube": "YouTube", "youtube music": "YouTube Music", "chatgpt": "ChatGPT", "maps": "Google Maps"}
    special |= {"github": "GitHub", "whatsapp web": "WhatsApp Web", "linkedin": "LinkedIn"}
    return special.get(key) or key.title()


def default_browser() -> str:
    key = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            kind = winreg.QueryValueEx(k, "ProgId")[0]
    except OSError:
        kind = ""
    return next((name for start, name in DEFAULT_BROWSER.items() if kind.startswith(start)), "Microsoft Edge")


def find(name: str) -> tuple[list[App | Site], bool]:
    """What this name can mean, and whether that is certain enough to act without asking."""
    if hit := exact(name):
        return [hit], True
    if domain := DOMAIN.search(re.sub(r"\s+dot\s+", ".", name, flags=re.I)):
        return [Site(domain[0].lower(), f"https://{domain[0].lower()}")], True
    plain = words(FILLER.sub("", name))
    if WEB_WORDS.search(name):
        bare = WEB_WORDS.sub(" ", name).strip()
        site = exact(bare)
        if isinstance(site, Site):
            return [site], True
        # Guessing an address could lead to a wrong or fake site, so show a search for it.
        query = quote_plus(FILLER.sub("", bare))
        return [Site(f"a search for {FILLER.sub('', bare)}", f"https://www.google.com/search?q={query}")], True
    if not plain:
        return [], False
    # Part of a longer name: "docker", "epic games", "god of war".
    part = [app for key, app in _apps.items() if re.search(rf"\b{re.escape(plain)}\b", key)]
    part.sort(key=lambda app: (not words(app.name).startswith(plain), len(app.name)))
    if part:
        first = words(part[0].name)
        return (part[:1], True) if all(words(a.name).startswith(first) for a in part) else (part[:3], False)
    # Misheard: "spotifi", "valerant".
    names = _apps | {key: known(key) for key in [*ALIASES, *SITES]}
    scored = sorted(
        ((SequenceMatcher(None, squash(plain), key.replace(" ", "")).ratio(), key) for key in names if names[key]),
        reverse=True,
    )
    score, key = scored[0] if scored else (0, "")
    if score < 0.85:
        # Written quite differently, but it sounds the same: "right client" for "Riot Client".
        likely = closest(plain, [app.name for app in _apps.values()] + [*ALIASES, *SITES])
        sounds, name = likely[0]
        target = known(words(name))
        # Short words sound like something soon: "light" and "Riot".
        if target and sounds > max(score, 0.72 if len(sound(plain)) > 5 else 0.88):
            others = [likeness for likeness, other in likely[1:9] if known(words(other)) != target]
            return [target], sounds >= 0.9 and sounds - max(others, default=0) > 0.08
    if score < 0.76:
        return [], False
    return [names[key]], score >= 0.85


# -- windows -------------------------------------------------------------------------------------


def windows() -> list[Window]:
    """The windows the user can see or has minimised, front to back."""
    found = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(handle, _):
        size = user32.GetWindowTextLengthW(handle)
        hidden = w.DWORD()  # Windows keeps "cloaked" windows of apps that are not really open
        ctypes.windll.dwmapi.DwmGetWindowAttribute(handle, 14, ctypes.byref(hidden), 4)
        tool = user32.GetWindowLongW(handle, -20) & 0x80
        if size and user32.IsWindowVisible(handle) and not hidden.value and not tool:
            title = ctypes.create_unicode_buffer(size + 1)
            user32.GetWindowTextW(handle, title, size + 1)
            kind = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(handle, kind, 64)
            exe = program(handle)
            if exe != "arcon" and kind.value != "Progman" and (exe != "explorer" or kind.value == "CabinetWClass"):
                found.append(Window(handle, title.value, exe))
        return True

    user32.EnumWindows(each, 0)
    return found


def program(handle: int) -> str:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid.value)
    if not process:
        return ""
    path, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
    kernel32.CloseHandle(process)
    return path.value.rsplit("\\", 1)[-1].lower().removesuffix(".exe")


def app_of(window: Window) -> str:
    """The name of the app a window belongs to."""
    for app in _apps.values():
        if squash(app.name) == squash(window.exe) or (own := re.search(r"\\([^\\]+)\.exe$", app.id, re.I)) and squash(own[1]) == squash(window.exe):
            return app.name
    return next((app.name for app in _apps.values() if belongs(window, app)), window.exe.replace("_", " ").title() or window.title)


def belongs(window: Window, app: App) -> bool:
    name, exe = squash(app.name), squash(window.exe)
    if exe == "msedge" and window.title == "ARCON":
        return False  # ARCON's own window
    if app.name == "Microsoft Edge":
        return exe == "msedge"
    own = re.search(r"\\([^\\]+)\.exe$", app.id, re.I)
    if exe and (own and squash(own[1]) == exe or exe == name):
        return True
    if exe in BROWSERS and exe not in name:
        return False  # a web page about the app
    if len(exe) > 2 and exe in name or len(name) > 3 and name in exe:
        return True
    # Calculator and Settings run inside another program; many others end their title with their name.
    return squash(window.title).endswith(name)


def focus(handle: int) -> bool:
    """Bring a window to the front. Windows only allows that to the program in front, so join it."""
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, 9)  # restore
    front = user32.GetForegroundWindow()
    if front == handle:
        return True
    me = kernel32.GetCurrentThreadId()
    others = {user32.GetWindowThreadProcessId(h, None) for h in (front, handle)} - {me, 0}
    for thread in others:
        user32.AttachThreadInput(me, thread, True)
    try:
        user32.BringWindowToTop(handle)
        user32.SetForegroundWindow(handle)
    finally:
        for thread in others:
            user32.AttachThreadInput(me, thread, False)
    return user32.GetForegroundWindow() == handle


def launch(target: App | Site):
    # The desktop itself starts the program. As our own child it would be given ARCON's keys, and
    # would be closed together with ARCON.
    if isinstance(target, Site):
        # Given an address with a "?" in it, explorer.exe opens the Documents folder instead.
        address = str(SHORTCUT)
        SHORTCUT.write_text(f"[InternetShortcut]\nURL={target.url}\n", encoding="utf-8")
    else:
        address = target.id if target.id.startswith("steam:") else f"shell:AppsFolder\\{target.id}"
    subprocess.Popen(["explorer.exe", address])


def bring_forward(app: App, seconds: float = 20) -> bool:
    """Windows sometimes leaves a new window behind the others. Whether it came at all."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if mine := [window for window in windows() if belongs(window, app)]:
            time.sleep(0.3)
            focus(mine[0].handle)
            return True
        time.sleep(0.2)
    logger.info(f"No window of {app.name} after {seconds:.0f} s")
    return False


async def _is_open(change: dict) -> bool | None:
    """Whether an app has a window now."""
    app = App(**change["app"])
    return any(belongs(x, app) for x in await asyncio.to_thread(windows)) == change["now"]


runner.card(
    ability="Apps", does=("open", "close", "end"), can="opens and closes apps and known websites on the PC", limits="cannot see whether a website has loaded",
    where="pc", risk="final", within=60, look=_is_open,
)  # fmt: skip


# -- requests ------------------------------------------------------------------------------------


def names_one(text: str) -> bool:
    """Whether the text names an installed app or a known website."""
    said = f" {words(text)} "
    return any(f" {key} " in said for key in [*_apps, *ALIASES, *SITES])


def simple(text: str) -> list[tuple[str, App | Site]]:
    """The actions in a plain request like "open Spotify and Discord", or [] if it needs reading."""
    match = SIMPLE.fullmatch(text.strip().rstrip(".!?"))
    if not match:
        return []
    do = "close" if re.match(r"close|quit|exit|shut", match["do"], re.I) else "open"
    whole = exact(match["names"])
    parts = [whole] if whole else [exact(p) for p in re.split(r",\s*(?:and\s+)?|\s+and\s+", match["names"])]
    return [(do, target) for target in parts] if all(parts) else []


async def read(turns: list[tuple[str, str]]) -> tuple[list[tuple[str, str]], str]:
    """The actions the local model reads in the last message, and what else was asked."""
    talk = "\n".join(f"{role.capitalize()}: {text}" for role, text in turns[-5:-1])
    text = f'"{turns[-1][1]}"' if not talk else f'Earlier:\n{talk}\n\nNewest message:\n"{turns[-1][1]}"'
    reply = json.loads(
        await ask_local(
            [{"role": "system", "content": READ}, {"role": "user", "content": text}], 4, 120, SHAPE, only_talk=True
        )
    )
    talk = " ".join(text for _, text in turns[-5:])

    def said(name: str) -> bool:
        """Whether the name comes from the conversation. Otherwise the model made it up."""
        spoken = set(words(name).split()) <= set(words(talk).split()) or squash(name) in squash(talk)
        return bool(squash(name)) and spoken

    return [(a["do"], a["name"]) for a in reply["actions"] if said(a["name"])], reply["rest"].strip()


class Apps:
    """The app requests of one call."""

    def __init__(self):
        # A question of ours: open or close, the choices, and what else the user had asked for.
        self._asked: tuple[str, list[App | Site], str] | None = None
        self._done: dict[tuple[str, App | Site], float] = {}  # what was done, and when
        self._jobs: set[asyncio.Task] = set()
        self._whole = False  # also what runs without a window

    @property
    def asked(self) -> bool:
        """Whether the next message may answer a question of ours."""
        return bool(self._asked)

    def knows(self, text: str) -> bool:
        return bool(simple(text) or simple(thorough(text)[0]))

    async def handle(self, turns: list[tuple[str, str]], sure: bool = False) -> tuple[str, str, str]:
        """Do what the last message asks: (what to say, what is left to answer, a note for the brain).

        ("", the message, "") if it is not about apps. sure: it is, so do not check first.
        """
        heard = turns[-1][1]
        # Speech recognition sometimes writes "OpenVLC".
        text = re.sub(r"^(\W*)(open|close|launch)(?=(?-i:[A-Z]))(?!AI\b|API)", r"\1\2 ", heard.replace("\u2019", "'"), flags=re.I)
        # "ARCON open Spotify": without a comma its own name is taken for the app's.
        text = re.sub(r"^\W*(hey\W+)?arcon\W+(?=(please |can you |could you )?(open|close|launch|start|quit)\b)", "", text, flags=re.I)
        asked, self._asked = self._asked, None
        if asked:
            do, choices, rest = asked
            if do == "close" and len(choices) > 1 and turns[-2:-1] and "That closes" in turns[-2][1]:  # everything at once
                answer, more = verdict(text, last_question(turns), last_request(turns))
                if answer == "yes":
                    return await self._act([(do, one) for one in choices], agreed=True), more or rest, ""
                if answer == "again":
                    self._asked = asked
                    return once_more(turns), "", ""
                if answer == "no":
                    return "Alright, I'll leave them open.", more or rest, ""
            picked = pick(text, choices) if len(choices) > 1 else None
            answer, more = verdict(text, last_question(turns), last_request(turns)) if not picked else ("", "")
            if answer == "again":
                self._asked = asked
                return once_more(turns), "", ""
            if answer == "no":
                return "Alright, I'll leave it.", more or rest, ""
            if answer == "yes" and len(choices) == 1:
                picked = choices[0]
            if picked:
                return await self._act([(do, picked)], agreed=True), more or rest, ""
        if NOT_THIS.search(text) and not re.search(r"\b(?:but|instead|just|and|then)\b|[.;!?].*\w", text, re.I):
            return "", heard, ""  # "Could you maybe not close Spotify?"
        if re.match(r"\W*(?:opened|closed|launched|started)\b[^.!]*\?", text, re.I):
            return "", heard, ""  # "Opened Chrome?" asks whether it was done
        if (still := STILL.fullmatch(text)) and (known := exact(still["name"])) and isinstance(known, App):
            text = f"close {known.name}"  # "Riot Client is still running in the background."
        short, self._whole = thorough(text)
        # "Kill the server" is about a program of theirs, so other words for closing need an app by its exact name.
        if self._whole and re.search(r"\b(close|quit|exit|shut)\b", short, re.I) and (simple(short) or re.search(r"\b(close|quit|exit|shut)\b", text, re.I)):
            text = short
        else:
            self._whole = False
        actions, rest, missing = simple(text), "", []
        if not actions:
            if not sure and (ASKS_BACK.match(text) or not self._maybe(turns, text)):
                return "", heard, ""
            wanted, rest = await read([*turns[:-1], ("user", text)])
            if not wanted:
                return "", heard, ""
            unsure, missing = [], []
            for do, name in wanted:
                found, certain = await asyncio.to_thread(find, name)
                if not found and time.monotonic() - _listed > 60:
                    await asyncio.to_thread(list_apps)  # it may be new
                    found, certain = find(name)
                if certain:
                    actions.append((do, found[0]))
                elif re.search(rf"\bplay\b.*{re.escape(name)}", text, re.I):
                    rest = rest or f"play {name}"  # a song, not an app
                else:
                    unsure += [(do, found)] if found else []
                    missing.append(name)
            if not actions and unsure:
                self._asked = (*unsure[0], rest)
                names = [target.name for target in unsure[0][1]]
                if len(names) == 1:
                    return f"Did you mean {names[0]}?", "", ""
                return f"Which one: {', '.join(names[:-1])} or {names[-1]}?", "", ""
            nothing = " or ".join(f'"{name}"' for name in missing)
            if not missing and not actions:
                return "", heard, ""
            if not actions:
                return "", heard, f"There is no app or known website called {nothing} on this PC. Nothing was done."
        # After a pause ("Open Spotify. ... And tell me a joke.") the first half arrives twice.
        new = [action for action in actions if time.monotonic() - self._done.get(action, -99) > 12]
        if rest and not new:
            return "", rest, f'The user said: "{heard}" You already did the first part. Only answer what follows.'
        say = await self._act(actions if not new and not missing else new)
        if self._asked:  # the rest can wait for the answer
            self._asked, rest = (*self._asked[:2], rest), ""
        elif missing:
            say = f"{say} I can't find {nothing.replace(chr(34), '')}.".strip()
        return say, rest, ""

    async def act(self, want: dict, turns: list[tuple[str, str]]) -> tuple[str, str]:
        """Do what hands.py read: (what to say, a note for the brain)."""
        return await runner.run("Apps", want["do"], lambda: self._do(want), lambda: self.asked)

    async def _do(self, want: dict) -> tuple[str, str]:
        do, names, self._asked, self._whole = want["do"], want.get("names", []), None, want["do"] == "end"
        if do == "windows":
            return await self._windows(names), ""
        if do == "close_all":
            return await self._close_all(names), ""
        if front := next((app_of(x) for x in await asyncio.to_thread(windows)), ""):
            skills.before(f"{front} was in front")
        actions, unsure, missing = [], [], []
        for name in names:
            found, certain = await asyncio.to_thread(find, name)
            if not found and time.monotonic() - _listed > 60:
                await asyncio.to_thread(list_apps)  # it may be new
                found, certain = await asyncio.to_thread(find, name)
            if certain:
                actions.append((do if do != "end" else "close", found[0]))
            elif found:
                unsure.append(found)
            else:
                missing.append(name)
        if not names:
            return "Which app do you mean?", ""
        done = await self._each(actions) if actions else Result("", how=How.NOT_DONE)
        say = done.say
        if unsure and not self._asked:
            self._asked = (do if do != "end" else "close", unsure[0], "")
            options = [target.name for target in unsure[0]]
            say = f"{say} " + (f"Did you mean {options[0]}?" if len(options) == 1 else f"Which one: {', '.join(options[:-1])} or {options[-1]}?")
        elif missing:
            say = f"{say} There is no app or known website called {' or '.join(missing)} on this PC."
        return Result(say.strip(), how=How.WAITING if self._asked else How.NOT_DONE if missing or unsure else done.how, checked=done.checked)

    async def _windows(self, names: list[str]) -> str:
        """Which windows are open, the one in front first."""
        shown = list(dict.fromkeys(app_of(x) for x in await asyncio.to_thread(windows) if not (x.exe == "msedge" and x.title == "ARCON")))
        if names:
            for name in names:
                target = next(iter((await asyncio.to_thread(find, name))[0]), None)
                called = target.name if target else name
                return f"Yes, {called} is open." if called in shown else f"No, {called} has no window open."
        if not shown:
            return "Nothing is open."
        if len(shown) == 1:
            return f"Only {shown[0]} is open."
        more = f", and {len(shown) - 7} more" if len(shown) > 7 else ""
        listed = shown[:7]
        return f"{shown[0]} is in front. Also open: " + (listed[1] if len(listed) == 2 else f"{', '.join(listed[1:-1])} and {listed[-1]}" if not more else ", ".join(listed[1:]) + more) + "."

    async def _close_all(self, keep: list[str]) -> str:
        """Every window but ARCON's own and those they want to keep. Asked first, because work can be open in them."""
        kept = [target.name for name in keep if (target := next(iter((await asyncio.to_thread(find, name))[0]), None))]
        gone = [app_of(x) for x in await asyncio.to_thread(windows) if not (x.exe == "msedge" and x.title == "ARCON")]
        gone = [name for name in dict.fromkeys(gone) if name not in kept]
        targets = [target for name in gone if isinstance(target := known(words(name)), App)]
        if not targets:
            return "There is nothing else open that I can close."
        self._asked = ("close", targets, "")
        listed = [target.name for target in targets]
        return f"That closes {listed[0] if len(listed) == 1 else ', '.join(listed[:-1]) + ' and ' + listed[-1]}. Shall I?"

    def _maybe(self, turns: list[tuple[str, str]], text: str) -> bool:
        if REMINDER.search(text):
            return False
        text = " ".join(part for part in re.split(r"(?<=[.?!])\s+", text) if not QUESTION.match(part))
        before = turns[-3][1] if len(turns) > 2 else ""
        follows = len(text.split()) < 6 and ALWAYS.search(before)  # "And Discord."
        return bool(ALWAYS.search(text) or (SOMETIMES.search(text) or follows) and names_one(text))

    async def _act(self, actions: list[tuple[str, App | Site]], agreed: bool = False) -> str:
        """The same for a request that was read here."""
        if not actions:
            return ""
        return (await runner.run("Apps", actions[0][0], lambda: self._each(actions, agreed), lambda: self.asked)).say

    async def _each(self, actions: list[tuple[str, App | Site]], agreed: bool = False) -> Result:
        said, hows = [], []
        for do, target in dict.fromkeys(actions):
            if self._asked:
                break
            try:
                step = {"open": self._open, "close": self._close, "end": self._end}[do]
                came = await step(target, agreed)
                said.append(came.say if isinstance(came, Result) else came)
                hows.append(came.how if isinstance(came, Result) else How.NOT_DONE)
                if not self._asked:
                    self._done[do, target] = time.monotonic()
                    self._done.pop(("close" if do == "open" else "open", target), None)
            except Exception as e:
                logger.warning(f"Could not {do} {target.name}: {e!r}")
                said.append(f"I couldn't {do} {target.name}.")
                hows.append(How.NOT_DONE)
        how = How.WAITING if self._asked else next((h for h in (How.NOT_DONE, How.CANNOT_TELL) if h in hows), How.DONE)
        closed = [s.removeprefix("Closed ").rstrip(".") for s in said if s.startswith("Closed ")]
        if len(closed) == len(said) > 1:
            return Result(f"Closed {', '.join(closed[:-1])} and {closed[-1]}.", how=how)
        opened = [s.removeprefix("Opening ").rstrip(".") for s in said if s.startswith("Opening ")]
        if len(opened) == len(said) > 1:
            return Result(f"Opening {', '.join(opened[:-1])} and {opened[-1]}.", how=how)
        return Result(" ".join(said), how=how)

    async def _open(self, target: App | Site, _agreed: bool) -> str:
        logger.info(f"Opening {target}")
        if isinstance(target, App):
            if mine := [x for x in await asyncio.to_thread(windows) if belongs(x, target)]:
                skills.before(f"{target.name} was open already")
                await asyncio.to_thread(focus, mine[0].handle)
                return Result(f"Switching to {target.name}.")
            runner.about_to(f"window of {target.name}", False, True, app=asdict(target))
        await asyncio.to_thread(launch, target)
        if isinstance(target, App):
            job = asyncio.create_task(self._see_it_open(target))
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)
        return Result(f"Opening {target.name}.", how=How.CANNOT_TELL)  # it takes seconds; nobody waits for that

    @staticmethod
    async def _see_it_open(target: App):
        """Look whether it came. If not, the user hears it, because they were told that it is opening."""
        seen = await asyncio.to_thread(bring_forward, target)
        if not seen and await asyncio.to_thread(behind, target):
            return  # it runs without a window, as some do
        runner.seen_later(How.DONE if seen else How.NOT_DONE)
        if not seen:
            await skills.speak_up(f"{target.name} did not open.", must=True)

    async def _close(self, target: App | Site, agreed: bool) -> str:
        if isinstance(target, Site):
            return f"{target.name} is a page in your browser. I can only close whole apps."
        mine = [x for x in await asyncio.to_thread(windows) if belongs(x, target)]
        if not mine:
            if not await asyncio.to_thread(behind, target):
                return f"{target.name} isn't running."
            if self._whole:
                return await self._end(target, True)
            self._asked = ("end", [target], "")
            return f"{target.name} has no window open, but it still runs in the background. Should I end it?"
        if not agreed:
            question = ""
            if mine[0].exe in BROWSERS:
                question = f"That closes all your {target.name} tabs, and this call if it runs there. Shall I?"
            elif len(mine) > 1:
                question = f"{target.name} has {len(mine)} windows open. Close them all?"
            elif mine[0].exe == "windowsterminal":
                question = f"That stops whatever is running in {target.name}. Shall I?"
            if question:
                self._asked = ("close", [target], "")
                return question
        logger.info(f"Closing {target}")
        runner.about_to(f"window of {target.name}", True, False, app=asdict(target))
        for window in mine:
            if not user32.PostMessageW(window.handle, 0x10, 0, 0) and ctypes.get_last_error() == 5:
                return f"Windows doesn't let me close {target.name}."
        for _ in range(15):
            await asyncio.sleep(0.1)
            if not any(user32.IsWindowVisible(window.handle) for window in mine):
                if self._whole:
                    await asyncio.sleep(1)  # most programs end by themselves now
                    if await asyncio.to_thread(behind, target):
                        return await self._end(target, True)
                return Result(f"Closed {target.name}.")
        return f"I asked {target.name} to close, but it's still open. It may want to save something first."


    async def _end(self, target: App, _agreed: bool) -> str:
        """End an app that has no window."""
        if target.name == "Microsoft Edge" and any(x.exe == "msedge" and x.title == "ARCON" for x in await asyncio.to_thread(windows)):
            return "My own window runs in Edge, so I can't end it completely."
        processes = await asyncio.to_thread(behind, target)
        logger.info(f"Ending {target.name}: {sorted({p.info['name'] for p in processes})}")
        left, refused = await asyncio.to_thread(background.end, processes) if processes else (0, False)
        if left:
            return f"Windows doesn't let me end {target.name}. It runs with more rights than I have." if refused else f"{target.name} doesn't want to end."
        return Result(f"Closed {target.name}, also in the background.")


def behind(app: App) -> list:
    """The programs of an app that run without a window."""
    shown = set()
    for window in windows():
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(window.handle, ctypes.byref(pid))
        shown.add(pid.value)
    return background.running(app.name, app.id, shown)


def thorough(text: str) -> tuple[str, bool]:
    """The request without "in the background" or "completely", and whether it said so.

    Speech recognition hears "tree" for "tray".
    """
    short = GONE_TOO.sub(" ", STAYS.sub("", text))
    short = re.sub(r"^(\W*(?:(?:hey|ok|okay|please|now|and|then|can you|could you|arcon)[\s,]+)*)(?:force[- ]?(?:quit|close|stop|end)|kill|terminate|end)\b(?! of\b)", r"\1close", short, flags=re.I)
    short = re.sub(r"\s+([,.!?])", r"\1", " ".join(short.split())).strip(" ,")
    return short, short != " ".join(text.split()).strip(" ,")


def pick(text: str, choices: list[App | Site]) -> App | Site | None:
    """The choice an answer like "the second one" or "Visual Studio Code" means."""
    for i, number in enumerate(("first", "second", "third")):
        if re.search(rf"\b{number}\b", text, re.I) and i < len(choices):
            return choices[i]
    if len(text.split()) > 8:
        return None
    said = set(words(text).split())
    # The words that tell the choices apart decide.
    shared = set.intersection(*(set(words(c.name).split()) for c in choices))
    scores = [len(said & (set(words(c.name).split()) - shared)) for c in choices]
    best = max(scores)
    return choices[scores.index(best)] if best and scores.count(best) == 1 else None
