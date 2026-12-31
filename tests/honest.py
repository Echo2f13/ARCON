"""With failures forced on every action that can be looked at, no answer claims success. Windows, pages and radios are stand-ins."""

import asyncio
import re
from datetime import datetime, timedelta

import shared_path as base

import agenda
import counts
import messages
import notes
import pagefile
import pc
import routines
import runner
import server
import settings
import skills
import switches
import vault
from runner import How

base.logger.remove()

ok, turn = base.ok, base.turn
CLAIMS = re.compile(r"\b(?:done|set|saved|added|noted|okay|gone|now|on\b(?! your)|at \d+ percent)\b", re.I)
world = {"brightness": 40, "bluetooth": True, "wifi": True, "lock": False, "dark": False, "power": "balanced", "screen": (10, 10), "microphone": False, "sound": "a", "switch": False}
stuck = False


def put(key, value):
    if not stuck:
        world[key] = value


async def radio(kind, on=None):
    if on is not None:
        put(kind, on)
    return world[kind]


def stand_in():
    async def here(job, *args):
        return job(*args)

    skills.on_com = pc.on_com = settings.on_com = here
    pc.get_brightness, pc.set_brightness, pc.radio = lambda: world["brightness"], lambda v: put("brightness", v), radio
    pc.lock, pc.clicking = lambda: put("lock", True), type("C", (), {"locked": staticmethod(lambda: world["lock"])})
    settings.is_dark, settings.set_dark = lambda: world["dark"], lambda v: put("dark", v)
    settings.outputs, settings.output_now = lambda: [("a", "Speakers", 1), ("b", "Headphones", 3)], lambda: world["sound"]
    settings.send_sound_to = lambda v: put("sound", v)
    settings.microphone = lambda mute=None: (put("microphone", mute) if mute is not None else None, world["microphone"])[1]
    modes = {k: said for k, (_, said) in switches.MODES.items()}
    world["power"] = modes["balanced"]
    switches.power_mode = lambda wanted="": (put("power", modes[wanted]) if wanted else None, world["power"])[1]
    switches.dark_after = lambda: world["screen"]
    switches.goes_dark = lambda m: put("screen", (m, m))
    one = switches.Switch("Night light", "night light", "", "Night light", direct="fake")
    switches.meant = lambda name: one
    switches.flip = lambda switch, on: (put("switch", on) if on is not None else None, world["switch"])[1]


day = f"{datetime.now() + timedelta(days=2):%Y-%m-%d}"
CASES = [
    (pc.Computer, {"do": "brightness", "level": 70}, "brightness"), (pc.Computer, {"do": "bluetooth", "on": "off"}, "bluetooth"), (pc.Computer, {"do": "wifi", "on": "off"}, "wifi"),
    (settings.Settings, {"do": "dark"}, "dark"), (settings.Settings, {"do": "sound_to", "name": "headphones"}, "sound"), (settings.Settings, {"do": "power_mode", "name": "performance"}, "power"),
    (settings.Settings, {"do": "screen_after", "minutes": 20.0}, "screen"), (settings.Settings, {"do": "mic_off", "yes": True}, "microphone"), (settings.Settings, {"do": "switch", "name": "night light", "switch": "on"}, "switch"),
    (pc.Computer, {"do": "lock"}, "lock"),
]  # fmt: skip
PAGES = [
    (agenda.Agenda, {"do": "add", "name": "dentist", "date": day, "time": "15:00"}, vault.CALENDAR), (counts.Counts, {"do": "log", "name": "coffee", "amount": 1.0}, vault.COUNTS),
    (routines.Routines, {"do": "make", "name": "Good night", "say": ["good night"], "steps": ["pause the music"]}, vault.ROUTINES), (messages.Messages, {"do": "save_number", "to": "Zoya", "number": "9000000001"}, vault.PEOPLE),
    (notes.Notes, {"do": "add", "list": "shopping", "items": ["milk"]}, "Shopping"), (notes.Notes, {"do": "note", "text": "The key is blue."}, vault.NOTES),
]  # fmt: skip


async def do(kind, want) -> runner.Result:
    return runner.adapted(await kind().act(want, turn("x")), False)


async def main():
    global stuck
    stand_in()
    for kind, want, key in CASES:
        name, was = f"{kind.__name__} {want['do']}", world[key]
        stuck = True
        came = await do(kind, want)
        ok(f"{name}: did not take, and it says so", came.how != How.DONE and not CLAIMS.search(came.say.split("I tried, but")[-1].replace("Windows left it", "")), came)
        stuck = False
        came = await do(kind, want)
        ok(f"{name}: took", came.how == How.DONE and came.checked and world[key] != was, (came, world[key]))
        if key != "lock":
            back = await runner.undo_last(kind.__name__)
            ok(f"{name}: undone", back.how == How.DONE and world[key] == was, (back, world[key], was))
    real = vault.write
    for kind, want, page in PAGES:
        name, file = f"{kind.__name__} {want['do']}", vault.page(page)
        before = vault.read(file)

        def refuses(file, text):
            raise PermissionError("held")

        vault.write = refuses
        came = await do(kind, want)
        ok(f"{name}: page not written, and it says so", came.how == How.NOT_DONE and not re.match(r"(?:added|noted|saved|okay)", came.say, re.I), came)
        vault.write = real
        came = await do(kind, want)
        ok(f"{name}: written", came.how == How.DONE and vault.read(file) != before, came)
        back = await runner.undo_last(kind.__name__)
        ok(f"{name}: undone", back.how == How.DONE and vault.read(file) == before, (back, vault.read(file)[-200:], before[-200:]))
    # no action without a card or a reason
    print("features with a card:", ", ".join(sorted({a for a, _ in runner.cards})))
    print("cannot be looked at:", "; ".join(f"{k} ({v})" for k, v in runner.UNSEEN.items()))
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


if __name__ == "__main__":
    asyncio.run(main())
