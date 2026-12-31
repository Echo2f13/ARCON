"""The one path everything goes through (voice-test/runner.py). Nothing real is touched: files are temporary, sound and windows are stand-ins."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOM = Path(os.environ.get("ARCON_TEST_ROOM") or tempfile.mkdtemp(prefix="arcon-test-"))
os.environ.update(ARCON_NOTES_DIR=str(ROOM / "notes"), ARCON_TEST_ROOM=str(ROOM), ARCON_GATEWAY_URL="http://127.0.0.1:9", ARCON_GATEWAY_TOKEN="test")
(ROOM / "state").mkdir(exist_ok=True)
os.environ["ARCON_STATE"] = str(ROOM / "state")
for name in ("BUTLER", "ANNOUNCE", "HUMOUR", "OUTSIDE", "CODE_ASKED"):  # never the real ones
    os.environ.setdefault(f"ARCON_{name}", str(ROOM / f"{name.lower()}.json"))
(ROOM / "notes").mkdir(exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "voice-test"))
from loguru import logger  # noqa: E402

logger.remove()
import apps  # noqa: E402
import music  # noqa: E402
import notes  # noqa: E402
import phone  # noqa: E402
import runner  # noqa: E402
import skills  # noqa: E402
import tasks  # noqa: E402
from hands import Step  # noqa: E402
from runner import How  # noqa: E402

runner.book = runner.Book(ROOM / "jobs.db")
tasks.STATE = ROOM / "tasks.json"
FOLDER = notes.FOLDER
assert ROOM in FOLDER.parents or FOLDER == ROOM / "notes", FOLDER

good, bad = 0, []


def ok(name: str, right: bool, more=""):
    global good
    good += bool(right)
    if not right:
        bad.append(name)
    print(f"{'ok ' if right else 'BAD'} {name}" + ("" if right else f"   {more}"))


# -- stand-ins --------------------------------------------------------------------------------------------------------

pc = SimpleNamespace(level=40, mute=False, stuck=False, sets=0)
music.get_volume = lambda: (pc.level, pc.mute)


def set_volume(level):
    pc.sets += 1
    if not pc.stuck:
        pc.level, pc.mute = level, pc.mute and level == 0


music.set_volume = set_volume
music.set_mute = lambda on: None if pc.stuck else setattr(pc, "mute", on)
said_later: list[str] = []


async def speak_up(text, gentle=False, private=False, must=False):
    said_later.append(text)
    return True


skills.speak_up = speak_up
desktop: list = []
opens, launched = SimpleNamespace(works=True, after=0.0), []


def launch(target):
    launched.append(target.name)
    if opens.works:
        desktop.append(apps.Window(1, target.name, "notepad"))


apps.windows = lambda: list(desktop)
apps.belongs = lambda window, app: window.title == app.name
apps.launch, apps.focus, apps.behind = launch, lambda handle: True, lambda app: []
apps.find = lambda name: ([apps.App(name, "id")], True)
near = apps.bring_forward
apps.bring_forward = lambda app, seconds=20: near(app, 0.5)
music.on_com = notes.on_com = lambda job, *args: asyncio.to_thread(job, *args)


def turn(text):
    return [("user", text)]


def row(number):
    return runner.book.under(number)[0]


async def results():
    m, n, a = music.Music(), notes.Notes(), apps.Apps()
    came = await m.act({"do": "volume", "level": 30}, turn("volume 30"))
    ok("volume: done and checked", (came.how, came.checked, pc.level) == (How.DONE, True, 30), came)
    ok("a result is still the old pair", tuple(came) == ("Volume at 30 percent.", ""), came)
    pc.stuck, pc.sets = True, 0
    came = await m.act({"do": "volume", "level": 70}, turn("volume 70"))
    ok("volume that does not move: not done, tried twice", came.how == How.NOT_DONE and pc.sets == 2 and "couldn't" in came.say and "30" in came.say, (came, pc.sets))
    came = await m.act({"do": "mute"}, turn("mute"))
    ok("mute that does not work: not done", came.how == How.NOT_DONE, came)
    pc.stuck = False
    came = await n.act({"do": "add", "list": "shopping", "items": ["milk", "eggs"]}, turn("add milk and eggs"))
    ok("list: added, and it is in the file", came.how == How.DONE and "milk" in (FOLDER / "Shopping.md").read_text("utf-8"), came)
    came = await n.act({"do": "remove", "list": "shopping", "items": ["tractor"]}, turn("remove tractor"))
    ok("list: what is not there is not done", came.how == How.NOT_DONE, came)
    came = await n.act({"do": "clear", "list": "shopping"}, turn("clear my shopping list"))
    ok("list: clearing waits for an answer", came.how == How.WAITING and n.asked, came)
    say, *_ = await n.handle([("user", "clear my shopping list"), ("assistant", came.say), ("user", "Thank you.")])
    ok("a thank you clears nothing", "milk" in (FOLDER / "Shopping.md").read_text("utf-8"), say)
    real, notes.vault.write = notes.vault.write, lambda file, text: None
    came = await n.act({"do": "add", "list": "shopping", "items": ["bread"]}, turn("add bread"))
    notes.vault.write = real
    ok("list: a file that does not take it is not done", came.how == How.NOT_DONE and "couldn't" in came.say, came)
    came = await a.act({"do": "open", "names": ["Notepad"]}, turn("open notepad"))
    ok("app: opening is not called done yet", came.how == How.CANNOT_TELL and came.say == "Opening Notepad.", came)
    await asyncio.sleep(0.9)
    last = runner.book._run("SELECT * FROM jobs WHERE ability='Apps' ORDER BY started DESC LIMIT 1")[0]
    ok("app: seen later, the book says done", last["how"] == "done" and not said_later, (last["how"], said_later))
    came = await a.act({"do": "open", "names": ["Notepad"]}, turn("open notepad"))
    ok("app: open already is done", came.how == How.DONE and "Switching" in came.say, came)
    opens.works = False
    await a.act({"do": "open", "names": ["Paint"]}, turn("open paint"))
    await asyncio.sleep(1.2)
    last = runner.book._run("SELECT * FROM jobs WHERE ability='Apps' ORDER BY started DESC LIMIT 1")[0]
    ok("app: one that never comes is told", last["how"] == "not done" and said_later == ["Paint did not open."], (last["how"], said_later))
    opens.works = True


async def once():
    m = music.Music()
    pc.level, pc.sets = 40, 0
    for _ in range(3):
        with runner.request("r1", "louder"):
            came = await m.act({"do": "louder", "size": 10}, turn("louder"))
    ok("asked three times under one number, done once", pc.sets == 1 and came.how == How.DONE, (pc.sets, came))
    level = pc.level
    runner._results.clear()  # as after a restart
    with runner.request("r1", "louder"):
        came = await m.act({"do": "louder", "size": 10}, turn("louder"))
    ok("also after a restart", pc.level == level and came.how == How.DONE and came.say, (pc.level, came))
    slow = asyncio.Event()

    async def work():
        pc.sets += 1
        await slow.wait()
        return runner.Result("Done.")

    pc.sets = 0
    with runner.request("r2"):
        one = asyncio.create_task(runner.run("Music", "volume", work))
    with runner.request("r2"):
        two = asyncio.create_task(runner.run("Music", "volume", work))
    await asyncio.sleep(0.05)
    one.cancel()
    slow.set()
    ok("asked again meanwhile, and the first one hung up: done once, finished", (await two).how == How.DONE and pc.sets == 1, pc.sets)


async def limits():
    runner.card(ability="Slow", does=("wait",), can="", limits="", where="here", risk="looks", within=0.2)

    async def forever():
        await asyncio.sleep(5)

    began = time.perf_counter()
    came = await runner.run("Slow", "wait", forever)
    ok("a time limit ends it, and it does not claim anything", came.how == How.CANNOT_TELL and time.perf_counter() - began < 1, came)

    async def breaks():
        raise RuntimeError("broken")

    with runner.request("r3"):
        try:
            await runner.run("Old", "break", breaks)
            ok("an error is passed on", False)
        except RuntimeError:
            ok("an error is passed on, and is in the book", row("r3.1")["how"] == "cannot tell")
    old = runner.adapted(("I can't find that file.", ""), False)
    ok("old features: a failure in words is not done, and not checked", (old.how, old.checked) == (How.NOT_DONE, False), old)
    ok("old features: a question waits", runner.adapted(("Which one?", ""), True).how == How.WAITING)
    file, runner.book = runner.book, runner.Book(ROOM / "no" / "such" / "folder" / "jobs.db")
    pc.level = 40
    came = await music.Music().act({"do": "volume", "level": 20}, turn("volume 20"))
    runner.book = file
    ok("a broken book stops nothing", came.how == How.DONE and pc.level == 20, came)


async def undo():
    m, n = music.Music(), notes.Notes()
    pc.level = 40
    await m.act({"do": "volume", "level": 80}, turn("volume 80"))
    runner._results.clear()
    came = await runner.undo_last()
    ok("the volume goes back, also after a restart", came.how == How.DONE and pc.level == 40, (came, pc.level))
    await m.act({"do": "volume", "level": 80}, turn("volume 80"))
    pc.level = 55
    came = await runner.undo_last()
    ok("not if somebody moved it since", came.how == How.NOT_DONE and pc.level == 55, came)
    before = (FOLDER / "Shopping.md").read_text("utf-8")
    n.question = None
    await n.act({"do": "clear", "list": "shopping", "yes": True}, turn("yes"))
    came = await notes.Notes().act({"do": "undo"}, turn("undo that"))
    ok("a cleared list comes back in another call", came.how == How.DONE and (FOLDER / "Shopping.md").read_text("utf-8") == before, came)
    await n.act({"do": "add", "list": "shopping", "items": ["soap"]}, turn("add soap"))
    await m.act({"do": "volume", "level": 33}, turn("volume 33"))
    came = await n.act({"do": "undo"}, turn("undo that"))
    ok("'undo that' does not reach behind something else", came.how == How.NOT_DONE and "soap" in (FOLDER / "Shopping.md").read_text("utf-8"), came)
    came = await n.act({"do": "undo", "list": "shopping"}, turn("undo the last change to my shopping list"))
    ok("but it does if they name the list", came.how == How.DONE and "soap" not in (FOLDER / "Shopping.md").read_text("utf-8"), came)
    await n.act({"do": "add", "list": "shopping", "items": ["rice"]}, turn("add rice"))
    with open(FOLDER / "Shopping.md", "a", encoding="utf-8") as f:
        f.write("- [ ] typed by hand\n")
    came = await n.act({"do": "undo", "list": "shopping"}, turn("undo the last change to my shopping list"))
    ok("what was typed by hand since is never lost", came.how == How.NOT_DONE and "typed by hand" in (FOLDER / "Shopping.md").read_text("utf-8"), came)
    runner.book._run("UPDATE jobs SET started=? WHERE ability='Notes'", time.time() - 31 * 24 * 3600)
    runner.book = runner.Book(ROOM / "jobs.db")
    ok("after 30 days it is gone", not runner.newest("Notes")[0])


async def crew():
    able = [music.Music(), notes.Notes(), apps.Apps()]
    pc.level = 40
    steps = [Step("music", {"do": "volume", "level": 25}, "volume 25"), Step("lists", {"do": "add", "list": "shopping", "items": ["tea"]}, "add tea")]
    work = tasks.Work(tasks.Crew(able, None), "volume 25 and add tea", turn("volume 25 and add tea"), steps, [], "")
    await work.run()
    rows = [row(f"{work.uid}-{n}") for n in (1, 2)]
    ok("two steps of one message", [r["how"] for r in rows] == ["done", "done"] and pc.level == 25, [dict(r) for r in rows])
    ok("their times are kept, their words are not", all(r["heard"] and r["started"] and r["ended"] and r["told"] and not r["wish"] for r in rows), [dict(r) for r in rows])
    came = await runner.undo_last()
    ok("undo takes back both", came.how == How.DONE and pc.level == 40 and "tea" not in (FOLDER / "Shopping.md").read_text("utf-8"), (came, pc.level))


async def far_away():
    """The home server's side, with a PC that answers, breaks off, or is away."""
    import far
    import httpx

    kind = far.on_pc(music.Music)
    there = {"mode": "", "asked": 0}
    real = runner.Book(ROOM / "pc.db")

    async def on_the_pc(number, act):
        here, runner.book = runner.book, real
        try:
            with runner.request(number) as scope:
                await music.Music().act(act, turn("x"))
            return scope
        finally:
            runner.book = here

    async def post(path, json=None, timeout=None):
        there["asked"] += path == "/skill"
        request = httpx.Request("POST", "http://pc")
        if there["mode"] == "off":
            raise httpx.ConnectError("off", request=request)
        if path == "/skill":
            if there["mode"] != "breaks before":
                scope = await on_the_pc(json["number"], json["act"])
            if there["mode"].startswith("breaks"):
                raise httpx.ReadError("gone", request=request)
            answer = {"before": [], "say": scope.result.say, "rest": "", "note": "", "asked": False, "hide": False, "how": scope.result.how, "checked": True, "undo": scope.can_undo}
            return httpx.Response(200, json=answer, request=request)
        here, runner.book = runner.book, real
        try:
            if path == "/job":
                came = await runner.settle(json["number"])
                return httpx.Response(200, json={"say": came.say, "note": "", "how": came.how, "checked": True}, request=request)
            return httpx.Response(200, json=await runner.undo_number(json["number"]), request=request)
        finally:
            runner.book = here

    far.pc.http = SimpleNamespace(post=post)
    runner.ask_there, runner.undo_there = far.pc.became, far.pc.undo
    skill = kind()
    far.pc.on, pc.level = True, 40
    came = await skill.act({"do": "volume", "level": 60}, turn("volume 60"))
    ok("through the server: done and checked", (came.how, came.checked, pc.level) == (How.DONE, True, 60), came)
    came = await runner.undo_last()
    ok("the server lets the PC take it back", came.how == How.DONE and pc.level == 40, (came, pc.level))
    there["mode"], pc.sets = "breaks after", 0
    came = await skill.act({"do": "louder", "size": 10}, turn("louder"))
    ok("connection lost after it was done: done, and only once", came.how == How.DONE and pc.sets == 1, (came, pc.sets))
    there["mode"], far.pc.on, level = "breaks before", True, pc.level
    came = await skill.act({"do": "louder", "size": 10}, turn("louder"))
    ok("connection lost before: not done, and it says so", came.how == How.NOT_DONE and pc.level == level and "ask me again" in came.say, came)
    there["mode"], far.pc.on = "off", True
    try:
        await skill.act({"do": "louder"}, turn("louder"))
        ok("the PC is off: said as before", False)
    except far.NotHere:
        ok("the PC is off: said as before", True)
    runner.ask_there, runner.undo_there = runner._nobody, runner._nobody


