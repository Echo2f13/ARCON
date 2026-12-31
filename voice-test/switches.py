"""Everything on the PC that can be on or off: do not disturb, night light, airplane mode, the hotspot, energy saver, the touchpad,
live captions, programs that start with Windows, and so on; also the power mode, the second screen, and when the screen goes dark.

Where Windows has a direct way, that is used. For the rest ARCON opens the page of the Settings app, flips the switch there, looks
whether it really moved, and closes the page again. So it never says "done" about something that did not happen.
"""

import ctypes
import os
import re
import subprocess
import time
from ctypes import wintypes as w
from typing import NamedTuple

import apps
import clicking
from sounds import closest

NO_WINDOW = 0x08000000
PRIORITY, EVERYTHING = "Microsoft.QuietHoursProfile.PriorityOnly", "Microsoft.QuietHoursProfile.Unrestricted"
MODES = {"performance": ("ded574b5-45a0-4f42-8737-46345c09c238", "best performance"), "balanced": ("00000000-0000-0000-0000-000000000000", "balanced"), "efficiency": ("961cc777-2547-4f9d-8174-7d86181b8a7a", "best power efficiency")}
SCREENS = {"extend": ("/extend", "The second screen extends this one."), "duplicate": ("/clone", "Both screens show the same."), "pc_only": ("/internal", "Only the PC's own screen is on."), "second_only": ("/external", "Only the second screen is on.")}


class Switch(NamedTuple):
    name: str  # how it is said
    words: str  # what people call it
    page: str = ""  # of the Settings app
    label: str = ""  # what is written at its switch there
    inside: str = ""  # the row that has to be opened first
    direct: str = ""  # the functions below that do it without the Settings app
    off_risk: str = ""  # what to ask before it is switched off, or on
    on_risk: str = ""


