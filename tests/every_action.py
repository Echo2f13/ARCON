"""Every action has a look or a written reason, and files, windows, music and builds never claim what did not happen.
Everything is a stand-in: files are in a temporary folder, the Recycle Bin is a folder, no window and no player is real."""

import asyncio
import json
import os
import shutil
import time
from types import SimpleNamespace

import shared_path as base

os.environ["ARCON_ROUGH"] = str(base.ROOM / "rough.json")

import files
import filing
import hands
import jobs
import music
import pagefile
import places
import rough
import runner
import skills
import server  # noqa: F401 (loads every feature)
import windowing
import wordbook
from runner import How

ok, turn = base.ok, base.turn
HOME = base.ROOM / "home"
BIN = base.ROOM / "bin"
rough.STATE = base.ROOM / "rough.json"


def coverage():
    none = []
    for tool in hands.TOOLS:
        about = tool["function"]
        for do in about["parameters"]["properties"].get("do", {}).get("enum") or [""]:
            ability, want = hands.form(hands.Step(about["name"], {"do": do}, "x"))
            key = ability, want.get("do", do) or ""
            if ability in hands.ABILITY.values() and key not in runner.cards and f"{key[0]} {key[1]}".strip() not in runner.UNSEEN:
                none.append(" ".join(key))
    ok("every action has a card or a reason", not none, none)
    both = [k for k in runner.UNSEEN if tuple(k.split(" ", 1)) in runner.cards]
    ok("none has both", not both, both)
    kinds, clash = [skills.Skill], []
    for kind in kinds:
        kinds += kind.__subclasses__()
        clash += [kind.__name__] if kind is not skills.Skill and "_run" in vars(kind) else []
    ok("no feature hides the shared path by a function of the same name", not clash and len(kinds) > 40, clash)
    ok("every card that can be undone knows how, or says no", all(c.look for c in runner.cards.values()), [k for k, c in runner.cards.items() if not c.look])


def folders():
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(BIN, ignore_errors=True)
    for name in ("Downloads", "Documents", "Desktop", "Pictures", "Videos", "Music"):
        (HOME / name).mkdir(parents=True)
    BIN.mkdir()
    for name in ("invoice march.pdf", "invoice april.pdf", "holiday.jpg", "song.mp3"):
        (HOME / "Downloads" / name).write_text(name, "utf-8")


def stand_in():
    async def here(job, *args):
        return job(*args)

    filing.on_com = windowing.on_com = music.on_com = here
    filing.ROOTS = [HOME]
    files.known_folder = lambda name: HOME / name.capitalize() if (HOME / name.capitalize()).exists() else None
    files.find_folder = lambda name, *_: []
    files.find_files = lambda *_: []

    def recycle(paths):
        for p in paths:
            shutil.move(p, BIN / p.name)

    def restore(paths):
        return sum(bool(shutil.move(BIN / p.name, p)) for p in paths if (BIN / p.name).exists())

    filing.recycle, filing.restore = recycle, restore


EMPTY = {"names": [], "keep": [], "kind": "", "from": "", "to": "", "new_name": "", "which": "", "older_days": 0}


async def file(do, ability=None, heard="do it", **want):
    ability = ability or filing.Filing()
    result = await ability._run(EMPTY | {"do": do} | want, turn(heard))
    return result, ability


async def yes(ability):
    want, ability.question = ability.question, None  # as handle() does it
    return await ability._run(want | {"yes": True}, turn("Yes."))