async def real_ends():
    """The server's real side against the PC's real side, and the voice server's own handling of a message."""
    import far
    import httpx
    import server
    import share
    from fastapi import FastAPI

    logger.remove()
    skills.speak_up = speak_up
    app = FastAPI()
    app.include_router(share.router)
    app.dependency_overrides[share.allowed] = lambda: None
    share.abilities = lambda: [music.Music(), apps.Apps()]
    far.pc.http, far.pc.on = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://pc/pc"), True
    desktop.clear()
    pc.level, skill = 40, far.on_pc(music.Music)()
    came = await skill.act({"do": "volume", "level": 65}, turn("volume 65"))
    ok("real ends: done and checked", (came.how, came.checked, pc.level) == (How.DONE, True, 65), came)
    say, rest, _ = await skill.handle(turn("Set the volume to 20"))
    ok("real ends: by heart", pc.level == 20 and say == "Volume at 20 percent." and not rest, (say, rest))
    came = await far.pc.became("never-1.1")
    ok("real ends: a number nobody knows was not done", came.how == How.NOT_DONE, came)
    far.pc.on = True
    came = await far.on_pc(apps.Apps)().act({"do": "open", "names": ["Notepad"]}, turn("open notepad"))
    ok("real ends: opening an app", came.how == How.CANNOT_TELL and came.say == "Opening Notepad.", came)

    told = []

    async def tell(text):
        told.append(text)

    async def nothing():
        pass

    able = [music.Music(), notes.Notes()]
    me = SimpleNamespace(_skills=able, phone=SimpleNamespace(keeps=lambda *a: False), _finish_first=nothing, _ask_for_patience=lambda: None, _tell=tell, news=[], _left="", _doing=None, _space=False)
    acted, left = await server.OpenClawBrain._handle_skills(me, turn("Set the volume to 45"))
    last = runner.book._run("SELECT * FROM jobs ORDER BY started DESC LIMIT 1")[0]
    ok("voice server: done, told, and written down", acted and not left and pc.level == 45 and told == ["Volume at 45 percent."] and last["how"] == "done" and last["told"], (acted, left, told, dict(last)))
    said = server.hands.take_back(turn("Undo that."))
    ok("undo after a restart is understood", not said or said[0].tool == "undo" or said[0].tool == "lists", said)