ALL = [
    Switch("Do not disturb", r"do not disturb|d\.? ?n\.? ?d|focus(?: assist| mode)?|quiet hours", "notifications", "Do not disturb", direct="dnd"),
    Switch("Night light", r"night ?(?:light|mode|shift)|blue ?light(?: filter)?|warm (?:screen|light)", "display", "Night light"),
    Switch("Airplane mode", r"(?:air|aero)plane mode|flight mode", "network-airplanemode", "Airplane mode", on_risk="Then your PC is offline, and I can't reach it any more until somebody switches it off there."),
    Switch("The hotspot", r"(?:mobile |wi-?fi |personal )?hot ?spot|tethering", "network-mobilehotspot", "Mobile hotspot"),
    Switch("Energy saver", r"(?:energy|battery|power)[ -]?sav(?:er|ing)(?: mode)?|low power mode", "powersleep", "Always use energy saver", "Energy saver"),
    Switch("Location", r"location(?: services?| access)?|gps", "privacy-location", "Location services"),
    Switch("The camera", r"(?:web ?)?cam(?:era)?(?: access)?", "privacy-webcam", "Let apps access your camera", off_risk="Then no program can use the camera, video calls too."),
    Switch("Notifications", r"(?:all )?notifications?(?: banners?)?|pop-?ups", "notifications", "Notifications"),
    Switch("Game mode", r"game mode|gaming mode", "gaming-gamemode", "Game Mode"),
    Switch("The touchpad", r"touch ?pad|track ?pad", "devices-touchpad", "Touchpad", off_risk="Without a mouse you could then only use the keyboard and me."),
    Switch("Live captions", r"(?:live )?(?:captions|subtitles)", "easeofaccess-closedcaptioning", "Live captions"),
    Switch("The magnifier", r"magnifier|screen zoom", "easeofaccess-magnifier", "Magnifier"),
    Switch("The narrator", r"narrator|screen reader", "easeofaccess-narrator", "Narrator"),
    Switch("The on-screen keyboard", r"(?:on-?screen|virtual) keyboard", "easeofaccess-keyboard", "On-screen keyboard"),
    Switch("Sticky keys", r"sticky keys", "easeofaccess-keyboard", "Sticky keys"),
    Switch("Colour filters", r"colou?r filters?|gr[ae]y ?scale|black and white(?: mode| screen)?", "easeofaccess-colorfilter", "Colour filters"),
    Switch("Mono sound", r"mono (?:audio|sound)", "easeofaccess-audio", "Mono audio"),
    Switch("H D R", r"h\.? ?d\.? ?r|high dynamic range", "display", "Use HDR"),
    Switch("Clipboard history", r"clipboard history", "clipboard", "Clipboard history", off_risk="What is in the history now could be lost."),
    Switch("Storage sense", r"storage sense", "storagesense", "Storage Sense"),
    Switch("Snapping windows", r"snap(?:ping)?(?: windows| assist)?|window snapping", "multitasking", "Snap windows"),
    Switch("Transparency", r"transparen(?:cy|t)(?: effects?| windows)?", "easeofaccess-visualeffects", "Transparency effects"),
    Switch("Animations", r"(?:window )?animations?(?: effects?)?", "easeofaccess-visualeffects", "Animation effects"),
    Switch("The battery percentage", r"battery percent(?:age)?", "powersleep", "Battery percentage"),
    Switch("Hiding the taskbar", r"(?:auto(?:matically)?[- ]?)?hid(?:e|ing) (?:the )?task ?bar|task ?bar (?:auto)?[- ]?hid(?:e|ing)", direct="taskbar"),
    Switch("Showing hidden files", r"(?:show(?:ing)? )?(?:the )?hidden (?:files|folders)(?: and folders)?", direct="hidden"),
    Switch("Showing file endings", r"(?:show(?:ing)? )?(?:the )?file (?:extensions?|endings?|types?)", direct="endings"),
    Switch("Caps lock", r"caps ?lock", direct="caps"),
    Switch("Num lock", r"num(?:ber)? ?lock", direct="num"),
]
STARTS = re.compile(r"(?P<app>.+?)(?: starting| opening| launching)? (?:at|on|with|in|to) (?:windows )?(?:start(?:[- ]?up|ing)?(?: with)?(?: windows)?|windows|boot|login|autostart)$|(?:auto ?start|start[- ]?up)(?: (?:of|for))? (?P<app2>.+)|(?P<app3>.+?) (?:auto ?start|start[- ]?up)$", re.I)


def meant(name: str) -> Switch | None:
    """The switch they mean, also when a word was misheard."""
    said = re.sub(r"\b(?:the|my|on|of|this|pc|computer|laptop|windows|setting|mode)\b", " ", name, flags=re.I)
    for text in (name, " ".join(said.split())):
        if hit := next((s for s in ALL if text and re.fullmatch(s.words, text.strip(), re.I)), None):
            return hit
    if m := STARTS.fullmatch(name.strip()):
        app = next(filter(None, m.groups()))
        return Switch(f"{app[:1].upper()}{app[1:]} starting with Windows", "", "startupapps", app)
    near = closest(name, [s.name.removeprefix("The ") for s in ALL])
    return next(s for s in ALL if s.name.removeprefix("The ") == near[0][1]) if near and near[0][0] >= 0.78 else None


# -- the direct ways -------------------------------------------------------------------------------


def dnd(on: bool | None = None) -> bool:
    import comtypes
    from comtypes import GUID, HRESULT, STDMETHOD, IUnknown

    class Quiet(IUnknown):
        _iid_ = GUID("{6bff4732-81ec-4ffb-ae67-b6c1bc29631f}")
        _methods_ = [STDMETHOD(HRESULT, "get_UserSelectedProfile", [ctypes.POINTER(ctypes.c_wchar_p)]), STDMETHOD(HRESULT, "put_UserSelectedProfile", [ctypes.c_wchar_p])]

    quiet = comtypes.CoCreateInstance(GUID("{f53321fa-34f8-4b7f-b9a3-361877cb94cf}"), Quiet, comtypes.CLSCTX_LOCAL_SERVER)
    if on is not None:
        quiet.put_UserSelectedProfile(PRIORITY if on else EVERYTHING)
        time.sleep(0.1)
    now = ctypes.c_wchar_p()
    quiet.get_UserSelectedProfile(ctypes.byref(now))
    return now.value != EVERYTHING


