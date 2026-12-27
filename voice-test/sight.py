"""Looks at windows: the picture, the exact text the program knows, and where its buttons are.

A picture alone has to be made smaller for the model, which blurs small print, and it ends at the edge of the
window. Browsers, editors, terminals and Office also tell Windows their text, the way screen readers get it. That
is exact, and has what is further down the page too. Nothing here leaves this PC.
"""

import base64
import ctypes
import io
import re
import time
from ctypes import wintypes as w
from typing import NamedTuple

from loguru import logger
from PIL import Image, ImageChops, ImageGrab

import apps

user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
for function in (user32.GetWindowDC, gdi32.CreateCompatibleDC, gdi32.CreateCompatibleBitmap, gdi32.SelectObject, user32.MonitorFromWindow):
    function.restype = ctypes.c_void_p
WIDEST = 1600  # about 1400 tokens and 1.2 s; smaller makes small letters unreadable
SHOWN, MORE = 6000, 7000  # characters of text for the model: what is in view, and what is further up or down
SECRET = {"1password", "bitwarden", "keepass", "keepassxc", "lastpass", "dashlane", "nordpass", "protonpass", "enpass", "credentialuibroker"}


class Seen(NamedTuple):
    """What a program tells about its window."""

    shown: str = ""  # the text in view
    text: str = ""  # all of the page or document
    controls: list[tuple[str, str, str]] = []  # buttons and so on: name, kind, where in the window


# -- windows ---------------------------------------------------------------------------------------


def secret(window: apps.Window) -> bool:
    return window.exe.lower().replace(" ", "") in SECRET


def _open_windows() -> list[apps.Window]:
    """The windows that can be looked at, the one in front first."""
    return [x for x in apps.windows() if x.title != "ARCON" and not user32.IsIconic(w.HWND(x.handle))]


def in_front() -> apps.Window | None:
    """The window the user looks at: the front one that is not ARCON's own."""
    return next(iter(_open_windows()), None)


def _monitor(window: apps.Window | None) -> int:
    return user32.MonitorFromWindow(w.HWND(window.handle if window else 0), 1) or 0


OTHER_SCREEN = re.compile(r"\b(other|second|left|right|external|big) (screen|monitor|display)\b", re.I)
NAMED = re.compile(r"\b(?:in|on|at|inside|from|with) (?:the |my )?([\w .+-]{2,30}?)(?: (?:window|app|tab|program))?(?= (?:say|mean|about|is|now)\b|\W*$)", re.I)


def meant(question: str) -> tuple[apps.Window | None, bool]:
    """The window a question is about, and whether it has to be all of the monitor."""
    found = _open_windows()
    front = found[0] if found else None
    if OTHER_SCREEN.search(question) and user32.GetSystemMetrics(80) > 1:
        other = next((x for x in found if _monitor(x) != _monitor(front)), None)
        return other, other is not None and bool(re.search(r"\b(whole|entire|all)\b", question, re.I))
    for name in NAMED.findall(question):
        name = apps.words(name)
        if name in KINDS:
            wanted = KINDS[name]
        elif len(name) > 2 and name not in NO_NAME:
            wanted = {name.replace(" ", "")}
        else:
            continue
        for x in found:
            if apps.words(x.exe).replace(" ", "") in wanted or any(n in apps.words(x.title.rsplit(" - ", 1)[-1]).replace(" ", "") for n in wanted):
                return x, False
    return front, bool(re.search(r"\b(whole|entire|full|all of my|desktop)\b", question, re.I))


NO_NAME = {"screen", "page", "window", "this", "that", "front", "picture", "code", "error", "email", "mail", "text", "table", "chat", "message", "document", "file", "corner", "top", "bottom", "middle", "left", "right", "end", "it", "here", "there"}  # fmt: skip
KINDS = {
    "terminal": {"windowsterminal", "powershell", "cmd", "pwsh", "conhost", "wezterm", "alacritty"},
    "browser": {"msedge", "chrome", "firefox", "brave", "opera"},
    "edge": {"msedge"},
    "editor": {"code", "cursor", "notepad", "devenv", "pycharm64", "idea64", "sublimetext", "zed"},
    "vs code": {"code"},
}  # fmt: skip


# -- pictures --------------------------------------------------------------------------------------


def _frame(window: apps.Window) -> w.RECT:
    """The window without its shadow."""
    area = w.RECT()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(w.HWND(window.handle), 9, ctypes.byref(area), ctypes.sizeof(area))
    return area