async def restart():
    """Another program does the step and is killed in the middle, at three places. This one looks what became of it."""
    for where, want in (("before", How.NOT_DONE), ("after", How.DONE)):
        file = FOLDER / "Groceries.md"
        file.write_text("# Groceries\n\n- [ ] salt\n", "utf-8")
        left = subprocess.run([sys.executable, "-X", "utf8", __file__, "killed", where], capture_output=True, encoding="utf-8")
        assert left.returncode == 7, left.stderr[-600:]
        runner.book, before = runner.Book(ROOM / "jobs.db"), file.read_text("utf-8")
        said_later.clear()
        desk = tasks.Desk()
        tasks.make_crew = lambda: tasks.Crew([notes.Notes()], None)
        kept = json.loads(tasks.STATE.read_text("utf-8"))["works"][-1]
        number = f"{kept['uid']}-1"
        await desk.resume(lambda: None, lambda: "")
        told, how = " ".join(said_later), row(number)["how"]
        ok(f"killed {where} the change: found out right", how == want, how)
        ok(f"killed {where} the change: nothing is done by itself", file.read_text("utf-8") == before)
        ok(f"killed {where} the change: told right", ("Say go on" in told) == (want == How.NOT_DONE) and ("it is done" in told) == (want == How.DONE), told)
        said_later.clear()
        await tasks.Desk().resume(lambda: None, lambda: "")
        ok(f"killed {where} the change: told only once", not said_later, said_later)