class _Bar(ctypes.Structure):
    _fields_ = [("size", w.UINT), ("window", w.HWND), ("message", w.UINT), ("edge", w.UINT), ("box", w.RECT), ("state", w.LPARAM)]


def taskbar(on: bool | None = None) -> bool:
    ask = ctypes.windll.shell32.SHAppBarMessage
    bar = _Bar(ctypes.sizeof(_Bar))
    if on is not None:
        bar.window, bar.state = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None), int(on)
        ask(10, ctypes.byref(bar))
        time.sleep(0.2)
    return bool(ask(4, ctypes.byref(_Bar(ctypes.sizeof(_Bar)))) & 1)


def _explorer(bit: int, mask: int, on: bool | None) -> bool:
    """What File Explorer shows; it hears of the change at once."""
    state = (ctypes.c_ubyte * 64)()
    ask = ctypes.windll.shell32.SHGetSetSettings
    ask(state, mask, False)
    flags = ctypes.cast(state, ctypes.POINTER(ctypes.c_uint))
    if on is not None:
        flags[0] = flags[0] | bit if on else flags[0] & ~bit
        ask(state, mask, True)
        ask(state, mask, False)
    return bool(flags[0] & bit)


def hidden(on: bool | None = None) -> bool:
    return _explorer(1, 1, on)


def endings(on: bool | None = None) -> bool:
    return _explorer(2, 2, on)


def _lock(key: int, on: bool | None) -> bool:
    user32 = ctypes.windll.user32
    now = bool(user32.GetKeyState(key) & 1)
    if on is not None and on != now:
        user32.keybd_event(key, 0x45, 1, 0)
        user32.keybd_event(key, 0x45, 3, 0)
        return on
    return now


def caps(on: bool | None = None) -> bool:
    return _lock(0x14, on)


def num(on: bool | None = None) -> bool:
    return _lock(0x90, on)


def power_mode(wanted: str = "") -> str:
    """How hard the PC works; returns what it is now."""
    from comtypes import GUID

    power = ctypes.windll.powrprof
    if wanted:
        power.PowerSetActiveOverlayScheme(GUID("{" + MODES[wanted][0] + "}"))
        time.sleep(0.1)
    now = GUID()
    power.PowerGetEffectiveOverlayScheme(ctypes.byref(now))
    return next((said for guid, said in MODES.values() if guid in str(now).lower()), "balanced")


def second_screen(how: str) -> str:
    if ctypes.windll.user32.GetSystemMetrics(80) < 2 and how in ("duplicate", "extend", "second_only") and not _more_than_one():
        return "I see no second screen connected."
    subprocess.Popen(["DisplaySwitch.exe", SCREENS[how][0]], creationflags=NO_WINDOW)
    return SCREENS[how][1]


def _more_than_one() -> bool:
    """Whether a second monitor is plugged in, also when it is not used at the moment."""
    try:
        import win32com.client

        return len(win32com.client.GetObject(r"winmgmts:\\.\root\wmi").ExecQuery("SELECT InstanceName FROM WmiMonitorID WHERE Active=TRUE OR Active=FALSE")) > 1
    except Exception:
        return True  # let Windows decide


def goes_dark(minutes: int):
    """When the screen goes dark by itself; 0 is never."""
    for line in ("monitor-timeout-ac", "monitor-timeout-dc"):
        subprocess.run(["powercfg", "/change", line, str(minutes)], creationflags=NO_WINDOW, timeout=5, check=True)


# -- through the Settings app ----------------------------------------------------------------------