def picture(window: apps.Window) -> Image.Image:
    """The window itself, also where another one, like ARCON's, lies on top of it."""
    area, outer = _frame(window), w.RECT()
    user32.GetWindowRect(w.HWND(window.handle), ctypes.byref(outer))
    wide, high = outer.right - outer.left, outer.bottom - outer.top
    if wide < 40 or high < 40:
        raise ValueError("the window is too small to read")
    screen = user32.GetWindowDC(w.HWND(window.handle))
    memory = gdi32.CreateCompatibleDC(ctypes.c_void_p(screen))
    bitmap = gdi32.CreateCompatibleBitmap(ctypes.c_void_p(screen), wide, high)
    try:
        gdi32.SelectObject(ctypes.c_void_p(memory), ctypes.c_void_p(bitmap))
        done = user32.PrintWindow(w.HWND(window.handle), ctypes.c_void_p(memory), 2)  # 2: also what the graphics card drew
        header = (ctypes.c_int32 * 10)(40, wide, -high, 1 | 32 << 16)
        data = ctypes.create_string_buffer(wide * high * 4)
        gdi32.GetDIBits(ctypes.c_void_p(memory), ctypes.c_void_p(bitmap), 0, high, data, header, 0)
    finally:
        gdi32.DeleteObject(ctypes.c_void_p(bitmap))
        gdi32.DeleteDC(ctypes.c_void_p(memory))
        user32.ReleaseDC(w.HWND(window.handle), ctypes.c_void_p(screen))
    shown = Image.frombuffer("RGB", (wide, high), data, "raw", "BGRX", 0, 1)
    shown = shown.crop((area.left - outer.left, area.top - outer.top, area.right - outer.left, area.bottom - outer.top))
    low, top = shown.convert("L").getextrema()
    if not done or top - low < 8:  # some programs do not draw themselves on request
        shown = ImageGrab.grab((area.left, area.top, area.right, area.bottom), all_screens=True)
    return shown