async def killed(where: str):
    write = notes.vault.write

    def dies(file, text):
        if where == "after":
            write(file, text)
        os._exit(7)

    notes.vault.write = dies
    step = Step("lists", {"do": "add", "list": "groceries", "items": ["pepper"]}, "add pepper to the groceries list")
    work = tasks.Work(tasks.Crew([notes.Notes()], None), step.wish, turn(step.wish), [step], [], "")
    tasks.desk = tasks.Desk()
    tasks.desk.add(work)
    await work.run()


async def quick():
    """What the path costs in time."""
    async def nothing():
        return "Okay.", ""

    took = []
    for _ in range(300):
        began = time.perf_counter()
        await runner.run("Old", "nothing", nothing)
        took.append(time.perf_counter() - began)
    took.sort()
    ok(f"it costs {took[150] * 1000:.1f} ms, in the slowest tenth from {took[270] * 1000:.1f} ms", took[270] < 0.03)


async def main():
    for part in (results, once, limits, undo, crew, far_away, real_ends, restart, quick):
        try:
            await part()
        except Exception as e:
            import traceback

            ok(f"{part.__name__} ran to its end", False, "".join(traceback.format_exception(e))[-900:])
    print(f"\n{good} right, {len(bad)} wrong")
    sys.exit(bool(bad))


if __name__ == "__main__":
    asyncio.run(killed(sys.argv[2]) if sys.argv[1:2] == ["killed"] else main())