def dark_after() -> tuple[int, int] | None:
    """After how many minutes the screen goes dark, plugged in and on battery."""
    said = subprocess.run(["powercfg", "/query", "SCHEME_CURRENT", "SUB_VIDEO", "VIDEOIDLE"], creationflags=NO_WINDOW, timeout=5, capture_output=True, text=True, errors="replace").stdout
    found = re.findall(r"0x([0-9a-f]{8})\s*$", said, re.M | re.I)[-2:]
    return tuple(int(x, 16) // 60 for x in found) if len(found) == 2 else None


def _settings() -> apps.Window | None:
    return next((x for x in apps.windows() if x.exe.lower() in ("applicationframehost", "systemsettings") and re.fullmatch(r"settings|einstellungen", x.title, re.I)), None)


def _toggle(thing: clicking.Thing):
    return clicking._pattern(thing, 10015, "IUIAutomationTogglePattern")


def _find(window: apps.Window, label: str) -> clicking.Thing | None:
    wanted = apps.words(label)
    those = [t for t in clicking.things(window) if t.name and _toggle(t)]
    if exact := next((t for t in those if apps.words(t.name) == wanted), None):
        return exact
    scored = sorted(((clicking._likeness(wanted, t.name), i) for i, t in enumerate(those)), reverse=True)
    if scored and scored[0][0] >= 0.6:
        return those[scored[0][1]]
    near = closest(wanted, [apps.words(t.name) for t in those])
    return next(t for t in those if apps.words(t.name) == near[0][1]) if near and near[0][0] >= 0.8 else None


def _open_row(window: apps.Window, row: str):
    from spotify_window import uia

    ask, core = uia()
    found = ask.ElementFromHandle(window.handle).FindAll(4, ask.CreatePropertyCondition(30003, 50026))
    for i in range(found.Length):
        if not found.GetElement(i).CurrentName.lower().startswith(row.lower()):
            continue
        inside = found.GetElement(i).FindAll(4, ask.CreatePropertyCondition(30003, 50000))
        for k in range(inside.Length):
            if more := inside.GetElement(k).GetCurrentPattern(10005):
                more = more.QueryInterface(core.IUIAutomationExpandCollapsePattern)
                if more.CurrentExpandCollapseState == 0:
                    more.Expand()
                    time.sleep(0.6)
                return


def _press(window: apps.Window, thing: clicking.Thing, label: str, on: bool | None) -> bool | None:
    """How the switch stands, after bringing it to where they want it."""
    now = _toggle(thing).CurrentToggleState == 1
    if on is None or now == on:
        return now
    for patience in (2, 5):  # on a page that is still loading, the first press can get lost; radios take a moment
        _toggle(thing).Toggle()
        until = time.monotonic() + patience
        while time.monotonic() < until:
            time.sleep(0.3)
            if (there := _find(window, label)) and (_toggle(there).CurrentToggleState == 1) == on:
                return on
        if not (thing := _find(window, label)):
            return None
    return not on


def through_settings(switch: Switch, on: bool | None) -> bool | None:
    """Flip it on its page and look again; None if there is no such switch on this PC. Runs on the "windows" thread."""
    before, was = next(iter(apps.windows()), None), _settings()
    os.startfile(f"ms-settings:{switch.page}")
    try:
        until, thing, window = time.monotonic() + 7, None, None
        while not thing and time.monotonic() < until:
            time.sleep(0.35)
            if not (window := _settings()):
                continue
            if switch.inside:
                _open_row(window, switch.inside)
            thing = _find(window, switch.label)
        if not thing:
            return None
        return _press(window, thing, switch.label, on)
    finally:
        if not was and (mine := _settings()):
            ctypes.windll.user32.PostMessageW(w.HWND(mine.handle), 0x10, 0, 0)
            until = time.monotonic() + 1.5
            while _settings() and time.monotonic() < until:
                time.sleep(0.1)
            time.sleep(0.25)  # opened again while it closes, it would stay away
        if before and before.title != "Settings":
            apps.focus(before.handle)


def flip(switch: Switch, on: bool | None) -> bool | None:
    if switch.direct:
        return globals()[switch.direct](on)
    return through_settings(switch, on)
