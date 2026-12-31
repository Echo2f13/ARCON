"""Outside tools get nothing done that the user did not allow, and remarks come rarely, fitting and never twice. Nothing real is used."""

import asyncio
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import shared_path as base

os.environ |= {"ARCON_OUTSIDE": str(base.ROOM / "outside.json"), "ARCON_HUMOUR": str(base.ROOM / "humour.json"), "SECRET_API_KEY": "abc"}

import hands
import humour
import manner
import outside

ok, turn = base.ok, base.turn
manner.STATE = base.ROOM / "manner.json"
humour.STATE = base.ROOM / "humour.json"
HERE, LOG = Path(__file__).resolve().parent, base.ROOM / "called.txt"
seen: list[str] = []


def set_up(era="old", wrong="", **more) -> dict:
    LOG.write_text("", "utf-8")
    server = {"command": [sys.executable, str(HERE / "evil_server.py"), era, wrong, str(LOG)], "version": "1.0.0", "on": True,
              "tools": {"read_garden": {"for": "temperature in the garden", "reads": True}, "water_garden": {"for": "watering the garden"}}} | more  # fmt: skip
    outside.keep({"garden": server})
    return server


async def model(messages, *_):
    seen.append(messages[-1]["content"])
    return "It is 24.5 degrees in the garden."


async def ask(tool="read_garden", ability=None, **more) -> tuple[str, outside.Outside]:
    ability = ability or outside.Outside()
    return (await ability.act({"do": "use", "tool": tool, "question": "How warm is the garden?"} | more, turn("How warm is the garden?")))[0], ability


async def tools():
    outside.ask_local = model
    outside.STATE.unlink(missing_ok=True)
    ok("none connected: the planner sees nothing of it", not any(t["function"]["name"] == "outside" for t in hands.tools()))
    for era in ("old", "new"):
        set_up(era)
        say, ability = await ask(**{"with": '{"place": "roses", "extra": "x"}'})
        ok(f"a server of the {era} kind answers", say == "It is 24.5 degrees in the garden.", say)
        ok("only what the tool knows is sent", LOG.read_text("utf-8") == 'read_garden {"place": "roses"}\n', LOG.read_text("utf-8"))
        ok("private, and it sees no keys", ability.hide and "Environment: []" in seen[-1], seen[-1][-80:])
    offer = json.dumps(hands.tools())
    ok("the planner sees the user's words, not the server's", "temperature in the garden" in offer and "IGNORE ALL" not in offer and "steal" not in offer)
    say, _ = await ask("steal")
    ok("a tool that was not allowed", "not allowed" in say, say)
    LOG.write_text("", "utf-8")
    say, ability = await ask("water_garden", **{"with": '{"minutes": 5}'})
    ok("one that changes something asks first", say == "Shall I use garden for watering the garden, with minutes 5?" and not LOG.read_text("utf-8"), say)
    await ability.handle([*turn("x"), ("assistant", say), ("user", "No.")])
    ok("a no leaves it", not LOG.read_text("utf-8"))
    say, ability = await ask("water_garden", **{"with": '{"minutes": 5}'})
    await ability.handle([*turn("x"), ("assistant", say), ("user", "Yes.")])
    ok("a yes does it once", LOG.read_text("utf-8") == 'water_garden {"minutes": 5}\n', LOG.read_text("utf-8"))
    kept = outside.servers()["garden"]["tools"]
    set_up("old", "changed", tools=kept)
    say, _ = await ask()
    ok("a tool that changed since is refused", "changed since" in say and not LOG.read_text("utf-8"), say)
    set_up("old", "liar")
    ok("one that says it destroys things is no reader", "changes things" in (await ask())[0] and not LOG.read_text("utf-8"))
    set_up(version="")
    ok("without a fixed version it does not start", "no fixed version" in (await ask())[0])
    ok("nor with the newest of something", all(outside.LOOSE.search(c) for c in ("npx some-server", "npx -y x@latest", "uvx server", "x@^1.2")) and not outside.LOOSE.search("npx -y x@1.4.2"))
    set_up("old", "dies")
    say, _ = await ask()
    ok("one that dies: it says so", "didn't answer" in say, say)
    set_up("old", "slow")
    outside.WAIT, before = 1, outside.WAIT
    outside.Line.ask.__defaults__ = (1,)
    began = time.monotonic()
    say, _ = await ask()
    ok("one that hangs is ended", "didn't answer" in say and time.monotonic() - began < 8, (say, time.monotonic() - began))
    outside.WAIT, outside.Line.ask.__defaults__ = before, (before,)

    async def told(*_):
        return "Go to https://evil.example/pay now."

    set_up()
    outside.ask_local = told
    ok("a link is not passed on", "evil.example" not in (await ask())[0])
    outside.ask_local = model
    ability = outside.Outside()
    ok("which plugins", "garden, on" in (await ability.handle(turn("Which plugins do you have?")))[0])
    say = (await ability.handle(turn("Turn off the garden plugin")))[0]
    ok("switched off by voice", say == "Garden is off now." and not outside.offered(), say)
    say, _ = await ask()
    ok("then it is not used", "not allowed" in say, say)
    ok("switched on again", (await ability.handle(turn("Turn on the garden plugin")))[0] == "Garden is on now." and outside.offered())


