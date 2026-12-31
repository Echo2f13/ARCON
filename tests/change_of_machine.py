"""Server and PC take turns, with changes on both sides: nothing is lost, doubled or back from the dead. Two folders play the two machines."""

import importlib.util
import json
import os
import random
import time
from pathlib import Path

import shared_path as base

ok = base.ok


def machine(name: str):
    os.environ["ARCON_BOOKS"] = str(folder := base.ROOM / name)
    folder.mkdir(exist_ok=True)
    spec = importlib.util.spec_from_file_location(f"catchup_{name}", Path(__file__).resolve().parent.parent / "voice-test" / "catchup.py")
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


server, pc = machine("server"), machine("pc")
os.environ.pop("ARCON_BOOKS")
clock, dice = [1000.0], random.Random(7)
wire = lambda x: json.loads(json.dumps(x))  # noqa: E731  as it goes over the network


def entry(text: str) -> dict:
    clock[0] += 1
    return {"kind": "keep", "text": text, "at": clock[0]}


def change(m, new: str, drop: str = ""):
    data = m.read("rough")
    data["entries"] = [e for e in data["entries"] if e["text"] != drop] + ([entry(new)] if new else [])
    m.put("rough", data)


texts = lambda m: sorted(e["text"] for e in m.read("rough")["entries"])  # noqa: E731

pc.put("rough", {"entries": [entry("the PC's own old entry")], "values": {}})
own, truth = pc.read("rough"), set()
wrong = []
for turn in range(10):
    for n in range(3):
        change(server, f"server {turn}.{n}")
        truth.add(f"server {turn}.{n}")
    pc.borrow(wire(server.all_books()))
    pc.borrow(wire(server.all_books()))  # twice changes nothing
    if set(texts(pc)) != truth:
        wrong.append(("the PC has not what the server had", turn))
    for n in range(2):
        gone = dice.choice(sorted(truth))
        change(pc, f"pc {turn}.{n}", gone)
        truth = truth - {gone} | {f"pc {turn}.{n}"}
    change(server, f"both {turn}")  # the server went on by itself, for example cut off from the PC
    truth.add(f"both {turn}")
    news = wire(pc.news())
    server.take(news)
    if turn % 2:
        server.take(news)  # the answer was lost, so it is sent again
    pc.give_back()
    if texts(server) != sorted(truth):
        wrong.append((turn, set(texts(server)) ^ truth))
ok("ten changes of machine: nothing lost, doubled or back from the dead", not wrong, wrong)
ok("the PC's own book is back afterwards", pc.read("rough") == own and not pc.borrowed(), texts(pc))

server.put("words", {"words": ["Priya"], "swaps": {"kottam": "Kotam"}})
pc.borrow(wire(server.all_books()))
server.put("words", {"words": ["Priya", "Xylem"], "swaps": {"kottam": "Kottam"}})
time.sleep(0.05)
pc.put("words", {"words": ["Priya", "Nubes"], "swaps": {"kottam": "Kotham"}})
server.take(wire(pc.news()))
now = server.read("words")
ok("words learned on both sides are both there", set(now["words"]) == {"Priya", "Xylem", "Nubes"}, now)
ok("one thing changed twice: the newer counts", now["swaps"] == {"kottam": "Kotham"}, now)
aside = [json.loads(line) for line in server.ASIDE.read_text("utf-8").splitlines()]
ok("and the other is kept aside", aside[-1]["lost"] == {"s kottam": "Kottam"}, aside[-1:])
pc.give_back()

server.put("speed", 1.1)
pc.borrow(wire(server.all_books()))
ok("nothing changed, nothing handed over", pc.news() == {}, pc.news())
pc.put("speed", 0.9)
server.take(wire(pc.news()))
ok("a setting made on the PC arrives", server.read("speed") == 0.9)
pc.give_back()

os.environ["ARCON_VOICE_FILE"] = str(base.ROOM / "test-voice.json")
import numpy as np  # noqa: E402

import voiceprint  # noqa: E402

assert voiceprint.STATE.parent == base.ROOM, "this must not be the user's voice"
rng = np.random.default_rng(1)
one, two = (v / np.linalg.norm(v) for v in rng.normal(size=(2, 256)))
at_server, here = voiceprint.Voice(), voiceprint.Voice()
at_server._mean, at_server.only = one.astype(np.float32), True
here._mean = two.astype(np.float32)
here.keep()
here.take_over(wire(at_server.kept()))
ok("the PC gets the voice as the server knows it", here.mark() == at_server.mark() and here.only)
ok("the one from before is kept", np.allclose(json.loads(voiceprint.BEFORE.read_text("utf-8"))["voice"], two, atol=1e-4))
try:
    here.take_over({"voice": [0.0] * 256, "shift": 0, "only": False})
    ok("a broken voice is refused", False)
except ValueError:
    ok("a broken voice is refused", here.mark() == at_server.mark())
print(f"\n{base.good} right, {len(base.bad)} wrong")
raise SystemExit(bool(base.bad))