async def moving():
    down, docs = HOME / "Downloads", HOME / "Documents"
    folders()
    asked, ability = await file("move", names=["invoice march"], **{"from": "downloads", "to": "documents"})
    ok("moving asks first", asked.how == How.WAITING and (down / "invoice march.pdf").exists(), asked.say)
    done = await yes(ability)
    ok("moved, and looked at", done.how == How.DONE and done.checked and (docs / "invoice march.pdf").exists() and not (down / "invoice march.pdf").exists(), (done.say, done.how, done.checked))
    filing.undo.steps.clear()  # as after a restart
    back, _ = await file("undo")
    ok("taken back after a restart, too", "as it was" in back.say and (down / "invoice march.pdf").exists() and not (docs / "invoice march.pdf").exists(), back.say)
    real = shutil.move
    _, ability = await file("move", names=["invoice april"], **{"from": "downloads", "to": "documents"})
    filing.shutil.move = lambda a, b: b
    try:
        lost = await yes(ability)
    finally:
        filing.shutil.move = real
    ok("a move that did nothing is not called done", lost.how == How.NOT_DONE and "Moved" not in lost.say, (lost.say, lost.how))

    def busy(a, b):
        if "april" in str(a):
            raise PermissionError("open")
        return real(a, b)

    _, ability = await file("move", names=["invoice"], which="all", heard="Move the invoices to documents", **{"from": "downloads", "to": "documents"})
    filing.shutil.move = busy
    try:
        part = await yes(ability)
    finally:
        filing.shutil.move = real
    ok("half done is told as it is", "stayed" in part.say and part.how != How.DONE, (part.say, part.how))
    folders()
    _, ability = await file("delete", names=["holiday"], **{"from": "downloads"})
    gone = await yes(ability)
    ok("deleted means in the bin", gone.how == How.DONE and gone.checked and (BIN / "holiday.jpg").exists(), gone.say)
    back, _ = await file("undo")
    ok("and out again", (down / "holiday.jpg").exists(), back.say)
    keep, filing.recycle = filing.recycle, lambda paths: None
    _, ability = await file("delete", names=["holiday"], **{"from": "downloads"})
    still = await yes(ability)
    filing.recycle = keep
    ok("a bin that took nothing", still.how == How.NOT_DONE and "into the Recycle Bin" not in still.say, still.say)
    made, _ = await file("new_folder", new_name="Taxes", to="documents")
    ok("a new folder", made.how == How.DONE and made.checked and (docs / "Taxes").is_dir(), made.say)
    copied, _ = await file("copy", names=["holiday"], **{"from": "downloads", "to": "pictures"})
    ok("copied: both are there", copied.how == How.DONE and (down / "holiday.jpg").exists() and (HOME / "Pictures" / "holiday.jpg").exists(), copied.say)
    packed, _ = await file("zip", names=["invoice"], which="all", new_name="bills", heard="Zip the invoices", **{"from": "downloads"})
    ok("packed", packed.how == How.DONE and (down / "bills.zip").exists(), packed.say)
    out, _ = await file("unzip", names=["bills"], **{"from": "downloads"})
    ok("unpacked", out.how == How.DONE and (down / "bills" / "invoice march.pdf").exists() or (down / "bills").is_dir(), out.say)
    _, ability = await file("tidy", **{"from": "downloads"})
    tidy = await yes(ability)
    ok("tidied, looked at", tidy.how == How.DONE and tidy.checked and (down / "Music" / "song.mp3").exists(), (tidy.say, tidy.how))


async def windows():
    state = SimpleNamespace(zoomed=False, iconic=False, top=False, stuck=False)

    def show(_h, n):
        if not state.stuck:
            state.zoomed, state.iconic = n == 3, n == 6

    def to_front(_h, after, *_):
        if not state.stuck:
            state.top = (after.value or 0) & 0xFFFFFFFF in (0xFFFFFFFF,) or (after.value or 0) == 2**64 - 1

    windowing.user32 = SimpleNamespace(IsWindow=lambda h: True, IsZoomed=lambda h: state.zoomed, IsIconic=lambda h: state.iconic, IsWindowVisible=lambda h: True, ShowWindow=show,
                                       GetWindowLongW=lambda h, n: 8 if state.top else 0, SetWindowPos=to_front)  # fmt: skip
    window = SimpleNamespace(handle=77, exe="notepad", title="x")
    windowing.named, windowing.front, windowing.clicking.locked = lambda name: None, lambda: window, lambda: False
    windowing.apps.app_of = lambda x: "Notepad"
    want = {"app": "", "text": "", "button": "", "keys": "", "times": 1, "more": False, "how": "", "instead": False}
    for do in ("maximize", "minimize", "on_top"):
        state.stuck = False
        done = await windowing.Windowing()._run(want | {"do": do}, turn("x"))
        state.zoomed = state.iconic = state.top = False
        state.stuck = True
        not_ = await windowing.Windowing()._run(want | {"do": do}, turn("x"))
        ok(f"window {do}", done.how == How.DONE and done.checked and not_.how == How.NOT_DONE and "didn't go along" in not_.say, (done.say, done.how, not_.say, not_.how))