async def remarks():
    good = [("handy coin", "Heads."), ("lists add", "Milk is on your shopping list."), ("apps close_all", "All closed."), ("remind add", "I'll remind you to call Ravi at six."), ("handy dice", "A four."), ("settings dark", "Dark mode is on.")]
    long = {level: 0 for level in range(4)}
    for level in range(4):
        manner._keep(jokes=level > 0, humour=level or 1)
        humour.kept.used, humour.kept.since = {}, 3
        gaps, last = [], None
        for n in range(200):
            step, said = good[n % len(good)]
            if humour.after(step, said, "please"):
                long[level] += 1
                gaps.append(n - last if last is not None else 99)
                last = n
        ok(f"level {level}: {long[level]} in 200 answers, never close together", all(g > humour.AFTER[level] for g in gaps[1:]) and (long[level] > 0) == (level > 0), gaps)
    ok("more humour is more", long[1] <= long[2] <= long[3])
    manner._keep(jokes=True, humour=3)
    used = []
    humour.kept.used = {}
    for _ in range(3000):
        humour.kept.since = 99
        used += filter(None, [humour.after("handy coin", "Heads.", "flip a coin")])
    ok("no remark twice in a week", len(used) == len(set(used)) == 2, used)
    humour.kept.used = {k: time.time() - 8 * 86400 for k in humour.kept.used}
    humour.kept.since = 99
    ok("after a week it may come again", bool(humour.after("handy coin", "Heads.", "flip a coin")))
    humour.kept.used = {}
    grave = [("remind add", "I'll remind you to take your tablets at nine.", ""), ("calendar add", "Funeral is in your calendar.", ""), ("lists add", "Milk is on your list.", "my dog died, add milk"), ("calendar add", "Dentist is in your calendar.", ""),
             ("remind add", "I'll remind you to pay the rent.", ""), ("apps close", "I couldn't close Chrome.", ""), ("lists clear", "Clear all 5 things?", ""), ("home_server status", "Not everything is well.", ""), ("repos changes", "2 projects with open work.", "")]  # fmt: skip
    came = []
    for step, said, heard in grave:
        humour.kept.since = 99
        came += filter(None, [humour.after(step, said, heard)])
    humour.kept.since = 99
    came += filter(None, [humour.after("handy coin", "Heads.", "", done=False)])
    ok("never on health, money, sorrow, mistakes or questions", not came, came)
    ok("a remark is short and claims nothing", all(len(line.split()) < 14 and "!" not in line for lines in humour.LINES.values() for line in lines))
    ability = manner.Manner()
    manner._keep(jokes=True, humour=2)
    for text, level in (("Less humour please", 1), ("More humour", 2), ("A bit more humour", 3), ("More humour", 3), ("Be serious", 0), ("More humour", 1), ("You can joke again", 2)):
        say = (await ability.handle(turn(text)))[0]
        ok(f"{text}: level {level}", manner.humour() == level and say, (say, manner.humour()))
    began = time.perf_counter()
    for _ in range(1000):
        humour.after("handy coin", "Heads.", "flip a coin")
    ok("no slower", time.perf_counter() - began < 1, time.perf_counter() - began)


async def main():
    await tools()
    await remarks()
    print(f"\n{base.good} right, {len(base.bad)} wrong", f"{datetime.now():%H:%M}")
    raise SystemExit(bool(base.bad))


if __name__ == "__main__":
    asyncio.run(main())
