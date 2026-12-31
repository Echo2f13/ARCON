"""Typing into a window and looking at it. The text boxes are real ones of Windows in hidden windows of another program; no key is pressed and nothing comes to the front."""

import asyncio
import ctypes
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

if sys.argv[1:] == ["boxes"]:  # the other program
    user32 = ctypes.WinDLL("user32")
    user32.CreateWindowExW.restype = ctypes.c_void_p
    ctypes.WinDLL("Msftedit.dll")
    for name in ("Edit", "RICHEDIT50W"):
        print(user32.CreateWindowExW(0, name, "", 0x4 | 0x40, 0, 0, 300, 200, None, None, None, None), flush=True)
    message = ctypes.create_string_buffer(64)
    while user32.GetMessageW(message, None, 0, 0) > 0:
        user32.DispatchMessageW(message)
    sys.exit()

import shared_path as base  # noqa: E402 (its stand-ins and temporary folders)
import hands  # noqa: E402
import notes  # noqa: E402
import windowing as win  # noqa: E402
from runner import How  # noqa: E402

ok, turn = base.ok, base.turn
LONG = "Hi, my name is Sam, I'm 30 years old, and this is December 31st, around after 12. So I made my website, it's not a website, it's a software, it's an AI assistant called ARCON."
window = SimpleNamespace(handle=77, exe="notepad", title="Untitled - Notepad")
win.front, win.named = lambda: window, lambda name: window if name else None
win.sight.in_front, win.sight.secret = lambda: window, lambda w: False
win.into_password, win.into_a_box, win.clicking.locked = lambda: False, lambda w: None, lambda: False
win.clicking._chromium = lambda w: False
win.apps.app_of = lambda w: "Notepad"
win.on_com = lambda job, *args: asyncio.to_thread(job, *args)
pressed = []
win._send = lambda events: pressed.append(events)
win.press = lambda keys: pressed.append(keys)


async def boxes():
    other = subprocess.Popen([sys.executable, __file__, "boxes"], stdout=subprocess.PIPE, text=True)
    try:
        for kind in ("plain", "rich"):
            box = int(other.stdout.readline())
            win.text_box = lambda w, box=box: box
            w = win.Windowing()
            dictation = win.Dictation(w)
            await dictation.act({"do": "dictate"}, turn("I'll start dictating"))
            await dictation.take(LONG)
            await dictation.take("And it works, na\u00efve \u20b9500 \U0001f600.")
            whole = LONG + " And it works, na\u00efve \u20b9500 \U0001f600."
            ok(f"{kind} box: every letter is there", win.standing(box) == whole, win.standing(box))
            say = await dictation.take("Stop dictating.")
            ok(f"{kind} box: it counts the words", say.startswith("Okay, I stopped") and not dictation.on, say)
            came = await w.act({"do": "read_back"}, turn("what did you write?"))
            ok(f"{kind} box: reads back what stands there", came.say == whole and came.how == How.DONE, came)
            win._tell(box, 0xC, 0, ctypes.c_wchar_p("Hi,rrrrrrrrrrrrrr 12."))
            came = await w.act({"do": "read_back"}, turn("what did you write?"))
            ok(f"{kind} box: says it when something else stands there", came.how == How.NOT_DONE and "rrrr" in came.say and w.hide, came)
            step = hands.Step("window", {"do": "type", "app": "Notepad"}, "x")
            heard = "Yeah, I want the text, remove whatever is written on the notepad and type what I said to you just before."
            step = hands.mended([step], heard)[0]
            came = await w.act(step.want, turn(heard))
            ok(f"{kind} box: replaces it with what was said before", win.standing(box) == whole and came.how == How.DONE, (came, win.standing(box)))
            await w.act({"do": "type", "text": "One\nTwo"}, turn("x"))
            ok(f"{kind} box: a new line", win.standing(box).replace("\r\n", "\n").replace("\r", "\n") == whole + "One\nTwo", win.standing(box))
        ok("no key was pressed for any of it", not pressed, pressed[:2])
    finally:
        other.terminate()


async def keys():
    """A window with a box of its own kind: letters go as keys, and the result is looked at."""
    win.text_box = lambda w: 0
    screen = SimpleNamespace(text="", ruins=False)
    win.write = lambda text, new_line, at_once=40, into=0: setattr(screen, "text", screen.text + ("Hi,rrrrrrr 12." if screen.ruins else text)) or steps.append(at_once)
    win.standing = lambda box: screen.text
    steps, w = [], win.Windowing()
    came = await w.act({"do": "type", "text": LONG}, turn("x"))
    ok("keys: letter by letter, looked at, done", came.how == How.DONE and steps == [1], (came, steps))
    screen.ruins = True
    came = await w.act({"do": "type", "text": LONG}, turn("x"))
    ok("keys: ruined text is not called done", came.how == How.NOT_DONE and "didn't come out right" in came.say, came)
    win.standing = lambda box: None
    came = await w.act({"do": "type", "text": LONG}, turn("x"))
    ok("keys: a window that cannot be read is not called checked", came.how == How.CANNOT_TELL, came)


async def lists():
    n = notes.Notes()
    file = notes.FOLDER / "Shopping.md"
    for given in ("", "shopping", "latest", "to-do"):
        file.write_text("# Shopping\n", "utf-8")
        await n.act({"do": "add", "list": "shopping", "items": ["milk"]}, turn("add milk"))
        base.runner.book._run("INSERT INTO jobs (number, ability, how, started) VALUES (?, 'Music', 'done', ?)", f"x{given}", base.time.time() + 0.01)
        came = await n.act({"do": "undo", "list": given}, turn("Undo the latest change to my shopping list."))
        ok(f"list undo, when the reader gives {given or 'no list'!r}", came.how == How.DONE and "milk" not in file.read_text("utf-8"), came)


async def main():
    for part in (boxes, keys, lists):
        try:
            await part()
        except Exception as e:
            ok(f"{part.__name__} ran to its end", False, repr(e))
    print(f"\n{base.good} right, {len(base.bad)} wrong")


asyncio.run(main())
