"""What ARCON says unasked: one queue, told once, kept over a restart, and never in a game or at night. Nothing is said for real."""

import asyncio
import importlib
import os
import time

import shared_path as base

os.environ["ARCON_BUTLER"] = str(base.ROOM / "butler.json")
import butler  # noqa: E402

ok = base.ok
said, how, pc = [], {"works": True}, {"idle": 3, "full": "", "others": False}
hour = {"day": True}


def wire():
    async def now_or_later(text, gentle, private):
        if how["works"]:
            said.append(text)
        return how["works"]

    async def say(text, where, private):
        if how["works"]:
            said.append(text)
        return how["works"]

    async def around():
        return dict(pc)

    butler.now_or_later, butler.say, butler.around, butler.calls = now_or_later, say, around, []
    butler.DAY = (0, 24) if hour["day"] else (25, 26)


def restart():
    importlib.reload(butler)
    wire()
    butler.after_restart()


async def main():
    wire()
    await butler.speak_up("The build is done.")
    ok("said at once when nothing speaks against it", said == ["The build is done."], said)
    said.clear()
    await butler.speak_up("Your report is ready.", number="a1")
    await butler.speak_up("Your report is ready.", number="a1")
    await butler.tell("Your report is ready.", number="a1")
    ok("the same number is told once, however it comes", said == ["Your report is ready."] and not butler.kept.get("waiting"), said)
    restart()
    await butler.speak_up("Your report is ready.", number="a1")
    ok("also after a restart", len(said) == 1, said)

    for name, state in (("a game", {"full": "game"}), ("a film", {"full": "film"}), ("a meeting", {"others": True})):
        said.clear()
        pc.update(idle=3, full="", others=False)
        pc.update(state)
        await butler.speak_up(f"News in {name}.")
        await butler.watch.look()
        quiet = not said
        restart()
        await butler.watch.look()
        ok(f"waits during {name}, also over a restart", quiet and not said and len(butler.kept.get("waiting")) == 1, said)
        await butler.speak_up("Recording now.", must=True)
        ok("what they wait for at that moment is said anyway", said == ["Recording now."], said)
        said.clear()
        pc.update(idle=6, full="", others=False)
        butler.watch.last = -1e9
        await butler.watch.look()
        await butler.watch.look()
        ok("and is told once afterwards", said == [f"News in {name}."], said)

    said.clear()
    hour["day"] = False
    wire()
    pc.update(idle=4000)
    await butler.speak_up("Good news at three in the morning.")
    await butler.watch.look()
    ok("waits at night while nobody is there", not said, said)
    hour["day"] = True
    wire()
    pc.update(idle=6)
    butler.watch.last = -1e9
    await butler.watch.look()
    ok("and comes in the morning", said == ["Good news at three in the morning."], said)

    said.clear()
    how["works"] = False
    await butler.speak_up("Nobody could hear this.")
    how["works"] = True
    restart()
    butler.watch.last = -1e9
    await butler.watch.look()
    ok("what could not be said is not lost", said == ["Nobody could hear this."], said)

    said.clear()

    async def breaks_off(text, gentle, private):
        said.append(text)
        raise asyncio.CancelledError

    butler.now_or_later = breaks_off
    try:
        await butler.speak_up("Half said when the power went.")
    except asyncio.CancelledError:
        pass
    restart()
    butler.watch.last = -1e9
    await butler.watch.look()
    ok("a restart in the middle of a sentence does not say it twice", len(said) == 1, said)
    ok("but it can still be asked for", any("power" in i["text"] for i in butler.kept.get("told")))

    said.clear()
    passed = []

    async def pass_on(item):
        passed.append(item["id"])
        return True

    butler.pass_on = pass_on
    await butler.speak_up("The server tells this.")
    ok("only one of two machines says it", passed and not said and not butler.kept.get("waiting"), (passed, said))
    await butler.tell("Old news.", lasts=-1)
    pc.update(idle=6)
    await butler.watch.look()
    ok("old news is dropped", not said and not butler.kept.get("waiting"), said)
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


asyncio.run(main())
