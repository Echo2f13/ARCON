"""Hearing and speaking come first on the graphics card, and a game gets the private model's memory. Ollama and the game are stand-ins."""

import asyncio

import shared_path as base

import card
import interpret
import lookup

ok = base.ok
there, calls, full = ["qwen3.5:4b"], [], {"now": ""}


class Answer:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return self

    def json(self):
        return self.data


def post(address, json, timeout):
    calls.append(json)
    if json.get("keep_alive") == 0:
        there.remove(json["model"])
    return Answer({})


card.httpx = type("Stand", (), {"get": staticmethod(lambda *a, **k: Answer({"models": [{"name": n, "size_vram": 1} for n in there]})), "post": staticmethod(post), "HTTPError": Exception})


async def back():
    there.append("qwen3.5:4b")


card.come_back = back


async def main():
    tries = []

    def hears():
        tries.append(list(there))
        if there:
            raise RuntimeError("CUDA failed with error out of memory")
        return "heard"

    ok("hearing finds room: the private model goes, and it is tried once more", card.first(hears) == "heard" and tries == [["qwen3.5:4b"], []], tries)

    def broken():
        tries.append("x")
        raise ValueError("something else")

    tries.clear()
    try:
        card.first(broken)
    except ValueError:
        pass
    ok("another mistake is not tried again", tries == ["x"], tries)

    there[:] = ["qwen3.5:4b"]
    games = card.Games(lambda: full["now"])
    full["now"] = "game"
    await games.look(0)
    ok("one look is not enough", not lookup.gaming and there)
    await games.look(4)
    ok("a game gets the memory", lookup.gaming and not there, there)
    ok("what may go to the cloud goes there meanwhile", lookup.busy())
    full["now"] = ""
    await games.look(8)
    await games.look(20)
    ok("a short look at the desktop changes nothing", lookup.gaming and not there)
    full["now"] = "game"
    await games.look(24)
    full["now"] = ""
    await games.look(28)
    await games.look(60)
    ok("the time counts from the last look at the game", lookup.gaming)
    await games.look(69)
    ok("afterwards the model is back", not lookup.gaming and there == ["qwen3.5:4b"] and not lookup.busy(), there)
    full["now"] = "film"
    await games.look(80)
    await games.look(84)
    ok("a film takes nothing away", there and not lookup.gaming)
    ok("nothing is loaded for other languages unasked", interpret._model is None)
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


asyncio.run(main())