class Player:
    source_app_user_model_id = "test"

    def __init__(self, stuck):
        self.on, self.shuffled, self.stuck = True, False, stuck

    def get_playback_info(self):
        return SimpleNamespace(is_shuffle_active=self.shuffled, auto_repeat_mode=0)

    async def try_pause_async(self):
        self.on = self.on and self.stuck
        return True

    async def try_play_async(self):
        self.on = self.on or not self.stuck
        return True

    async def try_change_shuffle_active_async(self, on):
        self.shuffled = on and not self.stuck
        return True

    async def try_skip_next_async(self):
        return True


async def playing():
    music.playing = lambda p: p.on

    async def song(_p):
        return "Yellow", "Coldplay"

    music.song = song
    for stuck in (False, True):
        for do in ("pause", "shuffle"):
            player = Player(stuck)

            async def players(player=player):
                return [player]

            music.players = players
            came = await music.Music()._run({"do": do, "mode": "on"}, turn(do))
            ok(f"music {do}, the player {'ignores it' if stuck else 'does it'}", (came.how == How.NOT_DONE and "didn't do it" in came.say) if stuck else came.how == How.DONE and came.checked, (came.say, came.how))
    came = await music.Music()._run({"do": "next"}, turn("next"))
    ok("next, and nothing changed", came.how == How.CANNOT_TELL and "don't see" in came.say, (came.say, came.how))


async def small():
    wordbook.STATE = base.ROOM / "words.json"
    wordbook.book.read()
    came = await wordbook.Wordbook()._run({"do": "learn", "word": "Xylem", "heard": ""}, turn("Learn the word Xylem"))
    ok("a learned word is in the file", came.how == How.DONE and came.checked and "Xylem" in json.loads(wordbook.STATE.read_text("utf-8"))["words"], came.say)
    keep, pagefile.vault.write = pagefile.vault.write, lambda *_: None
    try:
        lost = await wordbook.Wordbook()._run({"do": "learn", "word": "Zoro", "heard": ""}, turn("Learn the word Zoro"))
    finally:
        pagefile.vault.write = keep
    ok("one that could not be saved", lost.how == How.NOT_DONE and "Learned" not in lost.say, lost.say)

    places.STATE = base.ROOM / "places.json"

    async def find(_name, *_):
        return {"name": "Main Street", "text": "Springfield", "lat": 1.0, "lon": 1.0}

    places.find = find
    came = await places.Places()._run({"do": "save", "what": "home", "place": "Main Street"}, turn("My home is on Main Street"))
    ok("a place that was saved", came.how == How.DONE and came.checked and places.STATE.exists(), came.say)

    jobs.on_ports, jobs.about, jobs.theirs, ended = lambda: {4321: SimpleNamespace(pid=1)}, lambda p: "node", lambda p: True, []
    jobs.end_tree = ended.append
    ability = jobs.Jobs()
    await ability._run({"do": "free", "port": 4321}, turn("Free port 4321"))
    came = await yes(ability)
    ok("a port that is still in use is not called free", ended == [1] and came.how == How.NOT_DONE and "couldn't free" in came.say, came.say)


async def building():
    """Running a project's tests goes all the way to the start of the program."""
    started = []

    async def start(*what):
        started.append(what[0])

    ability, folder = jobs.Jobs(), SimpleNamespace(path=str(HOME), name="demo")
    ability._current = lambda do: folder
    jobs.called, jobs.command, jobs.desk = lambda f: "demo", lambda path, do: ("npm", ["npm", "test"]), SimpleNamespace(last=None, find=lambda *_: [], start=start)
    for do in ("test", "build", "dev"):
        came = await ability.act({"do": do}, turn(f"run the {do}"))
        ok(f"{do} is started", started and started.pop() == do and "demo" in came[0], came)


async def main():
    base.logger.remove()
    began = time.monotonic()
    coverage()
    stand_in()
    await moving()
    await windows()
    await playing()
    await small()
    await building()
    print(f"\n{base.good} right, {len(base.bad)} wrong, {time.monotonic() - began:.0f} s", flush=True)
    os._exit(bool(base.bad))


if __name__ == "__main__":
    asyncio.run(main())