def whole_screen(window: apps.Window | None) -> Image.Image:
    """All of the monitor that window is on."""

    class Monitor(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("all", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]

    info = Monitor(ctypes.sizeof(Monitor))
    user32.GetMonitorInfoW(ctypes.c_void_p(_monitor(window)), ctypes.byref(info))
    return ImageGrab.grab((info.all.left, info.all.top, info.all.right, info.all.bottom), all_screens=True)


def sharper(image: Image.Image, question: str = "") -> Image.Image:
    """Only the part that matters, so that it need not be made so small: the corner or side the question is about,
    without empty edges."""
    image = image.convert("RGB")
    wide, high = image.size
    if not re.search(r"\bwhere\b|\bbutton\b", question, re.I):  # those need to see the sides
        left, top, right, bottom = 0, 0, wide, high
        if re.search(r"\b(on|in|at|to) (the |my )?(very )?(top|upper|bottom|lower|left|right)\b", question, re.I):
            side = lambda *names: re.search(rf"\b({'|'.join(names)})\b", question, re.I)
            top, bottom = (0, high * 11 // 20) if side("top", "upper") else (high * 9 // 20, high) if side("bottom", "lower") else (0, high)
            left, right = (0, wide * 11 // 20) if side("left") else (wide * 9 // 20, wide) if side("right") else (0, wide)
            image = image.crop((left, top, right, bottom))
        corner = image.getpixel((image.width - 3, image.height - 3))  # the background is what the far corner has
        box = ImageChops.difference(image, Image.new("RGB", image.size, corner)).convert("L").point(lambda v: 255 * (v > 12)).getbbox()
        if box and box[2] - box[0] > 60 and box[3] - box[1] > 20:
            image = image.crop((max(0, box[0] - 12), max(0, box[1] - 12), min(image.width, box[2] + 12), min(image.height, box[3] + 12)))
    return image


def packed(image: Image.Image) -> str:
    image = image.convert("RGB")
    if image.width > WIDEST or image.height > WIDEST:
        image.thumbnail((WIDEST, WIDEST), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92)
    return base64.b64encode(out.getvalue()).decode()


async def words_in(image: Image.Image) -> str:
    """The text in a picture, by Windows' own text recognition."""
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        return ""
    image = image.convert("RGBA")
    if max(image.size) * 2 < OcrEngine.max_image_dimension:
        image = image.resize((image.width * 2, image.height * 2), Image.LANCZOS)
    r, g, b, a = image.split()
    writer = DataWriter()
    writer.write_bytes(Image.merge("RGBA", (b, g, r, a)).tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, image.width, image.height)
    return "\n".join(line.text for line in (await engine.recognize_async(bitmap)).lines)


# -- what the program tells ------------------------------------------------------------------------

BUTTON, CHECK, LINK, ITEM, TAB, DOCUMENT, EDIT = 50000, 50002, 50005, 50011, 50019, 50030, 50004
CONTROLS = {BUTTON: "button", CHECK: "checkbox", LINK: "link", ITEM: "menu item", TAB: "tab", EDIT: "field", 50003: "list", 50013: "option"}


def ask_program(window: apps.Window, controls: bool = True) -> Seen:
    """The text and, if wanted, the controls of a window, as far as the program tells them. Runs on the "windows"
    thread."""
    from spotify_window import uia

    ask, core = uia()
    is_ = ask.CreatePropertyCondition
    # A browser needs a moment when it is asked for the first time.
    until = time.monotonic() + (3.5 if window.exe.lower() in KINDS["browser"] else 0)
    seen = Seen()
    try:
        root = ask.ElementFromHandle(window.handle)
        has_text = ask.CreateAndCondition(is_(30040, True), is_(30022, False))  # knows its text, and is not off the screen
        while True:
            best: tuple[int, str, str] = (0, "", "")
            found = root.FindAll(4, ask.CreateAndCondition(has_text, ask.CreateOrCondition(is_(30003, DOCUMENT), ask.CreateOrCondition(is_(30003, EDIT), is_(30003, 50020)))))
            for i in range(min(found.Length, 40)):
                part = found.GetElement(i)
                if part.CurrentIsPassword or not (pattern := part.GetCurrentPattern(10014)):
                    continue
                box = part.CurrentBoundingRectangle
                size = (box.right - box.left) * (box.bottom - box.top)
                if size <= best[0]:
                    continue
                pattern = pattern.QueryInterface(core.IUIAutomationTextPattern)
                text = pattern.DocumentRange.GetText(200000)
                if len(text.strip()) > 40:
                    ranges = pattern.GetVisibleRanges()
                    best = size, "\n".join(ranges.GetElement(j).GetText(20000) for j in range(min(ranges.Length, 200))), text
            seen = Seen(_clean(best[1]), _clean(best[2]))
            if best[0] or time.monotonic() > until:
                break
            time.sleep(0.2)
        if controls:
            seen = seen._replace(controls=_controls(root, ask, is_, _frame(window)))
    except Exception as e:  # the window changed or closed while it was read
        logger.debug(f"The window did not tell its text: {e!r}")
    return seen


def _clean(text: str) -> str:
    lines = (" ".join(line.split(" ")).rstrip() for line in text.replace("\r", "\n").replace("\ufffc", " ").splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _controls(root, ask, is_, area: w.RECT) -> list[tuple[str, str, str]]:
    either = is_(30003, BUTTON)
    for kind in list(CONTROLS)[1:]:
        either = ask.CreateOrCondition(either, is_(30003, kind))
    wanted = ask.CreateCacheRequest()
    for detail in (30005, 30003, 30001):
        wanted.AddProperty(detail)
    found = root.FindAllBuildCache(4, ask.CreateAndCondition(either, is_(30022, False)), wanted)
    controls = []
    for i in range(min(found.Length, 1500)):
        item = found.GetElement(i)
        box = item.CachedBoundingRectangle
        if (name := " ".join((item.CachedName or "").split())) and box.right > box.left:
            controls.append((name[:80], CONTROLS[item.CachedControlType], where((box.left + box.right) // 2 - area.left, (box.top + box.bottom) // 2 - area.top, area.right - area.left, area.bottom - area.top)))
    return controls


def where(x: int, y: int, wide: int, high: int) -> str:
    """In words, like "top right"."""
    row = ("at the top", "", "at the bottom")[0 if y < high * 0.3 else 2 if y > high * 0.7 else 1]
    side = ("left", "in the middle", "right")[0 if x < wide / 3 else 2 if x > wide * 2 / 3 else 1]
    if not row:
        return "in the middle" if side == "in the middle" else f"on the {side} side, halfway down"
    return f"{row}, in the middle" if side == "in the middle" else f"{row} {side}"


SMALL = {"the", "a", "an", "is", "are", "do", "does", "did", "what", "where", "when", "who", "how", "why", "which", "this", "that", "on", "in", "at", "of", "to", "i", "my", "me", "it", "they", "for", "and", "or", "can", "you", "see", "screen", "page", "window", "there", "about", "any", "say", "says", "much", "many", "with", "was", "be", "have", "has", "if", "button", "find", "tell", "click", "press"}  # fmt: skip


def _roots(text: str) -> set[str]:
    return {word[:5] if len(word) > 5 else word for word in apps.words(text).split() if word not in SMALL}


def fitting(question: str, controls: list[tuple[str, str, str]]) -> list[str]:
    """The buttons and so on that a question may be about."""
    asked, found = _roots(question), []
    for name, kind, place in controls:
        hits = len(asked & _roots(name))
        if hits and (line := f'{kind} "{name}" {place}') not in [f for _, f in found]:
            found.append((hits / (1 + len(name.split()) / 8), line))
    return [line for _, line in sorted(found, key=lambda f: -f[0])[:8]]


def further(question: str, seen: Seen) -> str:
    """The parts of a long page that are not in view but fit the question; all of it if it is short."""
    in_view = set(seen.shown.splitlines())
    lines = [line for line in seen.text.splitlines() if line.strip() and line not in in_view]
    if sum(map(len, lines)) <= MORE:
        return "\n".join(lines)
    asked = _roots(question)
    points = [len(asked & _roots(line)) for line in lines]
    near = [p + 0.6 * max([0, *points[max(0, i - 2) : i], *points[i + 1 : i + 3]]) for i, p in enumerate(points)]
    chosen, size = set(), 0
    for i in sorted(range(len(lines)), key=lambda i: (-near[i], i)):
        if size + len(lines[i]) > MORE:
            break
        chosen.add(i)
        size += len(lines[i])
    return "\n".join(lines[i] for i in sorted(chosen))
